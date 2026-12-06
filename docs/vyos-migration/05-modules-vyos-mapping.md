# Migration OPNsense → VyOS — Phase 3bis : mapping `config.j2` → modules `vyos.vyos`

> Objectif : remplacer le playbook unique `playbooks/vyos/config.yaml` + `templates/config.j2`
> (poussée brute de lignes `set` via `vyos_config`) par des playbooks par sous-tâche utilisant
> les modules de ressource de la collection `vyos.vyos` (6.2.0), partout où c'est possible.
>
> **Source de vérité des interfaces : `vm_nets` (host_vars)** — `pve_iname` = nom d'interface
> généré par Proxmox, `vlan` = tag côté bridge PVE (le tag n'est plus visible dans VyOS :
> fini le trunk `eth0` + sous-interfaces `eth0.<tag>`). `vyos_networks` a été **supprimé**
> des group_vars : plus aucune interface ni IP d'interface n'est lue depuis les group_vars.
> Les paramètres de service partagés (HA sans IP, routes, DHCP, NAT, OSPF, VPN) restent
> dans `group_vars/vyos.yaml` ; les valeurs déjà présentes dans `vm_nets` (sync, VIP WAN,
> routeurs DHCP, interfaces OSPF) en sont dérivées par `includes/vyos_guards.yaml`.

---

## 1. Recensement de `templates/config.j2`

| § | Lignes | Ce que génère le template | Garde-fou | Modules de remplacement |
|---|--------|---------------------------|-----------|--------------------------|
| 1 | 11–18 | Trunk : `eth0 mtu 9216`, `eth0 vlan <tag>` par réseau, description + adresse + MTU de `eth0.<tag>` | — | `vyos_interfaces` (description, MTU) + `vyos_l3_interfaces` (IP) — **sans `vifs`** |
| 2 | 19–23 | Lien de sync HA : `eth0.254` + IP sync `/30` | — | idem (§1) — net `ha-sync` |
| 3 | 24–27 | WAN : `eth1` MTU 1500, description, IP `/24` | — | idem (§1) — net `wan` |
| 4 | 29–42 | VRRP : 12 groupes (interface, vrid, VIP, priorité, preempt-delay, `disable`), `sync-group ALL_VIPS`, GARP | `vyos_vrrp_enabled` | **`vyos_ha`** (`vrrp.groups` + `sync_groups` + `global_parameters.version/garp`) |
| 5 | 44–54 | conntrack-sync : failover-mechanism vrrp, interface + peer + port, accept-protocol, purge-timeout, startup-resync | — | **`vyos_config`** — pas de module (`vyos_ha` ne couvre que `high-availability` = VRRP + L4-LB) |
| 6 | 56–60 | Routes statiques : défaut → `142.137.247.1`, 4 routes événement → `10.0.21.221` | — | `vyos_static_routes` |
| 7 | 62–83 | OSPF : router-id, `passive-interface default`, area 0 + MD5, par interface : area/passive/network broadcast/md5-key, ancrage statique `10.0.21.50/32` via interface, prefix-list + route-map `OSPF-EXPORT`, `redistribute static`, log-adjacency | `vyos_ospf_enabled` (bloc entier) | `vyos_ospfv2` + `vyos_ospf_interfaces` + `vyos_prefix_lists` + `vyos_route_maps` + `vyos_static_routes` — **à compléter par `vyos_config` pour `set protocols ospf interface <if> area 0`** (absent du module, voir §6.10) |
| 8 | 85–88 | Syslog remote : host, facility all / level info, protocol udp, port par nœud (5140/5141) | — | `vyos_logging_global` (`hosts`) |
| 9 | 90–112 | DHCP Kea : shared-network par range (subnet-id, range, default-router, name-server, domain-name), 4 static-mappings etcd, HA `active-passive` (source-address, name, remote, status primary/secondary) | `vyos_dhcp_enabled` (bloc entier) | **`vyos_config`** — pas de module DHCP dans la collection |
| 10 | 114–122 | NAT source : 1 règle/VLAN (`outbound-interface eth1`, source subnet, translation `142.137.247.101`) | `vyos_nat_enabled` (bloc entier) | `vyos_nat` (`config.nat.source.rule`) |
| 11 | 124–152 | Firewall : `state-policy established/related accept`, default-actions (input/forward drop, output accept), 43 règles baseline + 2 anti-lockout (depuis `vyos_firewall.yaml`, filtre des interfaces décommissionnées) | — | `vyos_firewall_global` (`state_policy`) + `vyos_firewall_rules` (rule-sets `input`/`forward`/`output`) |
| 12 | 154–176 | Règles contrôle : VRRP (proto 112), OSPF (proto 89), conntrack-sync UDP/3780, DHCP HA TCP/647, SSH mgmt depuis LAN | — | `vyos_firewall_rules` (rule-set `input`) |
| 13 | 178–188 | Commentaires « À AJOUTER avant cutover » : policy route ETS reply-to, port-forward 8081 + NAT isakmp, WireGuard, OpenVPN, Ceph | — | policy route → **`vyos_config`** (pas de module) ; port-forward → `vyos_nat` (`config.nat.destination.rule`) ; isakmp → **`vyos_config`** (à valider en lab) ; WG/OVPN → **`vyos_config`** (pas de module, confirmé) ; Ceph → déjà §1 (net `ceph-public`) |

