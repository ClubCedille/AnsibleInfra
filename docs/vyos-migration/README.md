# Migration OPNsense → VyOS — index du projet

| Phase | Document | Statut |
|---|---|---|
| 1 | [01-inventaire-etat-final.md](01-inventaire-etat-final.md) | ✅ Terminé — relevé live 2026-12-01, diff `.2`/`.3`, état final validé |
| 2 | [02-compatibilite-vyos.md](02-compatibilite-vyos.md) | ✅ Terminé — matrice de compatibilité, packages ISO, checklist lab |
| 3 | [03-iac-et-adressage.md](03-iac-et-adressage.md) | ✅ Terminé — données IaC + validation `.4`/`.5` (conflits identifiés) |
| 4 | [04-runbook-migration.md](04-runbook-migration.md) | ⛔ Rédigé mais **non exécuté** — portes go/no-go techniques restantes (ISO, lab, clés) |

## Fichiers IaC associés

- `inventories/vyos/` — inventaire, host_vars, source de vérité `group_vars/vyos.yaml`
- `scripts/validate_vyos_addressing.py` — validation croisée des IP transitoires
- `playbooks/vyos/config.yaml` + `templates/config.j2` — préconfiguration (sans VRRP actif)
- `collections/requirements.yml` — ajout de `vyos.vyos >= 6.2.0`

## Blocages d'adressage : tous résolus

- `10.5.9.4`/`.5` occupés → **repli `.8`/`.9` activé** dans `vyos.yaml` (VMs conservées en place).
- VLAN 65 renuméroté en `/29` (avec nouveaux VLAN 63/64), Ceph VLAN 16 / `10.0.16.0/24`,
WireGuard sans VLAN `10.251.0.0/24`, OpenVPN `10.251.1.0/24`, OSPF area 0 + MD5,
DHCP HA `active-passive`.

Hors-spec (itération future) : migration du NAS `10.0.21.50` vers un nouveau sous-réseau et
patterns d'accès S3 — OSPF n'annonce pour l'instant que `10.0.21.50/32`.

Données live brutes (hors Git, contiennent des informations de production) :
`/tmp/opencode/inventory/`.
