# Migration OPNsense → VyOS — Phase 3bis : mapping `config.j2` → modules `vyos.vyos`

> Objectif : remplacer le playbook unique `playbooks/vyos/config.yaml` + `templates/config.j2`
> (poussée brute de lignes `set` via `vyos_config`) par des playbooks par sous-tâche utilisant
> les modules de ressource de la collection `vyos.vyos` (6.2.0), partout où c'est possible.
>
> **Source de vérité des interfaces : `vm_nets` (host_vars)** — `pve_iname` = nom d'interface
> généré par Proxmox, `vlan` = tag côté bridge PVE (le tag n'est plus visible dans VyOS :
> fini le trunk `eth0` + sous-interfaces `eth0.<tag>`). `vyos_networks` est **déprécié** :
> il ne doit plus alimenter aucun playbook.

---

## 1. Recensement de `templates/config.j2`

| § | Lignes | Ce que génère le template | Garde-fou | Modules de remplacement |
|---|--------|---------------------------|-----------|--------------------------|
| 1 | 11–18 | Trunk : `eth0 mtu 9216`, `eth0 vlan <tag>` par réseau, description + adresse + MTU de `eth0.<tag>` | — | `vyos_interfaces` (description, MTU) + `vyos_l3_interfaces` (IP) — **sans `vifs`** |
| 2 | 19–23 | Lien de sync HA : `eth0.254` + IP sync `/30` | — | idem (§1) — net `ha-sync` |
| 3 | 24–27 | WAN : `eth1` MTU 1500, description, IP `/24` | — | idem (§1) — net `wan` |
| 4 | 29–42 | VRRP : 11 groupes (interface, vrid, VIP, priorité, preempt-delay, `disable`), `sync-group ALL_VIPS` | `vyos_vrrp_enabled` | **`vyos_ha`** (`vrrp.groups` + `sync_groups` + `global_parameters.version`) |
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

