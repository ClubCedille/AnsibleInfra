# Migration OPNsense → VyOS — Phase 3 : IaC et validation d'adressage

> Objectif : préconfigurer les deux VyOS sur des IP transitoires, puis leur faire
> prendre les `.1` **d'un seul coup** en éteignant les OPNsense.
> Aucune modification n'a été appliquée aux équipements dans cette phase.

---

## 1. Fichiers créés

| Fichier | Rôle |
|---|---|
| `inventories/vyos/hosts.ini` | Inventaire des deux VyOS (connexion `network_cli`, jumpbox) |
| `inventories/vyos/host_vars/vyos0{1,2}.yaml` | Priorité VRRP (200/100), port syslog (5140/5141), index de nœud |
| `inventories/vyos/group_vars/vyos.yaml` | **Source de vérité unique** : VLANs, VIP, VRID, IP transitoires, sync HA, routes, DHCP, services |
| `scripts/validate_vyos_addressing.py` | Validation croisée des IP candidates (inventaire + ARP + NetBox optionnel) |
| `playbooks/vyos/config.yaml` | Playbook de préconfiguration (`vyos.vyos.vyos_config`) |
| `playbooks/vyos/templates/config.j2` | Génération des lignes `set` (interfaces, VRRP, conntrack-sync, routes, syslog, DHCP, NAT) |
| `collections/requirements.yml` | Ajout de `vyos.vyos >= 6.2.0` |

**Règle d'adressage :** pour chaque sous-réseau, gateway = `.1` (VIP), OPNsense = `.2`/`.3`,
VyOS = **`.4`/`.5`**. Pour les sous-réseaux ne commençant pas par `.0`, on décale :
`10.10.1.128/25` → gateway `.129`, OPNsense `.130`/`.131`, **VyOS `.132`/`.133`**.
Le VLAN de sync est nouveau : `10.0.254.0/30` (tag 254), VyOS `.1`/`.2`.

**Nouveaux réseaux ajoutés après clarification :**
- Ceph `public_network` : **VLAN 16, `10.0.16.0/24`**, même pattern (VIP `.1`, VyOS `.4`/`.5`), MTU 9216.
- WireGuard : **pas de VLAN**, interface `wg0` directe, tunnel **`10.251.0.0/24`** (serveur `.1`, 7 peers `.2`–`.8`, endpoint `142.137.247.101:51820`).
- OpenVPN backup : **`10.251.1.0/24`**, nouvelle CA, serveur `.1`, port 1194.
- Liens de peering : VLSM **`10.255.255.0/24`** en `/29`, **ordre inversé** :
  VLAN 63 = `.248/29`, VLAN 64 = `.240/29`, VLAN 65 (ex-Eclipse) = `.232/29`.
  Dans chaque `/29` : `.1` = notre CARP, `.2`/`.3` = nos firewalls, `.4`/`.5`/`.6` = leur côté,
  **peering vers `.6`** (avant le broadcast `.7`). OSPF **area 0 + MD5** sur ces seuls liens.

---

## 2. Résultat de la validation (2026-12-01)

Commande :
```bash
python3 scripts/validate_vyos_addressing.py --arp-file /tmp/opencode/inventory
```

Sources croisées : inventaires Ansible (hors `inventories/vyos/`, qui est notre propre cible),
tables ARP live des deux OPNsense, et — en option — NetBox.

