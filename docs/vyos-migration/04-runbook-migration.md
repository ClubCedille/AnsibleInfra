# Migration OPNsense → VyOS — Phase 4 : runbook de cutover

> ⛔ **CE RUNBOOK N'A PAS ÉTÉ EXÉCUTÉ.** La migration est **bloquée** par les prérequis
> ci-dessous. Ce document décrit la procédure à suivre une fois les portes go/no-go levées.
>
> Stratégie retenue : **big-bang**, OPNsense éteints, VRRP actif sur les mêmes vhid,
> fenêtre de maintenance avec rollback. Aucune modification n'a été faite sur les routeurs
> en production pendant la préparation.
>
> **MAJ 2026-12-04** : le déploiement passe par les **brouillons modules**
> `playbooks/vyos/` (orchestrateur `vyos.yaml`, modules `vyos.vyos` 6.2.0 — voir
> `05-modules-vyos-mapping.md`). Les passages qui citaient `config.yaml`/`config.j2`
> sont mis à jour ; les références à l'ancien modèle (interfaces `eth0.63/64/65`)
> pointent maintenant sur les `pve_iname` réels (`vm_nets` : `eth9/eth10/eth11`).
>
> **Frontière de portée avec la PR #129** : le plan Ceph VLAN 16
> (`docs/ceph-vlan16-migration.md`) gère le L2 plat, le MTU jumbo et le lien routé/MSS ;
> ce runbook ne transfère que l'appartenance des `.1` des VLAN (big-bang OPNsense → VyOS).

---

## 1. Portes go/no-go (toutes obligatoires)

| # | Prérequis | État |
|---|---|---|
| 1 | ISO/qcow2 VyOS custom buildée et épinglée (cloud-init, qemu-guest-agent, node_exporter, openvpn/easy-rsa, syslog, fastfetch) | ⬜ à faire |
| 2 | VMs VyOS créées sur Proxmox, branchées sur le même trunk que les OPNsense (vtnet0 équivalent) | ⬜ à faire |
| 3 | Firewall 45 règles (42 live — 3 décommissionnées) + anti-lockout explicite validé en lab | ⬜ à faire |
| 4 | `policy route` ETS (reply-to) validé en lab | ⬜ à faire |
| 5 | DHCP Kea HA `active-passive` + 4 static mappings etcd validés | ⬜ à faire |
| 6 | Conflits `10.5.9.4/.5` → **repli `.8`/`.9` activé** dans `vm_nets` (host_vars), VMs conservées en place | ✅ résolu |
| 7 | ~~VLAN 65 /30~~ → renuméroté `10.255.255.232/29` ; VLAN 63 `.248/29`, VLAN 64 `.240/29` | ✅ décidé, ⬜ à configurer |
| 8 | Ceph : VLAN 16 / `10.0.16.0/24` **déjà L2 plat avant cutover** ; le cutover ajoute seulement `.1`/`.4`/`.5`. Contrôle : `ceph -s` + ping jumbo entre PVE (pas de test via VyOS) | ✅ décidé, ⬜ à valider en lab |
| 9 | WireGuard sans VLAN (`10.251.0.0/24`, 7 peers) + OpenVPN (`10.251.1.0/24`, nouvelle CA) | ✅ décidé, ⬜ clés à générer |
| 10 | OSPF area 0 + MD5 sur `eth9`/`eth10`/`eth11` (pve_iname de eclipse/peering-64/peering-63 — source `vm_nets`), clé **vaultée**, export limité à `10.0.21.50/32` | ✅ décidé, ⬜ à valider en lab |
| 11 | Stratégie d'activation VRRP au cutover validée en lab (recommandation : groupes `disable` avant T0) | ⬜ à faire |
| 12 | Backup complet des `config.xml` OPNsense + `config.boot` VyOS archivés hors repo | ⬜ à faire |
| 13 | NetBox croisé (nécessite le mot de passe Vault) | ⬜ à faire |
| 14 | Fenêtre de maintenance annoncée + contact ETS pour le lien 2206 | ⬜ à faire |
| 15 | VLAN 16, 254 **et 2206 (ETS)** créés/autorisés sur NX-OS et les trunks PVE/k8s (plus de trunk côté VyOS : interfaces directes, tagging sur PVE) — **action manuelle PVE** : VLAN 2206 tagué sur vmbr1 + port VM autorisé **avant T0** | ⬜ à faire |
| 16 | Disques des VM VyOS : **sur Ceph accepté** (les nœuds PVE ont un accès direct, pas de routage nécessaire) | ✅ décidé |