**Sans interface dans `vm_nets`** (donc ni interface, ni VRRP, ni règle) :
`services` (500), `k8s03` (1003), `k8s10` (1010) — cohérent avec `decommission: true`.
**ETS (2206)** : 14 règles firewall + TODO policy route le référencent, mais aucune interface
→ **question ouverte §7.1**.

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
| `20_ha_vrrp.yaml` | 11 groupes VRRP (désactivés en préconfig), sync-group, version 2 ; conntrack-sync | `vyos_ha` + `vyos_config` (conntrack-sync) |
| `30_routing.yaml` | route par défaut + 4 routes événement | `vyos_static_routes` |
| `40_ospf.yaml` | OSPF area 0 + MD5 sur `eth9`/`eth10`/`eth11`, export filtré `10.0.21.50/32` | `vyos_ospfv2` + `vyos_ospf_interfaces` + `vyos_prefix_lists` + `vyos_route_maps` + `vyos_static_routes` (+ `vyos_config` pour `area 0` par interface) |
| `50_syslog.yaml` | syslog Alloy (port par nœud) | `vyos_logging_global` |
| `60_dhcp.yaml` | Kea : ranges, options, static mappings, HA active-passive | `vyos_config` (pas de module) |
| `70_nat.yaml` | NAT source 6 VLANs + port-forward 8081→25565 ; (NAT isakmp à valider en lab) | `vyos_nat` (+ `vyos_config` pour isakmp) |
| `80_firewall.yaml` | state-policy, default-actions, 43+2 règles remappées sur `pve_iname`, règles contrôle 900–940 | `vyos_firewall_global` + `vyos_firewall_rules` |
| `90_vpn.yaml` | WireGuard + OpenVPN (squelette, clés vaultées à générer) | `vyos_config` (pas de module) |
| `99_checks.yaml` | contrôles après commit | `vyos_command` |
| `vyos.yaml` | orchestrateur (`import_playbook` dans l'ordre ci-dessus) | — |

**Mécanique de préconfig / cutover (inchangée) :** les quatre garde-fous
(`vyos_vrrp_enabled`, `vyos_dhcp_enabled`, `vyos_ospf_enabled`, `vyos_nat_enabled`,
+ `vyos_vpn_enabled` pour le VPN) restent à `false` jusqu'à T0. L'activation au cutover =
re-pousser les playbooks avec `-e "vyos_vrrp_enabled=true ..."` : avec `vyos_ha`, la ligne
`disable` du groupe disparaît proprement (contrairement à l'ancien `delete ... disable`
manuel documenté dans le runbook §4).

---

## 4. Variables à nettoyer (suivi de la dépréciation de `vyos_networks`)

| Variable | Action |
|----------|--------|
| `vyos_networks` (group_vars) | **dépréciée** — plus aucun playbook ne doit la lire. À supprimer une fois le brouillon validé. |
| `vyos_decommissioned_interfaces` | remplacée par « interface absente de `vm_nets` » (filtre automatique dans `80_firewall.yaml`). |
| `vyos_ospf.interfaces: [eth0.63, eth0.64, eth0.65]` | **périmé** → `[eth9, eth10, eth11]` (ou dérivé de `vm_nets` par noms de nets `[eclipse, peering-64, peering-63]`). |
| `vyos_services.dhcp.ranges` (clés `k8s09`…) | alias ou renommage → `k8s-shared`. |
| `vyos_services.nat.nat_vlans` (clés `k8s09`, `k8spoc`) | alias ou renommage → `k8s-shared`, `k8s-poc`. |
| `vyos_ha.sync_ip_01/02` | conservé (les IP de sync ne sont pas mutuellement visibles dans `vm_nets`), mais doit rester aligné sur l'entrée `ha-sync`. |
| `hosts.ini` : `ansible_user=admin` | contredit par `ansible_user: localadmin` en group_vars (qui prime) ; à harmoniser. |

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

1. **Architecture interface** — `02-compatibilite` (L39 : « VLAN 802.1Q sur trunk → `eth0.<tag>` »),
   `04-runbook` (porte 2 : « branchées sur le même trunk que les OPNsense ») et tout `03`
   décrivent toujours le modèle trunk + sous-interfaces avec WAN sur `eth1`. **Périmé** :
   `vm_nets` définit 12 interfaces directes `eth0`–`eth11`, le tagging se fait côté PVE,
   WAN = `eth0`. Toute la doc 02/03/04 doit être re-lue à la lumière de `vm_nets`.
2. **VRID** — ⚠️ **conflit direct**. `04-runbook` T0-4 justifie la bascule sans réapprentissage
   ARP par « VRID = VHID → même MAC virtuel que keepalived ». Les VRID de `vyos_networks`
   (wan 1, lan 2, cicd 17, monitoring 18, utilitaires 19, ceph 16, k8s09 5, k8spoc 7,
   eclipse 65, peering 63/64) correspondent à cette logique ; ceux de `vm_nets` sont
   séquentiels 2–12 et ne correspondent **pas** aux VHID CARP. Si `vm_nets` prime, les MAC
   virtuelles changent → réapprentissage ARP sur tout le LAN au T0 + GARP indispensables.
   **À trancher (§7.2).**
3. **Interfaces OSPF** — `02`/`03`/`04` et `vyos_ospf.interfaces` citent `eth0.63/64/65` →
   réalité `vm_nets` : `eth9` (eclipse), `eth10` (peering-64), `eth11` (peering-63).
4. **Blocage 10.5.9.x** — `03` §4 : « Résolution des conflits `10.5.9.4/.5` (reste le seul
   blocage d'adressage) ». **Périmé** : le repli `.8`/`.9` est actif dans `vm_nets`
   (porte 6 ✅ dans `04`).
5. **Hostname** — ni `config.j2` ni la doc ne configurent `set system hostname`, alors que
   `vyos_hostname` est défini en host_vars et asserté dans `config.yaml`. **Écart** : les
   VyOS conservent le hostname cloud-init. Corrigé dans le brouillon (`00_hostname.yaml`).
6. **`01-inventaire` L56** — WireGuard `10.254.0.0/24` : corrigé en `10.251.0.0/24` dans
   02/03/04, la doc 01 est restée sur l'ancienne valeur.
7. **Noms de réseaux** — `vyos_services.dhcp.ranges` et `nat_vlans` utilisent `k8s09`/`k8spoc`
   vs `k8s-shared`/`k8s-poc` dans `vm_nets`. Risque de range/NAT « orphelins » si non aliasés.
8. **`hosts.ini`** — `ansible_user=admin` dans `[vyos:vars]` vs `localadmin` en group_vars
   (group_vars prime, donc OK en pratique, mais trompeur).
9. **Porte 15 du runbook** — « VLAN 16 et VLAN 254 créés sur NX-OS **et tous les trunks
   (PVE, k8s, VyOS)** » : avec des interfaces directes, la VM VyOS n'est plus sur un trunk ;
   seul PVE fait le tagging (le port PVE du VyOS ne doit pas filtrer ces VLANs).
10. **Module `vyos_ospf_interfaces` sans option `area`** — la doc (02 §checklist) suppose
    que le module couvre tout ; en réalité il faut compléter avec `vyos_config`
    (3 lignes `area 0`).
11. **`eth0 mtu 9216` parent** — `03` §4ter documente « `eth0` en MTU 9216 + vifs à 1500
    explicite » ; sans trunk, seule `eth5` est en 9216.
12. **Firewall baseline** — les 45 règles de `vyos_firewall.yaml` citent les anciens noms
    (`eth1`, `eth0.21`, `eth0.40`, `eth0.254`, `eth0.1300`, `eth0.2206`, …). Remappage
    mécanique fait dans `80_firewall.yaml` ; les 14 règles ETS `eth0.2206` n'ont pas de
    correspondante → **question §7.1**.
13. **`config.yaml` actuel** — le commentaire « les VIP `.1` ne sont PAS configurées comme
    adresses d'interface » reste vrai et est repris par les playbooks brouillon (les VIP
    n'apparaissent que dans `vyos_ha`/VRRP).
14. **Nombre de groupes VRRP** — « 11 groupes » (03 §4ter, 04 T0-4) : cohérent avec
    `vm_nets` (12 nets − ha-sync = 11). ✅

---

## 7. Questions ouvertes

1. **ETS / VLAN 2206 — résolu (2026-12-04)** — interface ajoutée dans `vm_nets` des deux
    VyOS : `name: ets`, `pve_iname: eth12`, `vlan: 2206`, IP nœud `10.194.24.202/.203`,
    VIP `10.194.24.201`, `vrid: 13` (12e groupe VRRP ; nouveau déploiement → simple
    apprentissage ARP, pas de réapprentissage). Les 14 règles `eth0.2206` redeviennent
    live via l'alias `vyos_iface_alias`. **À faire côté PVE** : trunk VLAN 2206 +
    port de la VM (voir porte 15 du runbook).
2. **VRID / MAC virtuelles** — `vm_nets` (2–12) ou les VRID « = VHID CARP » de
   `vyos_networks` ? Si `vm_nets` prime, prévoir le réapprentissage ARP au T0 et valider
   les GARP (`garp master-repeat/refresh` via `vyos_ha global_parameters`).
3. **Règles firewall `vtun0`/`wg0` — tranché (2026-12-04)** — les 6 règles VPN sont
    différées par la variable `vyos_firewall_skip_vpn_rules` (group_vars, défaut `false`) :
    passer `-e vyos_firewall_skip_vpn_rules=true` tant que `90_vpn` n'a pas tourné ;
    la bascule s'effectue avec le déploiement VPN (règles émises à ce moment).

 ---

 ## 8. Enseignements de la validation (smoke test, ansible-core 2.21.4)

Le rendu Jinja de tous les brouillons a été validé par un playbook local
(localhost, vraies données d'inventaire vault dummifié, asserts de valeur) sur les
deux nœuds : **100 % vert** (39 tâches, 0 échec). Comptes de référence validés
(avec l'interface `ets` en `vm_nets` et les règles VPN émises) :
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

- **`net_alias` / `net_alias_inv`** (`includes/vyos_guards.yaml`) — `vyos_services.dhcp.ranges`
  et `nat_vlans` sont encore indexés par les **anciens** noms (`k8s09`, `k8spoc`) ;
  `vm_nets` itère sur les **nouveaux** noms. Deux alias inverses sont donc portés par
  les guards ; tout renommage des clés de group_vars impose de les supprimer en
  conséquence (§4).
- **Noms de shared-network DHCP** — les lignes Kea passent sur les noms `vm_nets`
  (`k8s-shared`, pas `k8s09`) : à vérifier que les baux / la réplication Kea HA
  n'exigent pas la compatibilité de nom au T0 (commentaire dans `60_dhcp.yaml`).
- **`default_action` du firewall** — il vit dans `rule_sets[].default_action`
  (input/forward = `drop`, output = `accept`) ; `vyos_firewall_global` ne porte que
  le `state_policy` (established/related).