| Réseau | Candidats | Inventaire | ARP live | Verdict |
|---|---|---|---|---|
| lan (21) | `.4`, `.5` | libres | absents | ✅ **LIBRES** |
| cicd (40) | `.4`, `.5` | libres | absents | ✅ **LIBRES** |
| monitoring (45) | `.4`, `.5` | libres | absents | ✅ **LIBRES** |
| utilitaires (48) | `.4`, `.5` | libres | absents | ✅ **LIBRES** |
| services (500) | `.4`, `.5` | libres | absents | ✅ **LIBRES** |
| ceph-public (16) | `.4`, `.5` | libres | absents | ✅ **LIBRES** |
| k8s03 (1003) | `.132`, `.133` | libres | absents | ✅ **LIBRES** |
| k8s09 (1009) | `.4`, `.5` | **occupés** | `.5` visible | ❌ **CONFLIT** |
| k8s10 (1010) | `.4`, `.5` | libres | absents | ✅ **LIBRES** |
| k8spoc (1300) | `.4`, `.5` | libres | absents | ✅ **LIBRES** |
| eclipse (65) | `.234`, `.235` | libres | absents | ✅ **LIBRES** (nouveau `/29`) |
| peering-64 | `.242`, `.243` | libres | absents | ✅ **LIBRES** |
| peering-63 | `.250`, `.251` | libres | absents | ✅ **LIBRES** |
| WAN | `.104`, `.105` | libres | absents | ✅ **LIBRES** |

### Détail des deux anomalies

1. **`10.5.9.4` / `10.5.9.5` (k8s09)** : `10.5.9.4` = `k8s-shared-worker-5`,
   `10.5.9.5` = `k8s-shared-controlplane-3` **et réservation DHCP statique « etcd peer -
   pinned, do not remove (incident 2026-09-12) »**. Décision enregistrée : on part sur
   `.4`/`.5` et on déplace les VMs conflictuelles **avant** le cutover ; la réservation etcd
   doit être mise à jour en même temps (MAC `bc:24:11:3e:5d:71`).
   **Repli si le déplacement est impossible : `10.5.9.8` / `10.5.9.9`** (déjà prévu dans
   `vyos.yaml` comme `fallback_ip_*`).
2. ~~VLAN 65 (Eclipse, `/30`)~~ **RÉSOLU** : le lien est renuméroté en
   **`10.255.255.232/29`** (CARP `.233`, VyOS `.234`/`.235`, côté peer `.236`–`.238`, peering
   vers `.238`). Il rejoint les VLANs 63 (`.248/29`) et 64 (`.240/29`) dans le plan VLSM
   inversé sur `10.255.255.0/24`. Le `.253` dupliqué historique disparaît.

### Limites de la validation

- L'ARP ne prouve pas qu'une IP est libre : une hôte éteint n'apparaît pas. Le croisement
  NetBox était prévu mais **non exécuté** : le token est dans un vault et le fichier
  `/home/louis/CEDILLE/.vault` n'existe pas sur cette machine. Pour le lancer :
  ```bash
  python3 scripts/validate_vyos_addressing.py --arp-file /tmp/opencode/inventory \
      --netbox --vault-password-file <chemin-du-mot-de-passe>
  ```
- Le script sort en code 1 tant qu'un conflit reste ouvert — intentionnel, pour bloquer la
  migration.

---

## 3. Mécanique de bascule `.4/.5` → `.1`

1. Les VyOS sont installés via l'ISO/qcow2 custom (cloud-init : user + clé + IP transitoire).
2. Ansible pousse la config : chaque VLAN a son IP `.4`/`.5`, **aucune interface ne porte `.1`**.
   Les groupes VRRP portent `.1` mais les VyOS sont BACKUPtant que les OPNsense sont vivants
   (les préempts sont désactivés côté VyOS ou la priorité OPNsense reste plus haute).
   ⚠️ Point à tester en lab : avec VRRP, le nœud à priorité 200 **devient MASTER immédiatement**,
   même si CARP tourne encore sur `.1`. Deux solutions :
   - **a)** ne pas appliquer les groupes VRRP avant le cutover (les laisser en `disable` dans
     le template, activés par une tâche dédiée au moment T), ou
   - **b)** s'assurer que les announcements CARP et VRRP ne se télescopent pas (VRID = VHID →
     même MAC virtuel, mais deux protocoles différents émettent). **Recommandation : (a)**
     — préconfiguration sans VRRP, activation au cutover.