**Règle : si une ligne est ❌ ou ⬜, on ne coupe pas.**

---

## 2. Séquence

### T-7 jours
- Build ISO, tester en QEMU (cloud-init → SSH → push des brouillons modules).
- Résoudre les conflits IP (porte 6). `vm_nets` (host_vars) est la source de vérité — plus de `vyos_networks`.
- Générer/vaultier la clé OSPF MD5 (porte 10) et les clés WG / CA OpenVPN (porte 9).
- Les brouillons `playbooks/vyos/00_hostname`…`99_checks` (orchestrateur `vyos.yaml`)
  sont écrits et passent le **smoke test 41/41** (rendus Jinja/expressions validés —
  `05-modules-vyos-mapping.md` §8). Ce qui reste à valider : le push réel + les
  sections en `vyos_config` (§5 de la doc 05 : conntrack-sync, DHCP Kea, VPN,
  policy route ETS, NAT isakmp, OSPF `area`).
- Lab : rejouer les règles firewall (45 définies, 42 live — `1003`/`1010`/`500`
  décommissionnées), le NAT, le DHCP, VRRP + conntrack-sync, sur nœuds 1 et 2.
  Les brouillons sont en `state: merged` (add-only) : basculer `replaced`/`overridden`
  **après** validation en lab.

### T-1 jour
- `ansible-playbook -i inventories/vyos/ playbooks/vyos/vyos.yaml --check` → `changed=0` attendu au second passage.
- Backup des configs OPNsense (lecture seule) + des `config.boot` VyOS.
- Vérifier les métriques syslog/Grafana de référence (avant bascule) pour comparer après.
- Confirmation de la fenêtre et du numéro de contact.

### T0 — bascule (durée cible : 5–10 min)

1. **Geler les changements** : plus de modif OPNsense, plus de déploiement k8s.
2. **Préconfig final** : pousser la config VyOS **sans activer VRRP/services** —
   défaut des variables : `vyos_vrrp_enabled`/`vyos_dhcp_enabled`/`vyos_ospf_enabled`/
   `vyos_nat_enabled` = `false` (groupes VRRP en `disable`). Avec
   `-e vyos_firewall_skip_vpn_rules=true` tant que `90_vpn` n'a pas tourné (sinon les
   règles `vtun0`/`wg0` arrivent avant leurs interfaces).
   Vérifier `show interfaces`, `show dhcp server statistics`, `show conntrack-sync status`.
3. **Arrêt des OPNsense** (dans cet ordre) :
   - `opnsense02` (BACKUP) d'abord, puis `opnsense01` (MASTER).
   - Alternatively : désactiver CARP sur les deux (`ifconfig <if> vhid ...` / passage en demotion),
     puis éteindre. **Recommandé : arrêt complet des deux VM** pour éviter tout conflit ARP.
4. **Activation VRRP** : lancer `playbooks/vyos/vyos_cutover.yaml -e vyos_cutover=true`
   (confirmation de l'extinction des OPNsense, puis re-push de `vyos.yaml` avec les quatre
   garde-fous levés) — le module `vyos_ha` retire proprement le `disable` des groupes.
   Vérifier `show vrrp` → MASTER sur `vyos01` pour les **12 groupes**
   (wan, lan, cicd, monitoring, utilitaires, ceph, k8s-shared, k8s-poc, 3 peering, ETS ;
   1003/1010/500 décommissionnés). Les VRID séquentiels (2–13) ne conservent **pas** le
   MAC CARP : un réapprentissage ARP est attendu, les GARP configurés (`vyos_ha.garp`)
   sont à valider en lab (décision doc 05 §7.2).
