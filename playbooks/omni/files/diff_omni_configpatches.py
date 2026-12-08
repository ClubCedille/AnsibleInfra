#!/usr/bin/env python3
"""Read-only diff between rendered ConfigPatches and the live Omni state.

Only the rendered file is local; live state is fetched with
`omnictl get configpatches -o yaml`. Nothing is applied.
"""

import argparse
import difflib
import subprocess

import yaml


def load_docs(text):
    docs = {}
    for chunk in text.split("\n---\n"):
        if not chunk.strip():
            continue
        obj = yaml.safe_load(chunk)
        if not isinstance(obj, dict):
            continue
        ident = (obj.get("metadata") or {}).get("id")
        if not ident:
            continue
        docs[ident] = (obj.get("spec") or {}).get("data") or ""
    return docs


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rendered", required=True)
    args = parser.parse_args()

    with open(args.rendered, encoding="utf-8") as handle:
        rendered = load_docs(handle.read())

    live_raw = subprocess.run(
        ["omnictl", "get", "configpatches", "-o", "yaml"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    live = load_docs(live_raw)

    same = changed = new = 0
    for ident, data in rendered.items():
        if ident not in live:
            print(f"NEW      {ident}")
            new += 1
            continue
        if live[ident] == data:
            same += 1
            continue
        changed += 1
        print(f"CHANGED  {ident}")
        print(
            "\n".join(
                difflib.unified_diff(
                    live[ident].splitlines(),
                    data.splitlines(),
                    fromfile="live",
                    tofile="rendered",
                    lineterm="",
                )
            )
        )

    print(
        f"\nConfigPatches: {len(rendered)} rendered | {same} identical | "
        f"{changed} changed | {new} new | {len(live)} live total"
    )


if __name__ == "__main__":
    main()
