# Migration OPNsense → VyOS — Phase 1 : inventaire, différences, état final validé

> **Date du relevé live :** 2026-12-01 (SSH lecture seule via `localadmin@142.137.247.108`).
> **Périmètre :** paire `opnsense01/02.prod.etsmtl.club` (`10.0.21.2` / `10.0.21.3`).
> `10.0.21.1` est le **VIP CARP** (gateway) partagé, pas un nœud distinct. Les routeurs
> événementiels (VLAN 66-69) et `OPNsense.lanets.ca` (172.16.10.2) sont **hors périmètre**.
> **Méthode :** collecte sans secrets (champs whitelistés côté serveur) ; données brutes dans
> `/tmp/opencode/inventory/` (`opnsense0{1,2}.json`, `deep0{1,2}.txt`, `plugins0{1,2}.json`).
>
> ⚠️ Ce document corrige plusieurs affirmations des docs historiques
> (`docs/opnsense-rules-analysis.md`, `docs/OpnsenseInternalETSMTL.md`) :
> la version est **26.7.10p1 / FreeBSD 15.1**, il y a **43 règles nommées** (pas 18) et
> **10 VIP CARP** (pas 6).

---

## 1. État live des deux nœuds

| | `opnsense01` (.2) | `opnsense02` (.3) |
|---|---|---|
| OS | OPNsense 26.7.10p1 / FreeBSD 15.1 | idem |
| Rôle CARP | **MASTER** (advskew 0) | **BACKUP** (advskew 100) |
| LAN (VLAN 21) | `10.0.21.2/24` | `10.0.21.3/24` |
| WAN | `vtnet1` = `142.137.247.102/24` (iface `wan`) | `vtnet1` = `142.137.247.103/24` (iface `opt1`) |
| Sync HA | `vtnet2` = `10.255.254.253/30` | `vtnet2` = `10.255.254.254/30` |
| pfsync | `syncpeer 10.255.254.254`, `syncok: 1`, v1400 | `syncpeer 10.255.254.253`, `syncok: 1`, v1400 |
| XMLRPC | `synchronizetoip 10.255.254.254` | absent (backup) |
| Syslog | Alloy `10.0.21.95:5140` | Alloy `10.0.21.95:5141` |
| Telegraf | activé (`prometheus_client`, intervalle 10s) | activé (config équivalente) |

**Règles pf live :** 144 lignes sur `.2`, 117 sur `.3` (80 communes). L'écart est almost
entièrement dû au VLAN 2206 / IPsec / redirections présents sur `.2` seulement, et aux
règles CI/CD dont les libellés d'interface diffèrent.

---

## 2. Interfaces et VLANs (union des deux nœuds)

Tous les VLANs sont portés par le trunk `vtnet0`. Le WAN est `vtnet1`, la sync `vtnet2`.