5. **Contrôles immédiats** (≤ 2 min) :
   - `ping 10.0.21.1`, `ping 142.137.247.1` depuis un hôte du LAN.
   - `show conntrack-sync status` sur les deux nœuds.
   - `show dhcp server statistics` : baux actifs, static maps présentes.
   - `show ip ospf neighbor` : adjacences FULL sur `eth9`/`eth10`/`eth11`.
    - ETS : le VIP `10.194.24.201` répond (nouveau schéma — simple apprentissage ARP,
      pas de réapprentissage/GARP, déploiement neuf ; voir doc 05 §7.1).
   - Test WireGuard (`wg0`, `10.251.0.0/24`) + OpenVPN backup (`10.251.1.0/24`) depuis
     l'extérieur (endpoint `142.137.247.101` inchangé).
   - `dig @<IP-VM-DNS> <zone>` — **le DNS a déménagé sur une VM dédiée**, plus sur `.1`.
   - Ceph : `ceph -s` OK et `ping -M do -s 9188` entre deux PVE sur `10.0.16.x` (L2 plat,
     **pas** via le lien VyOS — le routage/MSS sont repoussés à la fin de la migration Ceph).
6. **Observation** : surveiller les graphes Grafana (syslog + node_exporter) pendant 30 min.

### T+1h — clôture
- Confirmer qu'aucune alerte monitoring nouvelle.
- Archiver les logs de cutover.
- Marquer les OPNsense comme « retirés du service » **mais laissés éteints et intactes**
  pendant au moins 7 jours (rollback).

---

## 3. Rollback

**Déclencheur :** perte de gateway `.1`, DNS cassé, DHCP sans baux, VPN down, ou anomalie Ceph.

1. **Désactiver** les groupes VRRP sur les VyOS — repousser `vyos.yaml` avec les
   variables par défaut (`vyos_vrrp_enabled=false`) : `vyos_ha` réapplique le `disable`
   (retirer les `.1`).
2. Redémarrer `opnsense01` (MASTER historique), attendre `carp: MASTER` sur les 10 vhid.
3. Redémarrer `opnsense02` (BACKUP), vérifier `carp: BACKUP` + `pfsync syncok: 1`.
4. Vérifier `pfctl -sr`, `pfctl -sn`, `dhcpd`, les 4 static maps, WireGuard, OpenVPN.
5. Laisser les VyOS éteints ; reprendre l'analyse de la cause racine.

> Le rollback est simple **parce que les OPNsense n'ont pas été détruits** et que les
> `.2`/`.3` redeviennent libres dès leur extinction. C'est la raison de la règle
> « maintenance + rollback » validée en phase 1.

---

## 4. Commandes de référence

```bash
# Préconfig (VRRP/services désactivés par défaut — groupes VRRP en `disable`)
ansible-playbook -i inventories/vyos/ playbooks/vyos/vyos.yaml

# Cutover — point d'entrée dédié (confirmation + vyos_ha retire le `disable`)
ansible-playbook -i inventories/vyos/ playbooks/vyos/vyos_cutover.yaml \
  -e vyos_cutover=true
# + -e vyos_firewall_skip_vpn_rules=true tant que 90_vpn n'a pas tourné

# Contrôles
ansible vyos -i inventories/vyos/ -m vyos.vyos.vyos_command \
  -a "commands=['show vrrp','show conntrack-sync status','show dhcp server leases']"
```

---

## 5. Ce qui reste à écrire avant exécution

- [x] Tâche « activation/désactivation VRRP » (garde-fou cutover) →
      `playbooks/vyos/vyos_cutover.yaml` + module `vyos_ha` qui retire le `disable` (§2, T0.4).
- [x] Sections firewall / NAT / port-forward → brouillons modules
      (`80_firewall.yaml`, `70_nat.yaml`) ; le reste en `vyos_config` :
      policy route ETS, NAT isakmp, conntrack-sync, DHCP Kea, VPN (`90_vpn.yaml`).
- [ ] Playbook de rollback (remise en route OPNsense + vérifications).
- [ ] Mise à jour DNS/monitoring : `vyos01/02.prod.etsmtl.club`, nouveaux ports/exporters,
      et retrait des cibles `opnsense01/02` dans Prometheus/Alloy (voir `playbooks/monitoring/`).

> L'ancien `playbooks/vyos/config.yaml` + `templates/config.j2` restent dans le repo
> **à titre de référence de parité** (état OPNsense) — ne plus les utiliser pour le
> déploiement.
