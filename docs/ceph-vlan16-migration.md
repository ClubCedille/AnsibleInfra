# Migration du `public_network` Ceph vers le VLAN 16 (MTU 9216)

> **Statut : PLAN VALIDÉ — non exécuté.** Date : 2026-12-03 (relecture et réordonnancement).
> Objectif : sortir le trafic Ceph public du VLAN 21 (`10.0.21.0/24`, MTU 1500, traversée
> OPNsense) pour le porter sur un VLAN 16 plat en MTU 9216, direct L2 entre PVE et nœuds
> Kubernetes. Le `cluster_network` reste `10.0.15.0/24` (déjà 9216) et Corosync reste sur le
> VLAN 21.
>
> ⚠️ **Changement d'ordre validé (2026-12-03) :** la paire VyOS et le **MSS clamping sont
> déployés et testés avant** toute migration Ceph. Le chemin routé VLAN16 ↔ VLAN21 est ainsi
> corrigé en amont, ce qui supprime le risque de blackhole TCP DF pendant le dual-homing.

---

## 1. Décisions validées

| Sujet | Décision |
|---|---|
| Adressage | IP **statiques** dans la config TalOS/Omni (pas de DHCP) |
| Passerelle VLAN 16 | **VyOS d'abord** : `.1` (VRRP), `.4`/`.5` et le MSS clamping sont activés **avant** la migration Ceph (voir §4bis). Rien n'est ajouté aux OPNsense. |
| Bascule Ceph | **Dual-homing progressif** : ancien et nouveau `public_network` coexistent, puis retrait de l'ancien |
| MON | **Ajout d'un 2ᵉ MON par nœud PVE** (ID `pveXXv16`, adresse `10.0.16.1X`) puis retrait des anciens MON un par un — pas de `mon destroy/create` destructif |
| Chemin routé futur | **MSS clamping sur les deux interfaces VyOS à venir**, confirmé comme nécessaire (voir §7) |

## 2. Validation documentaire