3. Au moment T : éteindre les deux OPNsense, puis activer les groupes VRRP (ou laisser faire
   l'élection). Le MAC virtuel `00:00:5e:00:01:<vrid>` étant identique au MAC CARP, les voisins
   n'ont pas à réapprendre l'ARP. Les paramètres `garp master-repeat/refresh` peuvent être
   ajoutés pour forcer le rafraîchissement.
4. `conntrack-sync` (VLAN 254) + `Kea HA active-passive` assurent la continuité des sessions
   et des baux.

---

## 4. État d'avancement du playbook

✅ Implémenté dans le template : interfaces VLAN + IP transitoires (dont Ceph VLAN 16 en
MTU 9216), sync VLAN 254, VRRP (**11 groupes** : 7 hérités + Ceph + 3 peering ; 1003/1010/500
décommissionnés),
conntrack-sync, routes (default + event), syslog, DHCP Kea `active-passive` avec 4 static
mappings, NAT sortant, **OSPF area 0 + MD5** sur `eth0.63/64/65` avec redistribution filtrée
(`10.0.21.50/32` uniquement).

✅ Guard `ansible.builtin.assert` dans le playbook : refuse une clé OSPF MD5 non vaultée
(`__TO_BE_VAULTED__`). À générer avec :
```bash
ansible-vault encrypt_string '<clé-16-chars>' --name vyos_ospf_md5_key_vaulted
```
et remplacer `vyos_ospf.authentication.key_vaulted` dans `group_vars/vyos.yaml`.

✅ Firewall : **baseline des 43 règles + 2 anti-lockout** générée et rendue par le template
(`vyos_firewall.yaml`), avec descriptions et `opnsense_seq` traçables.

❌ À ajouter / adapter **avant** toute exécution en production :
- [ ] **Adapter** les 43 règles à la nouvelle architecture (baseline seulement).
- [ ] `policy route` pour le `reply-to` ETS (VLAN 2206).
- [ ] Redirection `8081 → 10.0.21.248:25565` et NAT isakmp.
- [ ] WireGuard : `wg0` sans VLAN, `10.251.0.0/24`, 7 peers `.2`–`.8` — **clés à régénérer**
      (aucune clé historique migrée) via variable vaultée.
- [ ] OpenVPN backup : `10.251.1.0/24`, nouvelle CA, serveur `.1`, port 1194.
- [ ] Tâche d'activation/désactivation VRRP au cutover (recommandation : groupes `disable` avant T0).
- [ ] Résolution des conflits `10.5.9.4/.5` (reste le seul blocage d'adressage).

**Hors-spec, documenté pour une itération ultérieure :** migration du NAS `10.0.21.50`
vers un nouveau sous-réseau et définition des patterns d'accès S3 aux données. Les seules
routes annoncées en OSPF restent `10.0.21.50/32` pour l'instant.

---

## 4ter. Garde-fous de préconfig (revue PR #128)

Quatre variables globales, toutes **`false` par défaut**, empêchent tout service actif avant le
cutover T0 : `vyos_vrrp_enabled`, `vyos_dhcp_enabled`, `vyos_ospf_enabled`, `vyos_nat_enabled`.
Le template émet `set high-availability vrrp group <name> disable` et n'émet **aucune** ligne
DHCP/OSPF/NAT tant que ces variables sont à `false`. La tâche d'activation dédiée (TODO du
playbook) devra faire `delete ... disable` puis repousser avec les variables à `true`.

Autres corrections appliquées : router-id OSPF unique par nœud (`vyos_ospf_router_id` dans
host_vars), ancrage `10.0.21.50/32` par `interface eth0.21`, `network broadcast`, clé MD5 en
`no_log: true` / `diff: false`, `eth0` en MTU 9216 + vifs à 1500 explicite, 11 groupes VRRP,
description WAN corrigée, DHCP avec `name-server` `10.0.48.11/.12`, `domain-name etsmtl.club`,
`default-router` partout, `subnet_id` explicite et pool k8s09 démarrant en `.11`, NAT pour
`21,40,45,48,1009,1300`, et règles firewall d'autorisation VRRP/OSPF/conntrack/DHCP HA/SSH.

✅ **Correction (2026-12-03) :** `1009` (k8s09) **reste en production** et garde son NAT.
Les VLANs **1003 (k8s03), 1010 (k8s10) et 500 (services)** sortent de production : marqués
`decommission: true` dans `vyos.yaml`, ils n'ont plus ni interface, ni VRRP, ni DHCP, ni
règles firewall. Le nombre de groupes VRRP passe de **14 à 11**.

## 4bis. Clés et firewall — réponses aux questions ouvertes

### Clé OSPF MD5 : c'est celle de qui ?

C'est la **clé d'authentification de l'area OSPF 0**, partagée entre **tous les routeurs qui
parlent OSPF sur les trois liens de peering** : nos deux VyOS **et** le routeur de l'infra
externe en face. Ce n'est **pas** une clé de « clients downstream » au sens DHCP/VPN : les
hôtes qui reçoivent simplement les routes n'en ont pas besoin. En revanche, tout voisin
OSPF sur `eth0.63/64/65` doit avoir **la même clé et le même key-id** (ici `key-id 1`).

→ On **génère cette clé nous-mêmes** (16 caractères max), on la vaultée dans Ansible, et on la
transmet à l'équipe de l'infra externe par un canal sécurisé. Si l'infra externe impose sa
propre clé, on remplace la nôtre — mais dans tous les cas elle doit rester hors du Git.

```bash
ansible-vault encrypt_string '<16-chars>' --name vyos_ospf_md5_key_vaulted
```

### Clés WireGuard / OpenVPN : génération en place ?

Oui — et c'est même le plus propre puisqu'on ne migre **aucune** clé ni certificat historique :

- **WireGuard** (`wg0`, `10.251.0.0/24`, 7 peers) : générer sur le VyOS lui-même au premier
  boot (`wg genkey` → clé privée, `wg pubkey` → clé publique). La privée reste dans
  `/config/auth/wg0.key` (persistant après `save`) — **jamais dans le repo**. Les publiques
  des 7 peers sont seules nécessaires dans la config.
- **OpenVPN backup** (`10.251.1.0/24`) : générer une **nouvelle CA**, un certificat serveur
  et les certificats clients avec `easy-rsa` (package ajouté à l'ISO) — idéalement sur une VM
  CA dédiée, acceptables sur le routeur pour un usage club, à condition de sauvegarder
  `/config/auth/` hors repo.
- Les seeds cloud-init peuvent porter les premières clés, mais il est préférable de les
  générer **après** mise en place des VMs et de les archiver dans le vault / coffre club.
- Le playbook Ansible ne doit contenir **que des références** à des variables vaultées,
  jamais de matériel secret en clair.

### Firewall : baseline des 43 règles

`inventories/vyos/group_vars/vyos_firewall.yaml` contient les **43 règles live traduites**
(Interface `optX` → `eth0.<tag>`, `pass` → `accept`, `any` → omit, `reply-to` conservé en
commentaire pour adaptation en policy route), plus **2 règles anti-lockout** explicites
(SSH/443 depuis le LAN). Le template émet :

- `state-policy established/related accept` (équivalent du `keep state` de pf),
- `forward`/`input` en `default-action drop`, `output` en `accept`,
- une règle par ligne d'origine avec `description` traçable (`opnsense_seq`).

⚠️ **Cette baseline est un point de départ, pas la cible.** Elle sera modifiée pour la
nouvelle architecture (segmentation, Ceph, peering OSPF, restrictions d'accès). Les
descriptions d'origine sont conservées pour faciliter l'audit de chaque règle.

---

## 5. Commandes utiles

```bash
# Validation d'adressage seule
python3 scripts/validate_vyos_addressing.py --arp-file /tmp/opencode/inventory

# Préconfiguration (dry-run Ansible)
ansible-playbook -i inventories/vyos/hosts.ini playbooks/vyos/config.yaml --check

# Application
ansible-playbook -i inventories/vyos/hosts.ini playbooks/vyos/config.yaml
```
