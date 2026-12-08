#!/usr/bin/env python3
"""Match Omni machines to inventory nodes by hostname (preferred) or MAC.

Input: JSON list of nodes produced by templates/k8s-shared-nodes.json.j2
       [{"name": ..., "role": ..., "macs": [...]}, ...]
Output: JSON on stdout with uuid_by_name, unmatched, ambiguous, unassigned,
        unknown (machines in the cluster that are absent from the inventory).

Read-only: the only Omni call is `omnictl get machinestatuses -o yaml`.
"""

import argparse
import json
import re
import subprocess

import yaml

UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--nodes", required=True, help="JSON node list from the inventory")
    parser.add_argument("--cluster", default="k8s-shared")
    args = parser.parse_args()

    with open(args.nodes, encoding="utf-8") as handle:
        nodes = json.load(handle)

    raw = subprocess.run(
        ["omnictl", "get", "machinestatuses", "-o", "yaml"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout

    machines = []
    for chunk in raw.split("\n---\n"):
        if not chunk.strip():
            continue
        obj = yaml.safe_load(chunk)
        if not isinstance(obj, dict):
            continue
        meta = obj.get("metadata") or {}
        uuid = meta.get("id") or ""
        if not UUID_RE.match(uuid):
            continue
        spec = obj.get("spec") or {}
        net = spec.get("network") or {}
        links = net.get("networklinks") or []
        labels = meta.get("labels") or {}
        machines.append(
            {
                "uuid": uuid,
                "hostname": (net.get("hostname") or "").lower(),
                "domain": (net.get("domainname") or "").lower(),
                "macs": {
                    str(link.get("hardwareaddress") or "").lower()
                    for link in links
                    if link.get("hardwareaddress")
                },
                "cluster": labels.get("omni.sidero.dev/cluster") or "",
                "role": labels.get("role") or "",
            }
        )

    uuid_by_name = {}
    unmatched = []
    ambiguous = []
    unassigned = []
    used = {}

    for node in nodes:
        name = node["name"]
        macs = {str(mac).lower() for mac in node.get("macs", []) if mac}
        candidates = [
            machine
            for machine in machines
            if machine["hostname"] == name.lower()
            or (macs and machine["macs"] & macs)
        ]
        exact = [machine for machine in candidates if machine["hostname"] == name.lower()]
        if exact:
            candidates = exact

        if len(candidates) == 1:
            uuid = candidates[0]["uuid"]
            if uuid in used:
                ambiguous.append({"name": name, "uuids": [used[uuid], uuid]})
                continue
            uuid_by_name[name] = uuid
            used[uuid] = name
            if not candidates[0]["cluster"]:
                unassigned.append(
                    {"uuid": uuid, "name": name, "role": node.get("role", "worker")}
                )
        elif not candidates:
            unmatched.append(name)
        else:
            ambiguous.append({"name": name, "uuids": [m["uuid"] for m in candidates]})

    unknown = [
        {
            "uuid": machine["uuid"],
            "hostname": machine["hostname"],
            "cluster": machine["cluster"],
        }
        for machine in machines
        if machine["uuid"] not in used and machine["cluster"] == args.cluster
    ]

    print(
        json.dumps(
            {
                "uuid_by_name": uuid_by_name,
                "unmatched": unmatched,
                "ambiguous": ambiguous,
                "unassigned": unassigned,
                "unknown": unknown,
            }
        )
    )


if __name__ == "__main__":
    main()
