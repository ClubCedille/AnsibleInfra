# Migration OPNsense → VyOS — Phase 2 : compatibilité et build ISO

> **Références :** documentation VyOS `rolling` (tenue pour fiable, équivalent ≈ 1.5),
> collection Ansible `vyos.vyos` v6.2.0, repo `~/Cedille/vyos-cloudinit-images` (branche main +
> modifications CSGames2027 non commitées).
> Ce document répond à : *qu'est-ce que VyOS supporte / ne supporte pas, et que mettre dans l'ISO ?*

---

## 1. Verdict rapide

Tous les **services critiques** de la paire OPNsense ont un équivalent VyOS, mais
**quatre points demandent une adaptation réelle** et ne sont pas des traductions 1:1 :

1. `reply-to` (pf, utilisé pour le VLAN 2206 ETS) → **policy routing** à reconstruire.
2. NAT `round-robin` (Minecraft `8081 → 10.0.21.248:25565`) → **IPVS virtual-server** ou règle unique.
3. `pfsync` + XMLRPC → **VRRP sync-group + conntrack-sync** sur le nouveau VLAN 254.
4. DHCP : **Kea** remplace ISC dhcpd, avec un modèle de données différent (shared-network/subnet/subnet-id).

Le DNS (BIND/Unbound) est **sorti du routeur** (décision phase 1), ce qui supprime le seul
service sans équivalent natif simple.

---

## 2. Matrice de compatibilité

| Service OPNsense | Équivalent VyOS | Statut | Note |
|---|---|---|---|
| CARP (10 VIP, vhid 1-7/17-19) | `high-availability vrrp group` + `vrid` | ✅ | **Réutiliser les mêmes vhid comme vrid** : le MAC virtuel `00:00:5e:00:01:<id>` reste identique → continuité ARP. |
| pfsync | `service conntrack-sync` | ✅ | Binding **obligatoire** à un `vrrp sync-group`. Unicast sur VLAN 254 /30 (`peer <ip>`, port UDP 3780 par défaut). |
| XMLRPC config sync | Ansible `vyos.vyos` | ✅ | Plus de sync automatique : toute config passe par IaC (source de vérité = repo). |
| Pare-feu pf (43 règles) | `firewall ipv4 input/forward` (nftables, syntaxe rolling) | ⚠️ | Règles à réécrire. Anti-lockout et bogons ne sont plus générés : à expliciter. |
| `reply-to` (ETS) | `policy route` (table de routage par source) | ⚠️ | Pas d'équivalent direct. À valider en lab avec le flux SMB/NFS `10.194.24.0/24`. |
| NAT sortant (par VLAN) | `nat source` (`masquerade` ou translation `142.137.247.101`) | ✅ | `port 1024:65535` à vérifier (VyOS masquerade utilise la plage completo). |
| NAT `static-port` isakmp | `nat source` sans translation de port | ⚠️ | À confirmer : le maintien du port source UDP/500 est critique pour IPsec. |
| Redirection `8081` → `10.0.21.248:25565` | `nat destination` | ⚠️ | `round-robin` pf non traduit ; une seule cible → règle simple OK. |
| Serveur DHCP ISC | `service dhcp-server` (**Kea**) | ⚠️ | shared-network / subnet / `subnet-id`, ranges, `static-mapping` (MAC etcd), options 3/6/15/119/26/43/114 supportées. |
| DHCP HA (2 serveurs) | Kea HA `active-passive` (TCP 647) OU contrôle par script de transition VRRP | ⚠️ | À trancher : avec VRRP, les deux Kea écoutent sur leurs IP physiques. Recommandation : **Kea HA active-passive** + conntrack-sync, ou `transition-script` pour démarrer/arrêter Kea. |
| VLAN 802.1Q sur trunk | `set interfaces ethernet eth0 vlan <tag>` → `eth0.<tag>` | ✅ | Modèle **historique OPNsense** ; le déploiement VyOS utilise des interfaces directes (`vm_nets` : `eth1`, `eth12`, …), le tagging est fait côté PVE (voir doc 05 §2). |
| MTU 9216 (Ceph) | `set interfaces ethernet eth0.15 mtu 9216` | ✅ | Jumbo frames supportés sur sous-interfaces VLAN. |
| WireGuard (7 peers) | `interfaces wireguard wg0` | ✅ | Nouvelle instance dans un nouveau VLAN (décision phase 1). |
| OpenVPN serveur | `openvpn server` natif | ✅ | Nouvelle CA / nouveau subnet (décision phase 1). |
| IPsec (charon, NAT isakmp) | `vpn ipsec` (strongSwan) | ✅ | Modules Ansible `vyos_vpn_ipsec` / `vyos_vpn_ipsec_s2s` disponibles. |
| Routes statiques ETS/event | `protocols static` | ✅ | Module `vyos_static_routes`. |
| Syslog-ng → Alloy :5140/5141 | `system syslog remote <ip> port <port> protocol udp` | ✅ | **Natif** — `syslog-ng`/`rsyslog` dans l'ISO n'est pas nécessaire (mais demandé, voir §4). |
| Telegraf `prometheus_client` | `node_exporter` (+ collecteur `textfile` maison) | ⚠️ | Métriques VRRP/DHCP/VPN via un script `/config/scripts/` exposé en `textfile`. |
| BIND zones primaires | — | ❌ | **Déplacé vers VM dédiée** (décision phase 1). |
| Unbound + DoT | `service dns forwarding` (PowerDNS recursor) | ⚠️ | DoT/forward conditionnel à valider ; hors routeur de toute façon. |
| IDS/Netflow/monit (désactivés) | — | ❌→✅ | On ne les réactive pas. |
| Interface graphique | CLI only | ❌ | Différence de culture : tout passe par Ansible + `show` commands. |
| `config.xml` | `config.boot` (CLI `set`/`show`) | ⚠️ | Plus d'édition XML directe. |

