# Migration OPNsense → VyOS — Phase 4 : runbook de cutover

> ⛔ **CE RUNBOOK N'A PAS ÉTÉ EXÉCUTÉ.** La migration est **bloquée** par les prérequis
> ci-dessous. Ce document décrit la procédure à suivre une fois les portes go/no-go levées.
>
> Stratégie retenue : **big-bang**, OPNsense éteints, VRRP actif sur les mêmes vhid,
> fenêtre de maintenance avec rollback. Aucune modification n'a été faite sur les routeurs
> en production pendant la préparation.

---

## 1. Portes go/no-go (toutes obligatoires)

| # | Prérequis | État |
|---|---|---|
| 1 | ISO/qcow2 VyOS custom buildée et épinglée (cloud-init, qemu-guest-agent, node_exporter, openvpn/easy-rsa, syslog, fastfetch) | ⬜ à faire |
| 2 | VMs VyOS créées sur Proxmox, branchées sur le même trunk que les OPNsense (vtnet0 équivalent) | ⬜ à faire |
| 3 | Firewall 43 règles + anti-lockout explicite validé en lab | ⬜ à faire |
| 4 | `policy route` ETS (reply-to) validé en lab | ⬜ à faire |
| 5 | DHCP Kea HA `active-passive` + 4 static mappings etcd validés | ⬜ à faire |
| 6 | Conflits `10.5.9.4/.5` → **repli `.8`/`.9` activé** dans `vyos.yaml`, VMs conservées en place | ✅ résolu |
| 7 | ~~VLAN 65 /30~~ → renuméroté `10.255.255.232/29` ; VLAN 63 `.248/29`, VLAN 64 `.240/29` | ✅ décidé, ⬜ à configurer |
| 8 | Ceph : VLAN 16 / `10.0.16.0/24` **déjà L2 plat avant cutover** ; le cutover ajoute seulement `.1`/`.4`/`.5`. Contrôle : `ceph -s` + ping jumbo entre PVE (pas de test via VyOS) | ✅ décidé, ⬜ à valider en lab |
| 9 | WireGuard sans VLAN (`10.251.0.0/24`, 7 peers) + OpenVPN (`10.251.1.0/24`, nouvelle CA) | ✅ décidé, ⬜ clés à générer |
| 10 | OSPF area 0 + MD5 sur `eth0.63/64/65`, clé **vaultée**, export limité à `10.0.21.50/32` | ✅ décidé, ⬜ à valider en lab |
| 11 | Stratégie d'activation VRRP au cutover validée en lab (recommandation : groupes `disable` avant T0) | ⬜ à faire |
| 12 | Backup complet des `config.xml` OPNsense + `config.boot` VyOS archivés hors repo | ⬜ à faire |
| 13 | NetBox croisé (nécessite le mot de passe Vault) | ⬜ à faire |
| 14 | Fenêtre de maintenance annoncée + contact ETS pour le lien 2206 | ⬜ à faire |
| 15 | VLAN 16 et VLAN 254 créés/autorisés sur NX-OS et tous les trunks (PVE, k8s, VyOS) | ⬜ à faire |
| 16 | Disques des VM VyOS : **sur Ceph accepté** (les nœuds PVE ont un accès direct, pas de routage nécessaire) | ✅ décidé |

**Règle : si une ligne est ❌ ou ⬜, on ne coupe pas.**

---

## 2. Séquence

### T-7 jours
- Build ISO, tester en QEMU (cloud-init → SSH → `vyos_config`).
- Résoudre les conflits IP (porte 6). Mettre à jour `vyos.yaml`.
- Générer/vaultier la clé OSPF MD5 (porte 10) et les clés WG / CA OpenVPN (porte 9).
- Compléter `config.j2` : firewall, policy route ETS, port-forward, WG, OpenVPN.
- Lab : rejouer les 43 règles, le NAT, le DHCP, VRRP + conntrack-sync.

### T-1 jour
- `ansible-playbook -i inventories/vyos/hosts.ini playbooks/vyos/config.yaml --check` → `changed=0` attendu au second passage.
- Backup des configs OPNsense (lecture seule) + des `config.boot` VyOS.
- Vérifier les métriques syslog/Grafana de référence (avant bascule) pour comparer après.
- Confirmation de la fenêtre et du numéro de contact.

### T0 — bascule (durée cible : 5–10 min)

1. **Geler les changements** : plus de modif OPNsense, plus de déploiement k8s.
2. **Préconfig final** : pousser la config VyOS **sans activer VRRP** (groupes `disable`).
   Vérifier `show interfaces`, `show dhcp server statistics`, `show conntrack-sync status`.
3. **Arrêt des OPNsense** (dans cet ordre) :
   - `opnsense02` (BACKUP) d'abord, puis `opnsense01` (MASTER).
   - Alternatively : désactiver CARP sur les deux (`ifconfig <if> vhid ...` / passage en demotion),
     puis éteindre. **Recommandé : arrêt complet des deux VM** pour éviter tout conflit ARP.
4. **Activation VRRP** : lever le `disable` des groupes (tâche Ansible dédiée) sur `vyos01`
   puis `vyos02`. Vérifier `show vrrp` → MASTER sur `vyos01` pour les **11 groupes**
   (7 hérités + Ceph + 3 peering ; 1003/1010/500 décommissionnés). Pas de `rfc3768` :
   on prend la MAC donnée par keepalived,
   les GARP sont à valider en lab.
5. **Contrôles immédiats** (≤ 2 min) :
   - `ping 10.0.21.1`, `ping 142.137.247.1` depuis un hôte du LAN.
   - `show conntrack-sync status` sur les deux nœuds.
   - `show dhcp server statistics` : baux actifs, static maps présentes.
   - `show ip ospf neighbor` : adjacences FULL sur `eth0.63/64/65`.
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

1. **Désactiver** les groupes VRRP sur les VyOS (`set ... disable` — retirer `.1`).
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
# Préconfig (sans VRRP activé)
ansible-playbook -i inventories/vyos/hosts.ini playbooks/vyos/config.yaml

# Activation VRRP (à créer comme tâche dédiée au cutover)
ansible vyos -i inventories/vyos/hosts.ini -m vyos.vyos.vyos_config \
  -a "lines=['delete high-availability vrrp group lan disable', ...]"

# Contrôles
ansible vyos -i inventories/vyos/hosts.ini -m vyos.vyos.vyos_command \
  -a "commands=['show vrrp','show conntrack-sync status','show dhcp server leases']"
```

---

## 5. Ce qui reste à écrire avant exécution

- [ ] Tâche Ansible « activation/désactivation VRRP » (garde-fou cutover).
- [ ] Sections firewall / policy route / NAT isakmp / port-forward dans `config.j2`.
- [ ] Sections WireGuard, OpenVPN, Ceph dans `config.j2`.
- [ ] Playbook de rollback (remise en route OPNsense + vérifications).
- [ ] Mise à jour DNS/monitoring : `vyos01/02.prod.etsmtl.club`, nouveaux ports/exporters,
      et retrait des cibles `opnsense01/02` dans Prometheus/Alloy (voir `playbooks/monitoring/`).
