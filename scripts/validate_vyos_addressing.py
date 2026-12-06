#!/usr/bin/env python3
"""Validate the transitory router IPs of every VyOS network before cutover.

Sources cross-checked (all read-only):
  * inventories/vyos/host_vars/vyos0{1,2}...yaml  (vm_nets = single source of truth)
  * inventories/*/hosts.ini                (static inventory, vyos excluded)
  * optional ARP dump JSON from a live router (--arp-file)
  * optional NetBox API (--netbox with --vault-password-file)

Exit code 1 if an unresolved conflict is found (use --allow-conflicts to only report).
"""
import argparse
import ipaddress
import json
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOST_VARS = ROOT / "inventories/vyos/host_vars"
HOST_FILES = ("vyos01.prod.etsmtl.club.yaml", "vyos02.prod.etsmtl.club.yaml")


def load_yaml(path):
    try:
        import yaml
    except ImportError:
        sys.exit("PyYAML is required (pip install pyyaml)")
    return yaml.safe_load(path.read_text())


def load_vm_nets():
    """vm_nets of both nodes, keyed by network name (single source of truth)."""
    per_host = {}
    for filename in HOST_FILES:
        path = HOST_VARS / filename
        if not path.exists():
            sys.exit(f"Missing host_vars file: {path}")
        data = load_yaml(path)
        per_host[filename[:6]] = {net["name"]: net for net in data.get("vm_nets", [])}
    node1, node2 = per_host["vyos01"], per_host["vyos02"]
    if set(node1) != set(node2):
        sys.exit(
            "vm_nets diverge between vyos01 and vyos02: "
            f"{sorted(set(node1) ^ set(node2))}"
        )
    return node1, node2


def network_of(net):
    return str(ipaddress.ip_network(f"{net['ip']}/{net['netmask']}", strict=False))


def load_inventory_ips():
    ips = set()
    for f in (ROOT / "inventories").glob("*/hosts.ini"):
        if f.parent.name == "vyos":
            # Notre propre inventaire cible : ce n'est PAS une preuve d'occupation.
            continue
        for m in re.finditer(r"ansible_host=([\d.]+)", f.read_text()):
            ips.add(m.group(1))
    return ips


def load_arp(path):
    arp = set()
    if path:
        for n in ("01", "02"):
            f = Path(path) / f"opnsense{n}.json"
            if not f.exists():
                continue
            for line in json.loads(f.read_text()).get("live", {}).get("arp", "").splitlines():
                m = re.match(r"\?\s*\(([\d.]+)\)\s+at\s+([0-9a-f:]+)\s+on\s+(\S+)", line)
                if m and "(incomplete)" not in line:
                    arp.add(m.group(1))
    return arp


def netbox_lookup(token, url, addr):
    req = urllib.request.Request(
        f"{url}/api/ipam/ip-addresses/?address={addr}",
        headers={"Authorization": f"Token {token}", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read()).get("count", 0)


def netbox_token(vault_file):
    raw = subprocess.run(
        ["ansible-vault", "view", str(ROOT / "inventories/infra/group_vars/all.yaml"),
         "--vault-password-file", str(vault_file)],
        cwd=ROOT, capture_output=True, text=True)
    if raw.returncode:
        return None, None
    url = token = None
    for line in raw.stdout.splitlines():
        if line.strip().startswith("netbox_api_url:"):
            url = line.split(":", 1)[1].strip().strip('"\'')
        if line.strip().startswith("netbox_api_token:"):
            token = line.split(":", 1)[1].strip()
    return url, token


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--arp-file", help="directory containing opnsense01.json/opnsense02.json")
    ap.add_argument("--netbox", action="store_true", help="also query NetBox")
    ap.add_argument("--vault-password-file", default="/home/louis/CEDILLE/.vault")
    ap.add_argument("--allow-conflicts", action="store_true",
                    help="report only, always exit 0")
    args = ap.parse_args()

    node1, node2 = load_vm_nets()
    inv_ips = load_inventory_ips()
    arp_ips = load_arp(args.arp_file)
    nb = None
    if args.netbox:
        url, token = netbox_token(args.vault_password_file)
        if not url or not token:
            print("NetBox: skipped (vault password file unavailable)")
        else:
            nb = (url, token)

    print(f"{'NETWORK':<13} {'NODE':<8} {'CANDIDATE':<18} {'IN INVENTORY':<13} "
          f"{'IN ARP':<8} {'NETBOX':<8} STATUS")
    print("-" * 90)
    conflicts = []
    seen_vrids = {}
    for name, n1 in node1.items():
        n2 = node2[name]
        # Incohérences entre les deux host_vars = blocage.
        for key in ("netmask", "vlan", "vip", "vrid"):
            if n1.get(key) != n2.get(key):
                print(f"{name:<13} {'--':<8} {key + ' diverges':<18} {'-':<13} "
                      f"{'-':<8} {'-':<8} CONFLICT")
                conflicts.append((name, key, "host_vars diverge"))
        vrid = n1.get("vrid")
        if vrid is not None:
            if vrid in seen_vrids:
                print(f"{name:<13} {'--':<8} {'VRID ' + str(vrid):<18} {'-':<13} "
                      f"{'-':<8} {'-':<8} CONFLICT")
                conflicts.append((name, vrid, "duplicate VRID"))
            seen_vrids[vrid] = name
        for node_label, net in (("vyos01", n1), ("vyos02", n2)):
            ip = net["ip"]
            in_inv = ip in inv_ips
            in_arp = ip in arp_ips
            in_nb = "-"
            if nb:
                try:
                    in_nb = netbox_lookup(nb[1], nb[0], f"{ip}/32")
                except Exception as e:
                    in_nb = f"err:{type(e).__name__}"
            bad = in_inv or in_arp or (isinstance(in_nb, int) and in_nb > 0)
            status = "CONFLICT" if bad else "FREE"
            if bad:
                conflicts.append((name, ip, status))
            print(f"{name:<13} {node_label:<8} {ip:<18} {str(in_inv):<13} "
                  f"{str(in_arp):<8} {str(in_nb):<8} {status}")
        print(f"{'(subnet)':<13} {'--':<8} {network_of(n1):<18} {'-':<13} "
              f"{'-':<8} {'-':<8} {'/'.join(str(n1.get(k)) for k in ('vlan', 'netmask'))}")

    print(f"\nTotal conflits : {len(conflicts)}")
    return 0 if (args.allow_conflicts or not conflicts) else 1


if __name__ == "__main__":
    sys.exit(main())