### Points de vigilance détaillés

- **VRID = VHID** : conserver 1, 2, 3, 4, 5, 6, 7, 17, 18, 19. Le MAC virtuel reste le même,
  ce qui évite un rafraîchissement ARP massif lors du cutover. Activer `rfc3768-compatibility`
  uniquement si l'on veut une interface virtuelle dédiée (utile pour les NAT dont l'interface
  entrante est le VIP — voir la doc).
- **`sync-group` obligatoire** : tous les groupes VRRP doivent être membres d'un sync-group,
  sinon conntrack-sync refuse le commit. Cela garantitque les 10 VIP basculent ensemble.
- **Priorités** : `vyos01` = 200 (master), `vyos02` = 100 (backup), équivalent advskew 0/100.
  Prévoir `preempt-delay >= purge-timeout` (60s) pour laisser le backup recevoir les entrées
  conntrack avant de reprendre.
- **Anti-lockout** : OPNsense autorise SSH/HTTP/HTTPS depuis le LAN par défaut. VyOS ne le fait
  pas : il faut des règles `input` explicites, sinon on se verrouille dehors après le cutover.
- **Firewall à l'itération** : le warning de la doc est important — au boot, les interfaces sont
  configurées **avant** l'application du firewall. Prévoir une fenêtre où le trafic n'est pas
  filtré, donc ne pas exposer le WAN avant que les règles soient commitées.

---

## 3. Approche IaC (preview phase 3)

Collection `vyos.vyos` v6.2.0 — modules disponibles et leur usage :

| Domaine | Module | Commentaire |
|---|---|---|
| Interfaces / VLAN | `vyos_interfaces`, `vyos_vlan`, `vyos_l3_interfaces` | Couvre le trunk + `eth0.<tag>` + MTU |
| HA | `vyos_ha` | VRRP / virtual-server |
| Firewall | `vyos_firewall_rules`, `vyos_firewall_global`, `vyos_firewall_interfaces` | Nouvelle syntaxe rolling |
| NAT | `vyos_nat` | source + destination |
| Routes | `vyos_static_routes` | ETS/event |
| Syslog | `vyos_logging_global` | remote Alloy |
| SNMP / NTP / users / system | `vyos_snmp_server`, `vyos_ntp_global`, `vyos_user`, `vyos_system` | Monitoring de base |
| **DHCP / conntrack-sync / WG / OpenVPN / IPsec détail / scripts** | **pas de module dédié** | **Jinja → `vyos_config` avec lignes `set ...`** |