- [Ceph Network Configuration Reference](https://docs.ceph.com/en/tentacle/rados/configuration/network-config-ref/) :
  `public_network` accepte des **CIDR séparés par des virgules**. La doc exige que les subnets
  « soient capables de se router entre eux » — condition remplie pendant la transition via
  les OPNsense, et devenue inutile une fois l'ancien CIDR retiré.
- [Ceph Monitor Config Reference](https://docs.ceph.com/en/tentacle/rados/configuration/mon-config-ref/) :
  le `mon id` est un identifiant alphanumérique **unique**, sans limite d'un MON par hôte.
  Quorum = majorité. Recommandation : nombre **impair** de MON (un nombre pair expose à un
  split 8/8 sans quorum).
- API Proxmox `/nodes/{node}/ceph/mon` : paramètres `monid` (défaut = nom du nœud) et
  `mon-address` (*« must be in the public network(s) of Ceph »*). Le garde-fou vérifie
  seulement l'unicité de l'IP et du `monid`, **pas** la présence d'un MON déjà sur le nœud.
  Le CLI `pveceph mon create` n'expose pas ces options → passer par `pvesh`.

### Quorum pendant la transition

8 MON actuels + 8 nouveaux = **16 MON, majorité 9**. Retirer les anciens **un par un** laisse
toujours au moins 9 MON actifs. Variante recommandée : créer d'abord **7** nouveaux MON
(15 total, majorité 8, impair), puis le 8ᵉ après la bascule.

### Ordre d'exécution (validé 2026-12-03)

1. **Phase 0bis — VyOS + MSS clamping** (§8) : déployer la paire, activer `.1`/`.4`/`.5` et
   le clamp MSS dans les deux sens, **tester** le jumbo ↔ 1500.
2. Phase 0 — validation IP/switch.
3. Phase 1 — fondations L2 PVE.
4. Phase 2 — interfaces TalOS statiques.
5. Phase 3 — dual-homing Ceph + nouveaux MON.
6. Phase 5 — nettoyage.

### Validation du plan — points traités / ouverts

| Constat | Traitement |
|---|---|
| MTU 9216 (VLAN16) → 1500 (VLAN21/OPNsense) : risque de blackhole TCP DF pendant le dual-homing | **Résolu par l'ordre** : VyOS + MSS clamping déployés et testés **avant** la migration Ceph (§8). |
| `inventories/vyos/group_vars/vyos.yaml` + `templates/config.j2` déclaraient le VLAN16 gateway de façon inconditionnelle | Aligné : le gateway est **activé** dans la PR « VyOS/MSS » de la stack, avant toute migration Ceph. |
| Aucun template Ansible de `ceph.conf` ni de gestion des MON dans le repo | **Décision** : opérations MON/status manuelles sur PVE via `pvesh`/`pveceph`, documentées dans le runbook (§7) — pas d'Ansible non idempotent. |
| Croisement ARP/NetBox des plages `.11–.60` | NetBox nécessite le mot de passe Vault absent de la machine de préparation ; script d'extension fourni, à relancer avant exécution. |
| Noms exacts des configmaps Rook (`rook-ceph-mon-endpoints`) et namespaces des 2 clusters | À confirmer sur place avant la PR « clients » (§7.4). |
| « Retirer le rôle Ceph de vmbr0 » (§9) | À préciser : `vmbr0` est le bridge management ; l'action réelle est de retirer le CIDR `10.0.21.x` de `public_network`, pas un rôle sur `vmbr0`. |

## 3. Plan d'adressage `10.0.16.0/24`

| Plage | Affectation |
|---|---|
| `.1` | VRRP — **activé en phase 0bis** (avant migration Ceph) |
| `.4` / `.5` | VyOS physiques — **activés en phase 0bis** |
| `.10` | NAS (réservé) |
| `.11`–`.18` | **PVE01–08** — nouveaux MON `pveXXv16` (les anciens MON `pveXX` restent en `10.0.21.5X` pendant la transition) |
| `.20`–`.33` | k8s-shared (14 nœuds, `gpu-worker-0` inclus) |
| `.34`–`.46` | k8s-poc (13) |
| `.47`–`.50` | k8s-cedille-sandbox (4) |
| `.51`–`.60` | k8s-cedille-production-v2 (10, à provisionner) |
| `.61+` | marge |

> **Note MON :** l'ancien MON `pveXX` reste annoncé en `10.0.21.5X` pendant la transition et
> le nouveau `pveXXv16` en `10.0.16.1X`. Les deux sont sur le même hôte physique mais sur des
> IP/subnets distincts, ports 3300/6789 identiques sur des adresses différentes (pas de conflit).

## 4. Phase 0 — Validation (lecture seule)

1. Croiser les plages `.11–.18`, `.20–.60` avec **ARP live + NetBox** (étendre
   `scripts/validate_vyos_addressing.py` ou script dédié).
2. Vérifier sur le switch NX-OS : VLAN 16 présent, `mtu 9216`, `switchport trunk allowed vlan
   add 16` sur tous les ports trunk vers PVE et vers les hôtes k8s.
3. `k8s-shared-gpu-worker-0` n'est pas une VM de ce cluster Proxmox → son IP statique sera
   poussée via Omni/`talosctl`, pas via Proxmox.

## 5. Phase 1 — Fondations L2 sur les PVE

Ajout dans `inventories/infra/group_vars/pve.yaml` :

```yaml
  - id: 16
    comment: "CEPH public - MTU 9216"
    mtu: 9216
    netbox_name: "ceph-public"
    netbox_prefix: "10.0.16.0/24"
```

`make network/update-vlans` (play 1 PVE + play 2 NX-OS), puis un play d'IP `10.0.16.1X/24`
sur `vmbr1.16` pour chaque PVE.

Contrôles Bloquants :

```bash
cat /sys/class/net/vmbr1.16/mtu          # 9216
ip -br addr | grep 10.0.16               # .1X
ping -M do -s 9188 10.0.16.<pair>        # 9216 - 28 octets d'en-tête
```

Rollback : retirer l'entrée VLAN 16 et rejouer le playbook.

## 6. Phase 2 — Interfaces k8s statiques

- Ajouter une NIC `tag=16, mtu=9216` sur chaque VM TalOS (override par interface du
  `vm_net_mtu: 1500` global dans les playbooks `playbooks/omni/*`).
- Pousser l'IP statique dans `machine.network.interfaces` via Omni (VLAN 16, DHCP désactivé,
  MTU 9216) selon les plages du §3.
- Valider le MTU depuis les nœuds (`talosctl -n <ip> get links`) et le ping jumbo.

Rollback : retirer la NIC et l'entrée machine config.

## 7. Phase 3 — Dual-homing Ceph et nouveaux MON

1. Éditer le template de `/etc/pve/ceph.conf` :
   ```
   public_network = 10.0.21.0/24, 10.0.16.0/24
   ```
   L'ancien CIDR reste **en premier** pour que les démons non-MON ne basculent pas trop tôt.
   **Ne pas poser `public_network_interface` dans un premier temps** : le laisser vide permet
   aux démons de choisir une adresse dans l'un ou l'autre subnet. Une fois les clients basculés,
   `public_network_interface = vmbr1.16` pourra forcer le binding sur le VLAN 16.
   `mon_host` et `[mon.X] public_addr` restent en `10.0.21.x` pour l'instant.

2. Créer les MON du VLAN 16, un par nœud, **`HEALTH_OK` entre chaque** :
   ```bash
   pvesh create /nodes/pve01/ceph/mon/pve01v16 --mon-address 10.0.16.11
   # ... pve08v16 -> 10.0.16.18
   ceph mon dump ; ceph -s
   ```

3. Redémarrer les services **non-MON un hôte à la fois** :
   ```bash
   systemctl restart ceph-osd.target ceph-mgr.target ceph-mds.target
   # + ceph-radosgw@radosgw.pveXX.service
   ```
   Vérifier `ss -tulpn | grep ceph` et `HEALTH_OK` après chaque hôte.

4. Basculer les clients **sans retirer les anciens endpoints** :
   - PVE : ajouter les mons `10.0.16.1X` à `mon_host` et remonter `/mnt/pve/CephFS`.
   - Rook (shared + poc) : patcher `rook-ceph-mon-endpoints` (`data` +
     `csi-cluster-config-json`) avec les 16 endpoints, puis `rollout restart` des
     ctrlplugins/nodeplugins/operator.
   - Vérifier qu'aucun client ne dépend encore uniquement de `10.0.21.x`.

5. Une fois tous les clients sur le VLAN 16 :
   ```
   public_network = 10.0.16.0/24
   ```

6. Retirer les anciens MON un par un :
   ```bash
   pveceph mon destroy pve01     # puis pve02 ... pve08
   ```
   `HEALTH_OK` entre chaque. Vérification finale : `ceph mon dump` ne contient plus que les
   `pveXXv16` en `10.0.16.x`.

Rollback à chaque étape : remettre l'ancien CIDR dans `public_network`, rétablir `mon_host`
10.0.21.x, remonter les clients, recréer un MON supprimé avec `pvesh create ... --mon-address
10.0.21.5X`.

## 8. Phase 0bis — VyOS + MSS clamping (À EXÉCUTER EN PREMIER)

Le chemin routé entre le VLAN 16 (9216) et les réseaux 1500 sera nécessaire plus tard.
La fragmentation/défragmentation ne règle pas le blackhole pour du TCP avec bit DF : il faut
**clamp la MSS des SYN dans les deux sens** sur les deux interfaces VyOS :

```bash
# sens VLAN16 -> VLAN21
set policy route CEPH-MSS rule 10 description 'Clamp Ceph TCP MSS 10.0.16.0/24 -> 1500'
set policy route CEPH-MSS rule 10 protocol 'tcp'
set policy route CEPH-MSS rule 10 tcp flags 'SYN'
set policy route CEPH-MSS rule 10 source address '10.0.16.0/24'
set policy route CEPH-MSS rule 10 set tcp-mss '1460'
set policy route CEPH-MSS interface eth0.16

# sens VLAN21 -> VLAN16
set policy route CEPH-MSS rule 20 description 'Clamp Ceph TCP MSS -> 10.0.16.0/24'
set policy route CEPH-MSS rule 20 protocol 'tcp'
set policy route CEPH-MSS rule 20 tcp flags 'SYN'
set policy route CEPH-MSS rule 20 destination address '10.0.16.0/24'
set policy route CEPH-MSS rule 20 set tcp-mss '1460'
set policy route CEPH-MSS interface eth0.21
```

`1460 = 1500 − 40` (MTU du chemin le plus étroit moins en-têtes TCP/IP). À adapter si le
chemin entier passe en 9216 (MSS 9176). Autoriser également l'ICMP *Fragmentation Needed*
(Type 3 Code 4) pour que PMTUD fonctionne en secours.

⚠️ Le clamp ne agit que sur les **nouvelles** connexions TCP et seulement sur un chemin
**routé** — il ne corrige pas un décalage MTU sur un lien L2 (d'où le test du §5).

## 9. Phase 5 — Nettoyage

- Retirer le rôle Ceph de `vmbr0` (le VLAN 21 reste management).
- NetBox, monitoring, `docs/VLANRegistry.md`, `docs/vyos-migration/*` (porte #8 reste
  « décidé, non déployé »).
- Aucune modification aux OPNsense.

## 10. Fichiers IaC à modifier

| Fichier | Changement |
|---|---|
| `inventories/infra/group_vars/pve.yaml` | ajout VLAN 16 dans `pve_vlans_desired` |
| `playbooks/network/update-vlans.yaml` | IP `vmbr1.16` (extends play 1) |
| `playbooks/omni/k8s-shared-vms.yaml` et équivalents | NIC VLAN16 MTU 9216 + IP statique |
| `/etc/pve/ceph.conf` (template Ansible) | `public_network`, `mon_host`, suppression anciens MON |
| Configmaps `rook-ceph-mon-endpoints` (2 clusters) | endpoints MON `10.0.16.x` |
| `inventories/vyos/group_vars/vyos.yaml` | déjà déclaré — inchangé pour l'instant |
| `docs/vyos-migration/*` | mise à jour de la porte #8 le moment venu |