**Ce que `config.j2` ne fait PAS** (à ajouter dans les nouveaux playbooks) :

- `set system hostname` — jamais émis, alors que `vyos_hostname` existe en host_vars et que
  `config.yaml` fait un assert dessus → ajout `vyos_hostname` dans le playbook interfaces.
- Port-forward `8081 → 10.0.21.248:25565` (TODO du template) → playbook NAT.
- Policy route ETS `reply-to` (TODO, à valider en lab) → playbook `vyos_config`.
- WireGuard / OpenVPN (TODO, clés à régénérer) → playbook dédié `vyos_config`.

---

## 2. Mapping des interfaces (ancienne → nouvelle, source de vérité `vm_nets`)

| Net (`vm_nets`) | `pve_iname` | Ancien (config.j2) | IP transitoires | VIP | VRID (`vm_nets`) | MTU |
|-----------------|-------------|--------------------|-----------------|-----|------------------|-----|
| wan | **eth0** | eth1 | 142.137.247.104 / .105 | .101 | 2 | 1500 |
| lan | **eth1** | eth0.21 | 10.0.21.4 / .5 | .1 | 3 | 1500 |
| cicd | **eth2** | eth0.40 | 10.0.40.4 / .5 | .1 | 4 | 1500 |
| monitoring | **eth3** | eth0.45 | 10.0.45.4 / .5 | .1 | 5 | 1500 |
| utilitaires | **eth4** | eth0.48 | 10.0.48.4 / .5 | .1 | 6 | 1500 |
| ceph-public | **eth5** | eth0.16 | 10.0.16.4 / .5 | .1 | 7 | **9216** |
| ha-sync | **eth6** | eth0.254 | 10.0.254.1 / .2 (`/30`) | — | — (pas de VRRP) | 1500 |
| k8s-shared | **eth7** | eth0.1009 | 10.5.9.8 / .9 | .1 | 8 | 1500 |
| k8s-poc | **eth8** | eth0.1300 | 10.0.130.4 / .5 | .1 | 9 | 1500 |
| eclipse | **eth9** | eth0.65 | 10.255.255.234 / .235 | .233 | 10 | 1500 |
| peering-64 | **eth10** | eth0.64 | 10.255.255.242 / .243 | .241 | 11 | 1500 |
| peering-63 | **eth11** | eth0.63 | 10.255.255.250 / .251 | .249 | 12 | 1500 |
| ets | **eth12** | eth0.2206 | 10.194.24.202 / .203 | .201 | 13 | 1500 |

**Sans interface dans `vm_nets`** (donc ni interface, ni VRRP, ni règle) :
`services` (500), `k8s03` (1003), `k8s10` (1010) — retirés du plan (ex-`decommission: true`).
**ETS (2206)** : 14 règles firewall + TODO policy route → interface `eth12` ajoutée en
`vm_nets` (§7.1 résolu).