Connexion : `ansible_connection: network_cli`, `ansible_network_os: vyos`,
`ansible_python_interpreter: /usr/bin/python3` (voir doc VyOS Ansible).
Le premier boot reste géré par **cloud-init** (user + clé SSH + IP mgmt), puis Ansible prend le relais.

---

## 4. Build ISO — état actuel et propositions

### État actuel du repo `vyos-cloudinit-images`

- Base : `vyos-build` branche **`rolling`** (`vyos-999.2026xxxx`), donc **pas de version LTS**.
- Déjà inclus : `cloud-init`, `qemu-guest-agent`, branding Cedille (splash + métadonnées ISO).
- Modification CSGames2027 non commitée : sortie **qcow2** au lieu de ISO (idéal Proxmox),
  `--custom-package qemu-guest-agent`, `BUILD_BY` personnalisé.
- Validation : cloud-init applique user SSH + IP dès le premier boot, installation non-interactive
  sur disque validée (3 partitions, reboot sur disque via `-boot order=c,once=d`).

**Recommandation :** épingler le build (`VYOS_BUILD_REF` = commit/tag daté, pas `rolling`) et
conserver l'artefact qcow2 par date, car une ISO rolling peut changer de syntaxe de config
d'un build à l'autre (le passage au nouveau firewall nftables en est la preuve).

### Packages demandés

| Package | Raison | Note |
|---|---|---|
| `node_exporter` | Remplace Telegraf pour CPU/mem/disque/réseau | À installer via `--custom-package` (VyOS build le fournit ? à confirmer au build). |
| `openvpn` | Nouvelle instance backup | Déjà natif dans VyOS ; `easy-rsa` utile pour la nouvelle CA. |
| `syslog-ng` / `rsyslog` | Syslog conservé | **Redondant** : `system syslog remote` suffit. À n'ajouter que si formatter spécifique requis. |
| `fastfetch` / `neofetch` | « ludique » | ✅ Ajouté — parfait pour un banner post-login rigolo sur les routeurs. |
| `vyos-cloudinit-images` branding | Déjà présent | Conservé. |

### Suggestions complémentaires (utiles + ludiques)

**Observabilité / diagnostic**
- `tcpdump`, `mtr`, `iperf3`, `netcat-openbsd` — diagnostic réseau de base (très utile pour valider le cutover).
- `jq`, `yq` — manipulation des sorties JSON/YAML dans les scripts de collecte.
- `python3-requests` — pour un collecteur `textfile` qui interroge l'API VyOS / `show` commands.
- `lm-sensors` (faible valeur en VM), `smartmontools` (inutile en VM) — **à éviter**.

**Exploitation / confort**
- `htop` ou `btop`, `tmux`, `vim`, `git`, `curl`, `wget`, `bat`, `fzf`.
- `rclone` + `restic` — **backup chiffré de `config.boot`** vers le NAS `10.0.21.50`, en réponse
  directe à votre souhait d'« autre solution de backup ». À combiner avec un cron/systemd timer
  poussé par Ansible.

**Sécurité / service**
- `strongswan`, `wireguard-tools` — déjà dans VyOS, ne pas dupliquer.
- `prometheus-node-exporter` si le nom de paquet Debian diffère de `node_exporter` (à vérifier au premier build).
- `bind9-utils` (`dig`, `nslookup`) — très pratique pour valider le DNS déplacé et les forwarders.
- `nmap` (ludique + utile), `figlet`/`cowsay` (ludique, avec fastfetch au login).

### Pièges de build à anticiper

1. `--custom-package` empile les paquets : `--custom-package cloud-init --custom-package
   qemu-guest-agent --custom-package node_exporter --custom-package fastfetch ...`.