| Tag | Rôle | Réseau | VIP CARP | `.2` (if / IP) | `.3` (if / IP) |
|----:|------|--------|----------|----------------|----------------|
| 21 | LAN / management | `10.0.21.0/24` | `10.0.21.1` (vhid 2) | lan / `.2` | lan / `.3` |
| 40 | CI/CD | `10.0.40.0/24` | `10.0.40.1` (vhid 17) | opt1 / `.2` | opt2 / `.3` |
| 45 | Monitoring | `10.0.45.0/24` | `10.0.45.1` (vhid 18) | opt2 / `.2` | opt4 / `.3` |
| 48 | Utilitaires | `10.0.48.0/24` | `10.0.48.1` (vhid 19) | opt4 / `.2` | opt6 / `.3` |
| 65 | Eclipse (conservé) | `10.255.255.252/30` | — | opt14 / `.253` | opt14 / `.253` (⚠️ IP dupliquée) |
| 500 | services (k8s) | `10.5.0.0/24` | `10.5.0.1` (vhid 4) | opt5 / `.2` | opt5 / `.3` |
| 1003 | k8s03 (sandbox) | `10.10.1.128/25` | `10.10.1.129` (vhid 3) | opt3 / `.130` | opt3 / `.131` |
| 1009 | k8s09 (shared) | `10.5.9.0/24` | `10.5.9.1` (vhid 5) | opt10 / `.2` | opt10 / `.3` |
| 1010 | k8s10 (prod-v2) | `10.5.10.0/24` | `10.5.10.1` (vhid 6) | opt13 / `.2` | opt13 / `.3` |
| 1300 | k8s poc | `10.0.130.0/24` | `10.0.130.1` (vhid 7) | opt16 / `.2` | opt16 / `.3` |
| **2206** | **Infra ETS** | DHCP `10.194.24.0/24` | — | **opt6 / DHCP (présent)** | **absent** |
| — | WAN | `142.137.247.0/24` | `142.137.247.101` (vhid 1) | wan / `.102` | opt1 / `.103` |
| — | Sync (vtnet2) | `10.255.254.252/30` | — | `.253` | `.254` |
| — | WireGuard | `10.251.0.0/24` | — | wg0 (pas d'IP config.xml) | wg0 (idem) |

**Observation :** la numérotation `optX` diverge entre nœuds. La migration VyOS doit
utiliser des **noms normalisés par tag VLAN** (`vlan21`, `vlan40`, …) et non des `optX`.

### VIP CARP — 10 entrées

| vhid | Interface logique | VIP | advskew `.2` / `.3` |
|-----:|-------------------|-----|---------------------|
| 1 | WAN | `142.137.247.101` | 0 / 100 |
| 2 | LAN | `10.0.21.1` | 0 / 100 |
| 3 | k8s03 | `10.10.1.129` | 0 / 100 |
| 4 | services | `10.5.0.1` | 0 / 100 |
| 5 | k8s09 | `10.5.9.1` | 0 / 100 |
| 6 | k8s10 | `10.5.10.1` | 0 / 100 |
| 7 | k8s poc | `10.0.130.1` | 0 / 100 |
| 17 | CI/CD | `10.0.40.1` | 0 / 100 |
| 18 | Monitoring | `10.0.45.1` | 0 / 100 |
| 19 | Utilitaires | `10.0.48.1` | 0 / 100 |

---

## 3. Routage et liens distants (à conserver — décision utilisateur)

| Destination | Gateway | Description |
|---|---|---|
| `0.0.0.0/0` | `WAN_GW` = `142.137.247.1` (monitoring désactivé) | Default |
| `10.66.0.0/16` | `Infra_Event_GW` = `10.0.21.221` | EventPlayers |
| `10.67.0.0/16` | `Infra_Event_GW` | EventManagement |
| `10.68.0.0/16` | `Infra_Event_GW` | EventChallenges |
| `10.69.0.0/16` | `Infra_Event_GW` | EventBackup |

**VLAN 2206 (Infra ETS)** : interface en DHCP sur `.2`, `reply-to (vtnet0_vlan2206 10.194.24.1)`,
trafic SMB/NFS vers `10.194.24.45` et `10.0.21.50` (NAS). NAT IPsec/isakmp vers
`10.194.24.0/24` et vers le WAN. **Présent sur `.2` uniquement** → à reproduire explicitement
sur la nouvelle paire (union contrôlée).

---

## 4. Firewall (43 règles nommées + règles générées)

Les règles sont stockées sous `<OPNsense><Firewall><Filter>` et non sous `<filter>`.
Séquences et groupes :

| Séquences | Groupe | Contenu |
|---|---|---|
| 10–50 | WAN | WG UDP/51820, OpenVPN UDP/1194 in+out, ICMP in+out (dst `142.137.247.101`) |
| 100–110 | LAN | allow `10.0.21.0/24` → any (v4 + v6) |
| 200–210 | OpenVPN | allow in/out |
| 300–330 | k8s | allow all in (opt3/5/10/13) |
| 340/345/330 | k8s poc | `10.0.130.0/24` → mgmt, → any ; mgmt → poc |
| 400–410 / 500–510 | WireGuard | allow in/out (interface dédiée + groupe) |
| 600 | HA | sync depuis `10.255.254.252/30` |
| 700–760, 820, 830 | CI/CD (VLAN 40) | DNS 53, HTTPS 443, HTTP 80, ICMP, Proxmox 8006, SSH 22 vers mgmt/66/67 |
| 830–843 | ETS_Interne (VLAN 2206) | SMB 445/139/137-138 + NFS 2049/111 → `10.194.24.45` et `10.0.21.50` |

**Générées par OPNsense** : default deny, antispoof par interface, anti-lockout
(SSH/HTTP/HTTPS sur LAN), IPv6 RFC4890, bogons/private sur WAN, règles DHCP.

**Redirections (`.2` seulement)** :
- `142.137.247.102:8081` (tcp+udp, toutes interfaces) → `10.0.21.248:25565` (serveur Minecraft).
- `10.194.24.45` → `10.0.21.50` pour SMB/NFS (voir ci-dessus).
- `no rdr` pour SSH/HTTP/HTTPS vers le firewall lui-même.

**NAT sortant** : une règle par VLAN interne → `142.137.247.101` (port 1024:65535), plus
les règles isakmp `static-port` (WAN + VLAN 2206) et `round-robin` vers `10.0.21.248:25565`.

---

## 5. DHCP (ISC DHCP — Kea désactivé)

| Interface / VLAN | `.2` range | `.3` range | Écart |
|---|---|---|---|
| k8s03 (1003) | `.130–.254`, gw `.129` | idem | ✅ |
| services (500) | scope sans bail | scope sans bail | ✅ |
| k8s09 (1009) | `.10–.254`, gw `.1` | **`.1–.254`** | ⚠️ chevauche le gateway |
| k8s10 (1010) | `.10–.254` | **`.2–.254`** | ⚠️ divergence |
| CI/CD (40) | `.10–.254` | **range `10.10.1.2–126` (ancien k8s02)** | ⚠️ faux réseau |
| Monitoring (45) | `.10–.254` | **range `10.5.4.2–254` (ancien k8s04)** | ⚠️ faux réseau |
| Utilitaires (48) | `.10–.254` | pas de DHCP (interface `opt6`) | ⚠️ divergent |
| LAN (21) | `.10–.245` (désactivé) | idem | ✅ |

**Réservations statiques (`.2` uniquement, k8s09)** : `k8s-shared-controlplane-0/1/2/3`
→ `10.5.9.6/.7/.10/.5`, décrites *« etcd peer - pinned, do not remove (incident 2026-09-12) »*.
→ Le conflit `10.5.9.5` identifié plus haut est donc **une réservation etcd critique**, pas
une IP libre.

---

## 6. VPN et services

### WireGuard « breaking-glass » (les deux nœuds, endpoint `142.137.247.101:51820`)
Tunnel `10.254.0.1/24`, peer DNS `1.1.1.1`, 7 peers :
Cydrick (`.5,.6`), aime (`.9`), Louis (`.2`), Max (`.10`), Matai2 (`.8`), Max2 (`.11`), Julien2 (`.12`).
`.3` porte `carp_depend_on` (correctif actif/actif historique).
**Décision :** on **refait le setup** dans un **nouveau VLAN dédié**, sans reprendre clés ni config ;
le principe « accès à tous les sous-réseaux breaking glass » est conservé.

### OpenVPN « sysadmin »
Instance UDP/1194 sur `142.137.247.101`, `192.168.254.0/24`, auth locale,
`client-to-client` + `duplicate-cn`, push routes `10.0.21.0/24`, `172.16.0.0/16`,
`10.5.0.0/24`, `172.137.247.0/24`. Export profile hostname `142.137.247.101`.
**Décision :** nouvelle CA, nouveau subnet, **en backup** de WireGuard ; aucun certificat migré.

### IPsec
Uniquement des paramètres `charon` (pas de tunnel défini) + les NAT isakmp ci-dessus.
À conserver dans l'état final (union contrôlée).

### DNS (à sortir du routeur)
- **BIND** : zones primaires `etsmtl.club` et `cedille.club` (ACL `10.0.0.0/8`).
- **Unbound** : résolveur, DoT vers `1.1.1.1`/`1.0.0.1`, forward
  `shared.cedille.club` → `10.0.21.1:53530`.
**Décision :** déplacer vers une **VM dédiée** avant la migration.

### Monitoring
- **Syslog** : syslog-ng → Alloy `10.0.21.95`, ports **5140** (`.2`) / **5141** (`.3`) — **conservé**.
- **Telegraf** : `prometheus_client`, inputs cpu/disk/diskio/mem/processes/system/net/pf — **à remplacer**
  par node_exporter + sonde VRRP + compteurs nftables/DHCP/VPN.
- Autres plugins : IDS **désactivé**, Netflow **désactivé**, Kea **désactivé**, monit désactivé,
  Hostwatch activé, QemuGuestAgent activé.

---

## 7. Ceph (contexte de la refonte)

Lu sur `pve01` : `public_network = 10.0.21.0/24`, `cluster_network = 10.0.15.0/24`,
mons/public_addr `10.0.21.51–58`. VLAN 15 = `vmbr1.15`, **MTU 9216**.
**Décision :** nouveau VLAN dédié pour le `public_network` (MTU 9216), accès L2 direct pour
les nœuds TalOS, **mais** un lien configuré sur VyOS pour de futurs accès routés. CIDR/tag à
fixer en phase 2/3.

---

## 8. Différences `.2` vs `.3` — synthèse

| Élément | `.2` | `.3` | Traitement retenu |
|---|---|---|---|
| VLAN 2206 + NAT IPsec + redirections | ✅ | ❌ | **Union** : reproduit sur les deux VyOS |
| Règles CI/CD (700-760) | interface `opt1` | interface `opt2` | Normaliser en `vlan40` |
| DHCP k8s09 / k8s10 | `.10–.254` | `.1–.254` / `.2–.254` | Reprendre `.2` (master) |
| DHCP CI/CD / Monitoring | bons réseaux | anciens réseaux k8s02/k8s04 | Reprendre `.2` |
| Static maps etcd | ✅ | ❌ | **Conserver** (incident 2026-09-12) |
| Interface optX | wan/opt1/… | opt1/opt2/… | Noms normalisés côté VyOS |
| Port syslog | 5140 | 5141 | Conserver les deux ports dans Alloy |
| `carp_depend_on` WG | absent | présent | Nouvelle implémentation, sans migration |

---

## 9. État final validé (cible nouvelle paire)

**Conserver (union contrôlée)** :
- 10 VIP (mêmes adresses, mêmes vhid) → bascule VRRP big-bang.
- 43 règles nommées + règles générées équivalentes, NAT sortant, redirections `8081` et ETS.
- VLANs 21, 40, 45, 48, 65, 500, 1003, 1009, 1010, 1300, 2206 + sync.
- Routes ETS/event, NAT IPsec, syslog vers Alloy.
- DHCP avec les ranges de `.2` **et** les 4 réservations etcd.

**Modifier / refaire** :
- HA : `pfsync` + XMLRPC → **VRRP + conntrack-sync sur un nouveau VLAN /30 (tag 254)**.
- WireGuard : nouveau VLAN dédié, nouvelle instance, mêmes 7 peers fonctionnels.
- OpenVPN : nouvelle CA, nouveau subnet, rôle backup.
- Métriques : Telegraf → node_exporter (+ sonde VRRP, compteurs firewall/DHCP/VPN).
- DNS BIND/Unbound → VM dédiée (hors routeur).
- Ceph : nouveau `public_network` dédié MTU 9216 + lien VyOS pour routage futur.

**Supprimer** : Kea/IDS/Netflow/monit désactivés, configurations VPN existantes (clés/certs),
`optX` au profit de noms VLAN normalisés.

**Conflits IP (résolus en phase 3)** : `10.5.9.4` (k8s-shared-worker-5) et `10.5.9.5`
(k8s-shared-controlplane-3, **réservation etcd pinned**) → repli sur `.8`/`.9` activé dans
`vm_nets` (host_vars), VMs conservées en place. Le VLAN 65 (/30) historique n'avait pas de
place pour deux IP de routeur ; il est renuméroté en `10.255.255.232/29` (doc 03).

---

## 10. Décisions utilisateur enregistrées

| Sujet | Décision |
|---|---|
| Périmètre | Paire prod `.2`/`.3` seulement ; `10.0.21.1` = VIP CARP |
| Accès live | Lecture seule, sans secrets (respecté) |
| IP routeurs | 2 premières IP libres après le gateway ; conflits notés |
| Services | Firewall/NAT/DHCP + WG refait + OpenVPN backup ; syslog conservé |
| Ceph | Nouveau VLAN dédié MTU 9216, L2 direct + lien VyOS pour routage futur |
| Bascule | Big-bang, OPNsense éteints, VRRP + conntrack-sync |
| VyOS | Repo `~/Cedille/vyos-cloudinit-images`, base ≈ 1.5 rolling |
| IaC | `vyos.vyos` + Jinja dans AnsibleInfra |
| Cutover | Maintenance + rollback |
| Nommage | `vyos01/02`, tout renommer |
| DNS | VM dédiée |
| Liens distants | Tout conserver |
| Source de vérité | Union contrôlée |
| Lien HA | Nouveau VLAN 254 /30 |
| ISO | node_exporter, openvpn+easy-rsa, syslog-ng/rsyslog + exploration de packages |

---

## Annexe — fichiers sources de l'inventaire

`/tmp/opencode/inventory/` : `opnsense01.json`, `opnsense02.json` (config whitelistée + pf live),
`deep01.txt`, `deep02.txt` (XML structure, gateways, CARP, NAT, pf complets),
`plugins01.json`, `plugins02.json` (sections `OPNsense.*`), `targeted01.txt` (VPN/syslog/telegraf),
`analysis.txt`, `pf_policy.txt`, `rules_table.py`.

> Ces fichiers contiennent des données de production (topologie, MACs, endpoints). Les stocker
> hors du dépôt Git est volontaire ; seul ce document synthétique est versionné.
