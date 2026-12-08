#!/usr/bin/env python3
"""Idempotently add role/cluster-candidate labels to an Omni MachineLabel.

Keeps the rest of the document intact (omnictl apply replaces the whole
resource). Used by k8s-shared-cluster.yaml once a machine is matched by
hostname/MAC and has no cluster assignment yet.
"""

import argparse
import re
import subprocess


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--uuid", required=True)
    parser.add_argument("--role", required=True, choices=["controlplane", "worker"])
    parser.add_argument("--cluster", required=True)
    parser.add_argument("--dest", required=True)
    args = parser.parse_args()

    current = subprocess.run(
        ["omnictl", "get", "machinelabel", args.uuid, "-o", "yaml"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout

    has_role = re.search(r"^\s+role:\s*" + re.escape(args.role) + r"\s*$", current, re.M)
    has_cluster = re.search(
        r"^\s+cluster-candidate:\s*" + re.escape(args.cluster) + r"\s*$", current, re.M
    )
    if has_role and has_cluster:
        print(f"{args.uuid}: already labeled, skipping")
        return

    added = (
        f"        role: {args.role}\n"
        f"        cluster-candidate: {args.cluster}\n"
    )
    if re.search(r"^    labels:\s*$", current, re.M):
        patched = re.sub(r"(    labels:\n)", r"\1" + added, current, count=1)
    else:
        patched = current.replace("spec: {}", "    labels:\n" + added + "spec: {}")

    with open(args.dest, "w", encoding="utf-8") as handle:
        handle.write(patched)
    subprocess.run(["omnictl", "apply", "-f", args.dest], check=True)
    print(f"{args.uuid}: labeled role={args.role} cluster-candidate={args.cluster}")


if __name__ == "__main__":
    main()
