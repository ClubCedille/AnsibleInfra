# Migration OPNsense → VyOS — index du projet

| Phase | Document | Statut |
|---|---|---|
| 1 | [01-inventaire-etat-final.md](01-inventaire-etat-final.md) | ✅ Terminé — relevé live 2026-12-01, diff `.2`/`.3`, état final validé |
| 2 | [02-compatibilite-vyos.md](02-compatibilite-vyos.md) | ✅ Terminé — matrice de compatibilité, packages ISO, checklist lab |
| 3 | [03-iac-et-adressage.md](03-iac-et-adressage.md) | ✅ Terminé — données IaC + validation `.4`/`.5` (conflits résolus) |
| 4 | [04-runbook-migration.md](04-runbook-migration.md) | ⛔ Rédigé mais **non exécuté** — portes go/no-go techniques restantes (ISO, lab, clés) |
| 3bis | [05-modules-vyos-mapping.md](05-modules-vyos-mapping.md) | ✅ Brouillons `vyos.vyos` (mapping depuis l'ancien template monolithique) |

## Fichiers IaC associés

- `inventories/vyos/host_vars/vyos0{1,2}...yaml` — **source de vérité des interfaces/IP** (`vm_nets`)
- `inventories/vyos/group_vars/vyos.yaml` — paramètres de service partagés (HA, routes, DHCP, NAT, OSPF, VPN)
- `inventories/vyos/group_vars/vyos_firewall.yaml` — baseline firewall (règles OPNsense traduites)
- `scripts/validate_vyos_addressing.py` — validation croisée des IP transitoires (lit les host_vars)
- `playbooks/vyos/vyos.yaml` — préconfiguration (VRRP/DHCP/OSPF/NAT désactivés par défaut)
- `playbooks/vyos/vyos_cutover.yaml` — **point d'entrée dédié au cutover** (lève les garde-fous)
- `playbooks/vyos/config.yaml` + `templates/config.j2` — référence monolithique de parité (non utilisée pour le déploiement)
- `collections/requirements.yml` — ajout de `vyos.vyos >= 6.2.0`

## Pattern d'adressage

`vm_nets` dans les **host_vars** est l'unique source des interfaces (`pve_iname`), VLAN,
MAC, IP transitoires, VIP et VRID. Les group_vars ne contiennent aucune interface ni IP
d'interface : ils ne portent que des paramètres de service partagés (ex. passerelle
événement, serveurs DNS, pools DHCP). Les valeurs déjà présentes dans `vm_nets` (IP de sync,
VIP WAN, routeur DHCP, endpoints VPN) sont **dérivées** par `playbooks/vyos/includes/vyos_guards.yaml`.

**Alternative documentée, non appliquée** (idée de la PR kumulus #118) : centraliser les
`subnets` dans `group_vars/all` puis dériver les IP des hôtes avec
`ansible.utils.nthhost`. Voir `05-modules-vyos-mapping.md` §4.1.

## Périmètre (frontière avec la PR #129 / Ceph)

La PR #128 transfère l'appartenance des `.1` de tous les VLAN d'OPNsense vers VyOS.
Les VLAN 16 et 21 et l'infrastructure Ceph sont gérés dans [../ceph-vlan16-migration.md](../ceph-vlan16-migration.md)
(PR #129) : sur le VLAN 16 le cutover n'ajoute que les `.1`/`.4`/`.5`, le L2 plat et le MTU
jumbo existent déjà avant le big-bang, et le lien routé + MSS sont repoussés en fin de migration.

## Blocages d'adressage : tous résolus

- `10.5.9.4`/`.5` occupés → **repli `.8`/`.9` activé** dans `vm_nets` (host_vars), VMs conservées en place.
- VLAN 65 renuméroté en `/29` (avec nouveaux VLAN 63/64), Ceph VLAN 16 / `10.0.16.0/24`,
  WireGuard sans VLAN `10.251.0.0/24`, OpenVPN `10.251.1.0/24`, OSPF area 0 + MD5,
  DHCP HA `active-passive`.

Hors-spec (itération future) : migration du NAS `10.0.21.50` vers un nouveau sous-réseau et
patterns d'accès S3 — OSPF n'annonce pour l'instant que `10.0.21.50/32`.

Données live brutes (hors Git, contiennent des informations de production) :
`/tmp/opencode/inventory/`.
