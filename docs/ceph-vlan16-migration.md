# Migration du `public_network` Ceph vers le VLAN 16 (MTU 9216)

> **Statut : PLAN VALIDÉ — non exécuté.** Date : 2026-12-03 (relecture et réordonnancement).
> Objectif : sortir le trafic Ceph public du VLAN 21 (`10.0.21.0/24`, MTU 1500, traversée
> OPNsense) pour le porter sur un VLAN 16 plat en MTU 9216, direct L2 entre PVE et nœuds
> Kubernetes. Le `cluster_network` reste `10.0.15.0/24` (déjà 9216) et Corosync reste sur le
> VLAN 21.
>
> ⚠️ **Ordre validé en revue (2026-12-03) :** la **création du VLAN 16** (NX-OS + PVE) est la
> première étape exécutée. Le VLAN 16 reste **plat L2 sans gateway** pendant toute la migration
> Ceph : PVE, nœuds k8s et `gpu-worker-0` ont une patte L2, donc **aucun flux Ceph ne traverse
> VyOS**. Le lien routé VLAN16 ↔ VLAN21 et le **MSS clamping sont repoussés à la toute fin**
> (besoin des clients S3 externes) — la migration Ceph ne dépend donc **pas** des portes
> go/no-go du big-bang VyOS (#128).

---

## 1. Décisions validées

| Sujet | Décision |
|---|---|
| Adressage | IP **statiques** dans la config TalOS/Omni (pas de DHCP) |
| Passerelle VLAN 16 | **Aucune gateway pendant la migration** : `.1`/`.4`/`.5` restent réservés dans `vyos.yaml`, à activer avec le big-bang VyOS. Rien n'est ajouté aux OPNsense. |
| Bascule Ceph | **Dual-homing progressif** : ancien et nouveau `public_network` coexistent ; **swap d'ordre** puis un seul rolling restart des démons, puis retrait de l'ancien CIDR |
| MON | **8 nouveaux MON `pveXXv16` + `nas01` (9ᵉ, `10.0.16.10`)** → **9 MON, quorum 5**. Création manuelle via `pvesh` (nas01 hors PVE), retrait des anciens un par un **avant** le retrait du CIDR |
| Opérations MON / `ceph.conf` | **Manuelles** via `pvesh`/`pveceph` et édition de `/etc/pve/ceph.conf` (pmxcfs partagé) — pas de template Ansible non idempotent |
| Chemin routé futur | **MSS clamping en fin de migration** (§8), pour les clients S3 externes uniquement |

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

8 MON actuels + 8 nouveaux PVE + **nas01 (9ᵉ)** = **17 MON pendant la transition, majorité 9**.
Le retrait des anciens MON un par un laisse toujours la majorité du monmap courant. L'état final
est **9 MON (majorité 5, 4 pannes tolérées)** — contrairement à 8 MON (3 pannes seulement).
Le vrai facteur limitant reste la redondance des données (réplicas/EC), pas le quorum MON.

### Ordre d'exécution (validé en revue 2026-12-03)

1. **Phase 1 — création du VLAN 16** (le seul point de départ) : `pve_vlans_desired` + NX-OS
   (`--check --diff` puis exécution), jumbo ping entre deux PVE.
2. Phase 0 — validation croisée ARP/NetBox des plages, vérification switch.
3. Phase 2 — interfaces TalOS statiques (NIC `tag=16`, MTU 9216, pas de default route).
4. Phase 3 — dual-homing Ceph, nouveaux MON (dont nas01), bascule clients, **swap d'ordre +
   rolling restart unique**, retrait des anciens MON puis du CIDR.
5. Phase 4 — nettoyage config/docs/NetBox.
6. **Phase 5 — lien routé VyOS + MSS clamping** (à part, après migration Ceph).

### Validation du plan — points traités / ouverts

| Constat | Traitement |
|---|---|
| MTU 9216 (VLAN16) → 1500 (VLAN21/OPNsense) : risque de blackhole TCP DF pendant le dual-homing | **Évité** : tous les participants ont une patte L2 sur le VLAN16, aucun flux Ceph n'est routé via VyOS pendant la migration. Le routage/MSS est en phase 5. |
| `inventories/vyos/group_vars/vyos.yaml` + `templates/config.j2` déclarent le VLAN16 gateway | **Garde-fou** : `vyos_vrrp_enabled: false` en préconfig ; `.1`/`.4`/`.5` inactifs jusqu'au big-bang VyOS. |
| Aucun template Ansible de `ceph.conf` ni de gestion des MON dans le repo | **Décision** : opérations MON/status manuelles sur PVE via `pvesh`/`pveceph`, documentées dans le runbook (§7) — pas d'Ansible non idempotent. |
| Croisement ARP/NetBox des plages `.11–.18` et `.20–.36` | NetBox nécessite le mot de passe Vault absent de la machine de préparation ; script d'extension fourni, à relancer avant exécution. |
| Noms exacts des configmaps Rook (`rook-ceph-mon-endpoints`) et namespaces des 2 clusters | **Confirmé (2026-12-03) : namespace `rook-ceph-external`** (mode external) sur shared + poc ; voir `docs/ceph-vlan16-clients.md` §2. |
| « Retirer le rôle Ceph de vmbr0 » (§9) | À préciser : `vmbr0` est le bridge management ; l'action réelle est de retirer le CIDR `10.0.21.x` de `public_network`, pas un rôle sur `vmbr0`. |

## 3. Plan d'adressage `10.0.16.0/24`

| Plage | Affectation |
|---|---|
| `.1` | VRRP futur — **non activé** pendant la migration (phase 5) |
| `.4` / `.5` | VyOS physiques futurs — **non activés** pendant la migration |
| `.10` | **nas01 — 9ᵉ MON** (store sur SSD, même version Ceph) |
| `.11`–`.18` | **PVE01–08** — nouveaux MON `pveXXv16` (les anciens MON `pveXX` restent en `10.0.21.5X` pendant la transition) |
| `.20`–`.28` | k8s-shared workers (8) + `gpu-worker-0` |
| `.29`–`.36` | k8s-poc workers (8) |
| `.37+` | marge |

> **Périmètre (revue #132) :** les control planes ne sont pas dans le plan (pas d'accès
> direct aux MON requis pour la bascule Rook external) ; `k8s-cedille-sandbox` et
> `k8s-cedille-production-v2` sont à décommissionner, exclus.

> **Note MON :** l'ancien MON `pveXX` reste annoncé en `10.0.21.5X` pendant la transition et
> le nouveau `pveXXv16` en `10.0.16.1X`. Les deux sont sur le même hôte physique mais sur des
> IP/subnets distincts, ports 3300/6789 identiques sur des adresses différentes (pas de conflit).

## 4. Phase 0 — Validation (lecture seule)

1. Croiser les plages `.11–.18`, `.20–.36` avec **ARP live + NetBox** (étendre
   `scripts/validate_vyos_addressing.py` ou script dédié).
2. Vérifier sur le switch NX-OS : VLAN 16 présent, `mtu 9216`, `switchport trunk allowed vlan
   add 16` sur tous les ports trunk vers PVE et vers les hôtes k8s.
3. `k8s-shared-gpu-worker-0` est une VM sur **pve01** (`host_vars/k8s-shared-gpu-worker-0.yaml`)
   → le trunk/vlan 16 côté hôte est couvert par `update-vlans` ; il faut ajouter une 3ᵉ vif
   `tag=16, mtu=9216` sur la VM, et son IP `.28` est poussée via ConfigPatch Omni
   (`playbooks/ceph/README.md`), pas via Proxmox.

## 5. Phase 1 — Fondations L2 sur les PVE

Ajout dans `inventories/infra/group_vars/pve.yaml` :

```yaml
  - id: 16
    comment: "CEPH public - MTU 9216"
    mtu: 9216
    netbox_name: "ceph-public"
    netbox_prefix: "10.0.16.0/24"
```

`make network/update-vlans` (play 1 PVE + play 2 NX-OS) crée le sous-vlan et le MTU, puis
`make network/pve-vlan16-ips` pose l'IP `10.0.16.1X/24` sur `vmbr1.16` pour chaque PVE.
Ce dernier playbook est **à exécution unique** : les PVE reçoivent leurs IPs de l'IPAM
(ex. `10.0.16.57` sur pve01), donc ce play ne doit pas être re-pushé par un run récurrent.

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

2. Créer les 8 MON du VLAN 16, un par nœud, **`HEALTH_OK` entre chaque** :
   ```bash
   pvesh create /nodes/pve01/ceph/mon/pve01v16 --mon-address 10.0.16.11
   # ... pve08v16 -> 10.0.16.18
   ```
   Puis créer **nas01** manuellement (`10.0.16.10`, pas de `pveceph`/`pvesh` — MON externe) :
   même version de Ceph, store sur **SSD** (latence fsync), ID `nas01v16`.
   Vérifier `ceph mon dump ; ceph -s` → 17 MON, majorité 9.

3. Basculer les clients **sans retirer les anciens endpoints** :
   - PVE : ajouter les mons `10.0.16.1X` à `mon_host`, remonter `/mnt/pve/CephFS`, mettre à jour
     tout `monhost` explicite dans `/etc/pve/storage.cfg`.
    - Rook (shared + poc, ns `rook-ceph-external`) : confirmer le propriétaire de
      `rook-ceph-mon-endpoints` (l'opérateur peut réconcilier — finalizer
      `ceph.rook.io/disaster-protection` observé), patcher `data`, `csi-cluster-config-json` et le
      secret `rook-ceph-config` (`mon_host`) avec les 17 endpoints, puis `rollout restart` des CSI
      deployments/daemonsets (voir `docs/ceph-vlan16-clients.md` §2).
   - Kernel client CephFS : valider sur un nœud avant généralisation (le monmap est suivi automatiquement).
   - Vérifier que chaque client atteint chaque hôte OSD en `10.0.16.1X` en L2 (jumbo ping inclus),
     y compris `gpu-worker-0`.

4. **Swap d'ordre** dans `public_network` (`10.0.16.0/24, 10.0.21.0/24`) puis **un seul** rolling
   restart des démons non-MON, un hôte à la fois :
   ```bash
   systemctl restart ceph-osd.target ceph-mgr.target ceph-mds.target
   systemctl restart ceph-radosgw@radosgw.pveXX.service
   ```
   Vérifier `ceph osd find/dump`, `ss -tlnp | grep ceph` et `HEALTH_OK` après chaque hôte.
   Rollback de cette étape : remettre l'ancien ordre et refaire un rolling restart.

5. Mettre à jour `mon_host` puis détruire les anciens MON **un par un avant de retirer le CIDR**
   (un ancien MON redémarré hors `public_network` échouerait) :
   ```bash
   pveceph mon destroy pve01     # puis pve02 ... pve08
   ```

6. Retirer `10.0.21.0/24` de `public_network` (nettoyage de config, **plus** de restart de masse).
   Vérification finale : `ceph mon dump` ne contient que les 9 MON en `10.0.16.x` (`pveXXv16` +
   `nas01v16`) ; aucune référence résiduelle à `10.0.21.5X` dans `ceph.conf`, `storage.cfg`,
   les configmaps Rook et les secrets CSI.

Rollback à chaque étape : remettre l'ancien ordre/CIDR dans `public_network`, rétablir `mon_host`
10.0.21.x, remonter les clients, recréer un MON supprimé avec `pvesh create ... --mon-address
10.0.21.5X`.

## 8. Phase 5 — lien routé VyOS + MSS clamping (À LA FIN, après migration Ceph)

Le chemin routé entre le VLAN 16 (9216) et les réseaux 1500 sera nécessaire plus tard, pour
les **clients S3 externes uniquement**. Il est **désactivé par défaut** via
`vyos_ceph_routed_enabled: false` dans `vyos.yaml` (PR6 de la stack) et ne doit être activé
qu'une fois la migration Ceph terminée. La fragmentation/défragmentation ne règle pas le
blackhole pour du TCP avec bit DF : il faut **clamp la MSS des SYN dans les deux sens**.
Deux policies distinctes sont utilisées (`CEPH-MSS-IN` sur `eth0.16`, `CEPH-MSS-OUT` sur les
interfaces d'entrée des clients S3 externes — voir `vyos_services.ceph.mss_out_interfaces`) :

```bash
# CEPH-MSS-IN : SYN entrant par le VLAN16 (source 10.0.16.0/24)
set policy route CEPH-MSS-IN description 'Clamp Ceph TCP MSS 10.0.16.0/24 -> 1500'
set policy route CEPH-MSS-IN rule 10 protocol 'tcp'
set policy route CEPH-MSS-IN rule 10 tcp flags 'SYN'
set policy route CEPH-MSS-IN rule 10 source address '10.0.16.0/24'
set policy route CEPH-MSS-IN rule 10 set tcp-mss '1460'
set policy route CEPH-MSS-IN interface eth0.16

# CEPH-MSS-OUT : SYN a destination du VLAN16, sur CHAQUE interface d'entree des clients
set policy route CEPH-MSS-OUT description 'Clamp Ceph TCP MSS -> 10.0.16.0/24'
set policy route CEPH-MSS-OUT rule 10 protocol 'tcp'
set policy route CEPH-MSS-OUT rule 10 tcp flags 'SYN'
set policy route CEPH-MSS-OUT rule 10 destination address '10.0.16.0/24'
set policy route CEPH-MSS-OUT rule 10 set tcp-mss '1460'
set policy route CEPH-MSS-OUT interface eth0.21     # LAN
set policy route CEPH-MSS-OUT interface eth0.2206   # Infra ETS
set policy route CEPH-MSS-OUT interface wg0         # WireGuard
```

> **Avant d'activer le flag** : ajuster `mss_out_interfaces` — la policy route VyOS matche sur
> l'**interface d'entrée** (ajouter `eth1` si un accès WAN direct est prévu). Vérifier au
> tcpdump, sur la version VyOS déployée : (a) `tcp flags SYN` matche aussi le SYN-ACK
> (ajouter une règle `syn,ack` sinon), (b) la casse du flag est acceptée (`SYN` vs `syn`).

`1460 = 1500 − 40` (MTU du chemin le plus étroit moins en-têtes TCP/IP). À adapter si le
chemin entier passe en 9216 (MSS 9176). Autoriser également l'ICMP *Fragmentation Needed*
(Type 3 Code 4) pour que PMTUD fonctionne en secours.

Tests vérifiables (remplacent « tester le jumbo ↔ 1500 ») :
- `ping -M do -s 1472` passe ; `-s 1473` renvoie un ICMP *frag-needed* (Type 3 Code 4).
- `tcpdump` d'un **SYN et d'un SYN-ACK** traversant VyOS : MSS 1460 dans les deux sens
  (vérifier que `tcp flags SYN` matche aussi le SYN-ACK sur la version retenue).
- `iperf3` TCP dans les deux sens + un flux S3 réel.


**Routage asymétrique à traiter à ce moment-là** (clients S3 externes) : une requête entre par
VyOS sur le VLAN16, mais la réponse d'un PVE sourcée en `10.0.16.1X` suivrait la route par
défaut via VLAN21 (pas via VLAN16, sauf si la source est dans 10.0.16.0/24). Pistes :
policy routing source-based sur les PVE (`ip rule from 10.0.16.0/24 lookup <table>` + route
retour vers le client, `rp_filter=2` sur `vmbr1.16`) ou RGW derrière un VIP/reverse proxy côté
VyOS. À valider avec les zones firewall, pour chaque interface d'entrée listée dans
`mss_out_interfaces` (LAN 21, ETS 2206, WireGuard).

⚠️ Le clamp ne agit que sur les **nouvelles** connexions TCP et seulement sur un chemin
**routé** — il ne corrige pas un décalage MTU sur un lien L2 (d'où le test du §5).

## 9. Phase 4 — Nettoyage

- Retirer le CIDR `10.0.21.0/24` de `public_network` (pas de « rôle Ceph sur `vmbr0` » — `vmbr0`
  est le bridge management ; le VLAN 21 reste management).
- NetBox, monitoring, `docs/VLANRegistry.md`, `docs/vyos-migration/*` (la porte #8 passe à
  « déployé » seulement au big-bang VyOS, pas pendant la migration Ceph).
- Aucune modification aux OPNsense.
- Checklist complète : `docs/ceph-vlan16-cleanup.md` (config/storage, quorum, clients MON —
  PVE, Rook, RGW, healthchecker, monitoring, NetBox).

## 10. Fichiers IaC à modifier

| Fichier | Changement |
|---|---|
| `inventories/infra/group_vars/pve.yaml` | ajout VLAN 16 dans `pve_vlans_desired` |
| `playbooks/network/update-vlans.yaml` | IP `vmbr1.16` (extends play 1) |
| `playbooks/omni/k8s-shared-vms.yaml` et équivalents | NIC VLAN16 MTU 9216 + IP statique |
| `/etc/pve/ceph.conf` et `/etc/pve/storage.cfg` | **manuel** (`pvesh`/`pveceph`, pmxcfs partagé) : `public_network`, `mon_host`, `monhost` des storages |
| CM `rook-ceph-mon-endpoints` (clés `data` + `csi-cluster-config-json`) + secret `rook-ceph-config` (`mon_host`) (2 clusters, ns `rook-ceph-external`) | endpoints MON `10.0.16.x` |
| `inventories/vyos/group_vars/vyos.yaml` | inchangé pendant la migration (garde-fou `vyos_vrrp_enabled: false`) |
| `docs/vyos-migration/*` | porte #8 mise à jour seulement au big-bang VyOS |