2. Certains paquets Debian ne sont pas dans les dépôts VyOS (ex. `neofetch` peut nécessiter
   `universe`/backports). À tester incrémentalement ; prévoir un fallback `fastfetch` seul.
3. L'EULA interdit de redistribuer l'image avec la marque VyOS — le repo gère déjà le branding,
   **ne pas retirer ce patch** en ajoutant des paquets.
4. Le runner Forgejo `kvm-runner` est monocabine (1 job à la fois) : prévoir le build en dehors
   des pics CI.

---

## 5. À valider en lab avant migration (checklist phase 2)

- [ ] Build ISO/qcow2 avec la liste de packages ci-dessus + épinglage du ref.
- [ ] Boot QEMU : cloud-init crée le user + clé SSH + IP mgmt ; Ansible `vyos.vyos` se connecte.
- [ ] VRRP : **12 groupes** (wan, lan, cicd, monitoring, utilitaires, ceph, k8s-shared,
      k8s-poc, 3 peering, ETS ; 1003/1010/500 décommissionnés), VRID séquentiels 2–13
      (`vm_nets`), priority 200/100, GARP configurés, sync-group unique, `show vrrp`.
- [ ] conntrack-sync sur VLAN 254 /30 en unicast, `show conntrack-sync status/statistics`.
- [ ] DHCP Kea **active-passive** : ranges, **4 static mappings etcd**, options, TCP 647 sur VLAN 254.
- [ ] Firewall : équivalent des 43 règles + anti-lockout explicite ; test `reply-to`/policy route ETS.
- [ ] NAT : sortant, `8081 → 10.0.21.248`, isakmp `static-port`.
- [ ] WireGuard **sans VLAN** (`wg0`, `10.251.0.0/24`, 7 peers) + OpenVPN (`10.251.1.0/24`,
      nouvelle CA) : handshake depuis l'extérieur sur `142.137.247.101`.
- [ ] OSPF **area 0 + MD5** sur `eth9`/`eth10`/`eth11` (`pve_iname` de eclipse/peering-64/peering-63) :
      `show ip ospf neighbor`, clé vaultée, redistribution filtrée à `10.0.21.50/32`
      (métrique 20 sur vyos01 / 200 sur vyos02).
- [ ] Syslog vers Alloy :5140/5141 + métriques node_exporter/textfile dans Grafana.
- [ ] Ceph **VLAN 16 / `10.0.16.0/24`** : MTU 9216, VRRP `.1`, physiques `.4`/`.5`
      (L2 plat et jumbo déjà en place avant le cutover — portée PR #129).
- [ ] Cutover big-bang : les VRID n'étant pas les VHID CARP, vérifier le réapprentissage ARP
      et l'efficacité des GARP (`show vrrp`, `show arp` chez les voisins).

---

## 6. Décisions (toutes tranchées)

| Sujet | Décision |
|---|---|
| DHCP HA | **Kea `active-passive`**, sync sur TCP 647 / VLAN 254 |
| NAT isakmp `static-port` | Conservé dans l'état final (union contrôlée) ; effet réel à valider en lab |
| Ceph | **VLAN 16, `10.0.16.0/24`**, MTU 9216, même pattern de VRRP |
| WireGuard | **Pas de VLAN**, `wg0`, tunnel `10.251.0.0/24` |
| OpenVPN backup | **`10.251.1.0/24`**, nouvelle CA, aucun certificat migré |
| Peering | `/29` inversés sur `10.255.255.0/24` : VLAN63 `.248`, VLAN64 `.240`, VLAN65 `.232` |
| OSPF | **Area 0 + MD5**, redistribution limitée à `10.0.21.50/32` |
| Routeur-id OSPF | VIP du lien `peering-63` (`10.255.255.249`) |

**Hors-spec (itération future documentation) :** migration du NAS `10.0.21.50` vers un nouveau
sous-réseau et patterns d'accès S3 aux données. Les routes OSPF annoncées restent limitées au
`/32` du NAS pour l'instant.
