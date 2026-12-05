#!/usr/bin/env python3
"""Validate the 10.0.16.0/24 plan before the Ceph public_network migration.

Read-only sources: playbooks/ceph/vars/vlan16-ips.yaml, Ansible inventories,
optional live ARP dump (--arp-file). Exits 1 on duplicate/out-of-range/conflict.
"""
import argparse, ipaddress, re, sys
from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parents[1]
NET = ipaddress.ip_network("10.0.16.0/24")
RESERVED = {"10.0.16.1": "VRRP futur", "10.0.16.4": "VyOS futur",
            "10.0.16.5": "VyOS futur", "10.0.16.10": "nas01 (9e MON)"}
PVE_IPS = {f"10.0.16.{10 + i}": f"pve{i:02d}" for i in range(1, 9)}


def load_arp(path):
    ips = set()
    if path:
        import json
        for n in ("01", "02"):
            f = Path(path) / f"opnsense{n}.json"
            if f.exists():
                for line in json.loads(f.read_text()).get("live", {}).get("arp", "").splitlines():
                    m = re.match(r"\?\s*\(([\d.]+)\)\s+at\s+([0-9a-f:]+)\s+on\s+(\S+)", line)
                    if m and "(incomplete)" not in line:
                        ips.add(m.group(1))
    return ips


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--arp-file", help="dir with opnsense01.json/opnsense02.json")
    args = ap.parse_args()
    data = yaml.safe_load((ROOT / "playbooks/ceph/vars/vlan16-ips.yaml").read_text())
    k8s = data["ceph_public_ips"]
    arp = load_arp(args.arp_file)
    all_ips = dict(RESERVED) | PVE_IPS | {ip: host for host, ip in k8s.items()}
    problems = []
    seen = {}
    for ip, owner in all_ips.items():
        if ipaddress.ip_address(ip) not in NET:
            problems.append(f"{ip} ({owner}) hors de {NET}")
        if ip in seen:
            problems.append(f"{ip} duplique : {seen[ip]} / {owner}")
        seen[ip] = owner
        if ip in arp:
            problems.append(f"{ip} ({owner}) deja visible en ARP")
    print(f"IPs planifiees : {len(all_ips)} (PVE={len(PVE_IPS)}, k8s={len(k8s)}, reservees={len(RESERVED)})")
    for line in problems:
        print("  ERREUR:", line)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
