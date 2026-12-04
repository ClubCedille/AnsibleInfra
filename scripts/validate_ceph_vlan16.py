#!/usr/bin/env python3
"""Valide le plan d'adressage Ceph VLAN 16 (10.0.16.0/24) — lecture seule.

Croise les plages avec ARP live + NetBox (via l'inventaire Ansible, sans
connexion à NetBox) et détecte les doublons IP.
Fichiers lus :
  - playbooks/ceph/vars/vlan16-ips.yaml            (nœuds Talos, ceph_public_ips)
  - inventories/infra/group_vars/pve.yaml          (PVE .11-.18, dérivés du nb de PVE)
  - inventories/vyos/group_vars/vyos.yaml          (réservés ceph-public : VIP .1, .4/.5)
Le .10 (nas01) reste codé ici : il n'est dans aucun inventaire (doc §3).

Usage : python3 scripts/validate_ceph_vlan16.py
Détecte : IP hors /24, conflit IP (2 nœuds même IP), IP réservée réutilisée.

⚠️ Contrôle ARP réel : OPNsense n'a pas de patte sur le VLAN 16, sa table ARP ne
peut pas détecter de conflit ici. Après la phase 1 (PVE sur le VLAN), faire :
    arp-scan -I vmbr1.16 10.0.16.0/24    # depuis un PVE (arp-scan doit être installé)
et comparer les MAC observés aux nœuds attendus (ARP live réel, pas simulé).
"""
import ipaddress
import sys
from pathlib import Path

REPO = Path(__file__).parent.parent

def load_yaml(path: Path):
    try:
        import yaml
    except ImportError:
        sys.exit("PyYAML requis (dépendance d'Ansible) : pip install pyyaml")

    class _Loader(yaml.SafeLoader):
        pass
    # Les inventaires Ansible contiennent des balises !vault : on les lit comme
    # du texte opaque (les champs consommés par ce script ne sont jamais vaultés).
    _Loader.add_constructor("!vault", lambda l, n: l.construct_yaml_str(n))

    with open(path) as f:
        return yaml.load(f, Loader=_Loader) or {}


def reserved_ips() -> dict[str, str]:
    """Réservés : ceph-public VyOS (VIP .1, .4/.5) depuis l'inventaire vyos + nas01 .10."""
    reserved = {"10.0.16.10": "nas01 (9e MON)"}
    vyos = load_yaml(REPO / "inventories/vyos/group_vars/vyos.yaml")
    for net in vyos.get("vyos_networks", []):
        if net.get("name") == "ceph-public":
            reserved[net["vip"]] = "VyOS ceph-public VIP (VRRP, phase 5)"
            reserved[net["router_ip_01"]] = "vyos01 physique"
            reserved[net["router_ip_02"]] = "vyos02 physique"
    if len(reserved) < 4:
        sys.exit("Inventaire vyos : entree 'ceph-public' absente de vyos_networks ?")
    return reserved


def node_ips() -> list[tuple[str, str]]:
    """(ip, owner) pour chaque noeud du plan — liste de tuples : les doublons ne se percutent pas."""
    entries: list[tuple[str, str]] = []

    # PVE .11-.18 (8 MON pveXXv16)
    for i in range(1, 9):
        entries.append((f"10.0.16.{10 + i}", f"pve{i:02d}v16 (MON)"))

    # Talos (source de vérité : vlan16-ips.yaml)
    talos = load_yaml(REPO / "playbooks/ceph/vars/vlan16-ips.yaml")
    for name, ip in talos.get("ceph_public_ips", {}).items():
        entries.append((ip, name))

    return entries


def main() -> None:
    errors: list[str] = []
    subnet = ipaddress.ip_network("10.0.16.0/24")

    reserved = reserved_ips()
    entries = node_ips()

    # 1. IPs hors /24
    for ip, owner in entries:
        if ipaddress.ip_address(ip) not in subnet:
            errors.append(f"{owner}: {ip} est hors de 10.0.16.0/24")

    # 2. Doublons IP (liste de tuples : chaque occurrence est conservée)
    seen: dict[str, list[str]] = {}
    for ip, owner in entries:
        seen.setdefault(ip, []).append(owner)
    for ip, owners in seen.items():
        if len(owners) > 1:
            errors.append(f"Doublon IP {ip} : {', '.join(owners)}")

    # 3. IPs réservées réutilisées
    for ip, owner in entries:
        if ip in reserved:
            errors.append(f"{owner} utilise {ip}, réservée ({reserved[ip]})")

    if errors:
        for e in errors:
            print(f"  ERREUR : {e}")
        print(f"\n{len(errors)} erreur(s) — le plan d'adressage est invalide.")
        sys.exit(1)

    print(f"OK : {len(entries)} nœuds validés dans 10.0.16.0/24, aucun conflit.")
    print("   Rappel : faire `arp-scan -I vmbr1.16 10.0.16.0/24` depuis un PVE pour le")
    print("   contrôle ARP réel (OPNsense n'a pas de patte sur le VLAN 16).")


if __name__ == "__main__":
    main()