Points de bascule à noter :

- **WAN passe de `eth1` à `eth0`** (premier port PVE) ; LAN passe de `eth0.21` à `eth1`.
  Impact : NAT `outbound-interface`, ancrage statique `10.0.21.50/32` (→ `eth1`),
  toutes les règles firewall, syslog… tout ce qui citait un nom d'interface.
- **Plus de `eth0 mtu 9216` « parent »** : la contrainte jumbo-trunk disparaît, seul
  `eth5` (Ceph) est en 9216, les autres en 1500 (`item.mtu | default(1500)`).
- **VLAN 247 du WAN** est appliqué côté PVE (bridge `vmbr1`) : dans VyOS, `eth0` est une
  interface simple, sans suffixe.
- **IP k8s-shared = `.8`/`.9`** (le repli est maintenant actif dans `vm_nets`, plus `.4`/`.5`).

---

## 3. Playbooks brouillon (structure)

Chemin : `playbooks/vyos/`. Convention commune : `hosts: vyos`, `connection: network_cli`,
`gather_facts: false`, `import_tasks: includes/vyos_guards.yaml` (asserts + variables dérivées
de `vm_nets`, via `items2dict(key_name='name', value_name='pve_iname')`). Tous les modules de ressource sont en **`state: merged`** dans le brouillon
(même sémantique « ajout sans suppression » que l'ancien `vyos_config`) ; basculer en
`replaced`/`overridden` **après validation en lab** pour une convergence stricte — attention à
la granularité de purge par module.

| Fichier | Sous-tâche | Modules |
|---------|-----------|---------|
| `includes/vyos_guards.yaml` | asserts (OS, hostname, clé OSPF vaultée), maps dérivées (`iface_by_net` via `items2dict(key_name='name', value_name='pve_iname')`, `vrrp_nets`, alias nets/interfaces) | — |
| `00_hostname.yaml` | hostname + domaine | `vyos_hostname` |
| `10_interfaces.yaml` | interfaces, descriptions, MTUs, IP des 12 nets | `vyos_interfaces` + `vyos_l3_interfaces` |
| `20_ha_vrrp.yaml` | 12 groupes VRRP (désactivés en préconfig), sync-group, version 2, GARP ; conntrack-sync | `vyos_ha` + `vyos_config` (conntrack-sync) |
| `30_routing.yaml` | route par défaut + 4 routes événement | `vyos_static_routes` |
| `40_ospf.yaml` | OSPF area 0 + MD5 sur `eth9`/`eth10`/`eth11`, export filtré `10.0.21.50/32` | `vyos_ospfv2` + `vyos_ospf_interfaces` + `vyos_prefix_lists` + `vyos_route_maps` + `vyos_static_routes` (+ `vyos_config` pour `area 0` par interface) |
| `50_syslog.yaml` | syslog Alloy (port par nœud) | `vyos_logging_global` |
| `60_dhcp.yaml` | Kea : ranges, options, static mappings, HA active-passive | `vyos_config` (pas de module) |
| `70_nat.yaml` | NAT source 6 VLANs + port-forward 8081→25565 ; (NAT isakmp à valider en lab) | `vyos_nat` (+ `vyos_config` pour isakmp) |
| `80_firewall.yaml` | state-policy, default-actions, 43+2 règles remappées sur `pve_iname`, règles contrôle 900–940 | `vyos_firewall_global` + `vyos_firewall_rules` |
| `90_vpn.yaml` | WireGuard + OpenVPN (squelette, clés vaultées à générer) | `vyos_config` (pas de module) |
| `99_checks.yaml` | contrôles après commit | `vyos_command` |
| `vyos.yaml` | orchestrateur (`import_playbook` dans l'ordre ci-dessus) | — |
| `vyos_cutover.yaml` | point d'entrée T0 : confirmation + re-push avec garde-fous levés | `import_playbook` + `assert` |

**Mécanique de préconfig / cutover (inchangée) :** les quatre garde-fous
(`vyos_vrrp_enabled`, `vyos_dhcp_enabled`, `vyos_ospf_enabled`, `vyos_nat_enabled`,
+ `vyos_vpn_enabled` pour le VPN) restent à `false` jusqu'à T0. L'activation au cutover =
passer par `playbooks/vyos/vyos_cutover.yaml` (`-e vyos_cutover=true`) qui re-pousse les
playbooks avec les flags à `true` : avec `vyos_ha`, la ligne `disable` du groupe disparaît
proprement (contrairement à l'ancien `delete ... disable` manuel). Le rollback = re-push de
`vyos.yaml` sans le flag (runbook §3).

---

## 4. Variables nettoyées (source de vérité = `vm_nets` en host_vars)

| Variable | Action |
|----------|--------|
| `vyos_networks` (group_vars) | ✅ **supprimé** — plus aucune interface/IP d'interface dans les group_vars. Le validateur d'adressage et le template de référence lisent `vm_nets`. |
| `vyos_decommissioned_interfaces` | ✅ supprimée — « interface absente de `vm_nets` » (filtre automatique dans `80_firewall.yaml`). |
| `vyos_ospf.interfaces` | ✅ supprimée — les interfaces OSPF sont dérivées des nets `eclipse`/`peering-64`/`peering-63` (`ospf_ifaces` dans les guards). |
| `vyos_ha.sync_vlan/sync_subnet/sync_ip_01/02` | ✅ supprimées — dérivées de l'entrée `ha-sync` de chaque host_vars (`sync_iface`, `sync_subnet`, `peer_sync_ip`). |
| `vyos_remote_links.default_gateway` | ✅ supprimé — `gateway` du net `wan` (`wan_gateway`). |
| `vyos_services.dhcp.ranges[].router`, `nat.outbound_vip`, `wireguard/openvpn.endpoint_vip` | ✅ supprimés — dérivés des VIP `vm_nets` (`vip_by_net`, `wan_vip`). |
| `vyos_services.ceph.public_network/vlan/mtu`, `remote_links.ets.vlan/source_net` | ✅ remplacés par une référence `net: ceph-public` / `net: ets` ; subnet/VLAN/MTU viennent de `vm_nets`. |
| `vyos_services.dhcp.ranges` / `nat.nat_vlans` | ✅ renommés `k8s-shared`/`k8s-poc` (alignés sur `vm_nets`, ids NAT 100–150 conservés). |
| `hosts.ini` : `ansible_user=admin` | ✅ harmonisé en `localadmin` (comme `group_vars/vyos.yaml`). |
| `vyos_firewall.yaml` (`interface`, `source`, `destination`) | ⚠️ Baseline historique : les interfaces sont remappées sur `pve_iname` via `vyos_iface_alias` et les sous-réseaux locaux dérivés de `vm_nets`. À réécrire en noms de réseaux lors de l'adaptation firewall (TODO). |

### 4.1. Alternative documentée (PR kumulus #118) — NON appliquée

L'approche de la PR #118 consiste à centraliser les blocs d'adresses dans
`group_vars/all/subnets.yaml` (`subnets: {mgmt: 10.100.110.0/24, ...}`) puis à dériver les
IP dans les host_vars avec `ansible.utils.nthhost` (ex. `subnets.wan | nthhost(221)`).
Elle réduirait la duplication des IP entre les deux host_vars, au prix d'un couplage
entre le group_vars et la numérotation de chaque réseau (indices à adapter pour les `/29`
et le repli `.8`/`.9` de `k8s-shared`).

**Décision actuelle :** `vm_nets` (host_vars) reste la source unique, avec des valeurs
explicites par hôte. Si la factorisation devient souhaitable, prévoir d'ajouter
`ansible.utils` explicitement dans `collections/requirements.yml` avant d'adopter ce pattern.

---

## 5. Ce qui reste en `vyos_config` (absence de module)

| Fonction | Raison |
|----------|--------|
| conntrack-sync | `vyos_ha` ne couvre que `high-availability` (VRRP + L4-LB), pas `service conntrack-sync` |
| DHCP (Kea) | aucun module DHCP dans `vyos.vyos` |
| WireGuard / OpenVPN | confirmé : pas de module VPN WG/OVPN |
| Policy route (reply-to ETS) | aucun module `policy route` dans la collection |
| NAT isakmp (rewriting IPsec) | aucune option isakmp dans `vyos_nat` — ligne à valider en lab |
| `set protocols ospf interface <if> area 0` | option `area` absente de `vyos_ospf_interfaces` |

---

## 6. Différences doc ↔ mise en place (tâche 3)

1. **Architecture interface — résolu** — `vm_nets` définit 13 interfaces directes
   `eth0`–`eth12`, le tagging se fait côté PVE, WAN = `eth0`. `02`/`03`/`04` ont été
   relues ; le template de référence a été converti à `vm_nets`.
2. **VRID — tranché (§7.2)** — les VRID séquentiels de `vm_nets` (2–13) priment sur les VHID
   CARP historiques. Le MAC virtuel change donc : réapprentissage ARP au T0 + GARP
   configurés (`vyos_ha.garp` → `global-parameters garp master-repeat/refresh`).
3. **Interfaces OSPF — résolu** — dérivées de `vm_nets` (`ospf_ifaces` = `eth9`, `eth10`,
   `eth11`) ; plus de liste figée `vyos_ospf.interfaces`.
4. **Blocage 10.5.9.x — résolu** — repli `.8`/`.9` actif dans `vm_nets` (porte 6 ✅ en `04`).
5. **Hostname — résolu** — `00_hostname.yaml` pousse `vyos_hostname` (host_vars).
6. **`01-inventaire` WireGuard — corrigé** — `10.251.0.0/24` dans 01/02/03/04.
7. **Noms de réseaux — résolu** — `dhcp.ranges`/`nat_vlans` alignés sur `k8s-shared`/`k8s-poc`.
8. **`hosts.ini` — résolu** — `localadmin` aligné sur `group_vars/vyos.yaml`.
9. **Porte 15 du runbook — résolu** — plus de trunk côté VyOS : seul PVE tague les VLANs.
10. **Module `vyos_ospf_interfaces` sans option `area`** — complément `vyos_config`
    (3 lignes `area 0`) conservé dans `40_ospf.yaml`.
11. **`eth0 mtu 9216` parent — résolu** — plus de trunk ; seule `eth5` (Ceph) est en 9216.
12. **Firewall baseline** — les 45 règles `vyos_firewall.yaml` citent les anciens noms ;
    remappage mécanique vers `pve_iname` via `vyos_iface_alias` dans `80_firewall.yaml`.
    Les règles ETS `eth0.2206` redeviennent live via `ets` (§7.1). Réécriture complète
    des `source`/`destination` en noms de réseaux : TODO d'adaptation firewall.
13. **`config.yaml` / `config.j2`** — conservés comme référence de parité uniquement ;
    convertis à `vm_nets` (plus de lecture de `vyos_networks`) et non utilisés par
    l'orchestrateur `vyos.yaml`.
14. **Nombre de groupes VRRP — 12** (13 nets − `ha-sync`), dont ETS. ✅

---

## 7. Questions ouvertes

1. **ETS / VLAN 2206 — résolu (2026-12-04)** — interface ajoutée dans `vm_nets` des deux
    VyOS : `name: ets`, `pve_iname: eth12`, `vlan: 2206`, IP nœud `10.194.24.202/.203`,
    VIP `10.194.24.201`, `vrid: 13` (12e groupe VRRP ; nouveau déploiement → simple
    apprentissage ARP, pas de réapprentissage). Les 14 règles `eth0.2206` redeviennent
    live via l'alias `vyos_iface_alias`. **À faire côté PVE** : trunk VLAN 2206 +
    port de la VM (voir porte 15 du runbook).
2. **VRID / MAC virtuelles — tranché (2026-12-06)** — on garde les VRID séquentiels
   `vm_nets` (2–13) : `vm_nets` est la source de vérité, et l'ETS est un nouveau réseau
   sans VHID CARP historique. On accepte le réapprentissage ARP au T0 ; les GARP sont
   configurés via `vyos_ha` (`global_parameters.garp` : master_repeat 10, master_refresh
   300, master_refresh_repeat 3) et **doivent être validés en lab** (porte go/no-go 11).
   Le rollback reste simple : OPNsense éteints puis rallumés, leurs CARP reprennent les `.1`.
3. **Règles firewall `vtun0`/`wg0` — tranché (2026-12-04)** — les 6 règles VPN sont
    différées par la variable `vyos_firewall_skip_vpn_rules` (group_vars, défaut `false`) :
    passer `-e vyos_firewall_skip_vpn_rules=true` tant que `90_vpn` n'a pas tourné ;
    la bascule s'effectue avec le déploiement VPN (règles émises à ce moment).

 ---

 ## 8. Enseignements de la validation (smoke test, ansible-core 2.21.4)

Le rendu Jinja des brouillons a été validé par un playbook local
(localhost, vraies données d'inventaire vault dummifié, asserts de valeur) sur les
deux nœuds : **100 % vert** (39 tâches, 0 échec). ⚠️ Ce test était **hors repo**
(`/tmp/opencode/vyos_smoke.yaml`) et **antérieur** aux corrections de la revue #128
(`domain-name`, liste `ctsync_accept`, garde-fous, dérivation `vm_nets`) : il doit être
rejoué et sauvegardé dans le repo avant la porte go/no-go. Comptes de référence
attendus après correction (avec `ets` en `vm_nets` et les règles VPN émises) :
13 interfaces, 12 groupes VRRP (`disable: true`), 28 lignes DHCP + 8 lignes
static-mappings, 6 règles NAT (ids 100–150), 45 règles firewall → **42 live**
(6 input / 31 forward / 5 output ; mortes : `eth0.1003` + `eth0.500` +
`eth0.1010` ; **`vtun0`/`wg0` conservées**, voir §7.3). Avec
`-e vyos_firewall_skip_vpn_rules=true` : **36 live** (6 input / 28 forward / 2 output).

Découvertes de comportement (ansible-core 2.21.4 / collection `ansible.utils`),
intégrées aux brouillons :

| Sujet | Piège | Correction appliquée |
|-------|-------|----------------------|
| `ipaddr('network')` | ne rend **plus** le prefix (`10.5.9.0`, pas `10.5.9.0/24`) — le filtre a migré de `ansible.builtin` vers la collection `ansible.utils` | CIDR explicite : `spec \| ipaddr('network') ~ '/' ~ (spec \| ipaddr('prefix'))` |
| `loop.index` | **indisponible** dans les args de tâche (ni dans `loop_control.label`) | position via `(liste \| list).index(item)` (voir `pl_entries`, `nat_rules`) |
| List comprehensions | syntaxe Python non supportée par Jinja2 | `map('regex_replace', '^', préfixe)` et `'$'` pour le suffixe |
| `map('prefix'/'append')` | faux filtres (ce sont des *tests*) | idem `regex_replace` |
| `loop` sur un dict | refusé (« must resolve to a list ») | `static_mappings \| dict2items` |
| `>-` multi-lignes avec `{% %}` | espace de tête dans le rendu (casse les comparaisons `==` / `in`) | rendu sur une ligne unique entre guillemets (ex. `mapped` dans `80_firewall.yaml`) |
| `… \| not` | « No filter named 'not' » | `not (expr)` dans l'expression |
| `items2dict` | kwargs `key_name`/`value_name` (pas `key`/`value`) | `vm_nets \| items2dict(key_name='name', value_name='pve_iname')` |

Points de vigilance ouverts par la validation :

- **Noms de shared-network DHCP** — les lignes Kea passent sur les noms `vm_nets`
  (`k8s-shared`, pas `k8s09`) : à vérifier que les baux / la réplication Kea HA
  n'exigent pas la compatibilité de nom au T0 (commentaire dans `60_dhcp.yaml`).
  Résolu le 2026-12-04 côté inventaire : les clés `ranges`/`nat_vlans` sont renommées
  et les alias `net_alias`/`net_alias_inv` supprimés des guards (lookup direct).
- **`default_action` du firewall** — il vit dans `rule_sets[].default_action`
  (input/forward = `drop`, output = `accept`) ; `vyos_firewall_global` ne porte que
  le `state_policy` (established/related).
