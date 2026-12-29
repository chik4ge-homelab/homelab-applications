#!/usr/bin/env python3
"""Read-only Phase 0 pre-cutover checks against the rollback snapshots."""
import json
import subprocess
import sys
from pathlib import Path

DOCS = Path(__file__).resolve().parents[1] / "docs"
TYPES = ("A", "AAAA", "CNAME", "SRV")


def command(*args):
    return subprocess.check_output(args, text=True, timeout=20)


def normalize(value):
    return " ".join(value.lower().rstrip(".").split())


def expected_records(entry):
    records = set()
    for record in entry["records"]:
        kind = record["type"]
        if kind == "SRV":
            data = record["data"]
            value = f'{data["priority"]} {data["weight"]} {data["port"]} {data["target"]}'
        elif kind in TYPES:
            value = record["content"]
        else:
            continue
        records.add((kind, normalize(value)))
    return records


def dns_records(entry):
    servers = command("dig", "+short", "NS", entry["zone"]).splitlines()
    if not servers:
        raise ValueError(f'No nameservers for {entry["zone"]}')
    server = "@" + servers[0].rstrip(".")
    records = set()
    for kind in TYPES:
        answer = command("dig", "+time=3", "+tries=1", server,
                         "+noall", "+comments", "+answer", entry["name"], kind)
        if not any(f"status: {status}," in answer for status in ("NOERROR", "NXDOMAIN")):
            raise ValueError(f'DNS query failed for {entry["name"]} {kind}')
        if " aa" not in answer:
            raise ValueError(f'Non-authoritative response for {entry["name"]} {kind}')
        for line in answer.splitlines():
            fields = line.split(None, 4)
            if (len(fields) == 5 and normalize(fields[0]) == normalize(entry["name"])
                    and fields[3] in TYPES):
                records.add((fields[3], normalize(fields[4])))
    return records


def main():
    failures = 0

    def check(label, result):
        nonlocal failures
        print(("OK   " if result else "FAIL ") + label)
        failures += not result

    def get(namespace, kind, name):
        return json.loads(command("kubectl", "get", "-n", namespace, kind, name, "-o", "json"))

    dns = json.loads((DOCS / "minecraft-phase0-dns-backup-2026-12-29.json").read_text())
    for entry in dns["names"]:
        check(entry["name"], dns_records(entry) == expected_records(entry))

    routing = json.loads((DOCS / "minecraft-phase0-routing-backup-2026-12-29.json").read_text())
    for kind in ("tcproute", "gateway", "clienttrafficpolicy"):
        entry = routing[kind]
        live = get(entry["namespace"], kind, entry["name"])
        check(kind + " matches rollback snapshot", live["spec"] == entry["spec"])
        if kind == "tcproute":
            parents = live["status"]["parents"]
            def healthy_parent(ref):
                for parent in parents:
                    actual = parent["parentRef"]
                    if not all(actual.get(k) == v for k, v in ref.items()):
                        continue
                    conditions = parent["conditions"]
                    if all(any(c["type"] == t and c["status"] == "True"
                               and c.get("observedGeneration") == live["metadata"]["generation"]
                               for c in conditions) for t in ("Accepted", "ResolvedRefs")):
                        return True
                return False
            check("TCPRoute accepted and references resolved",
                  all(healthy_parent(ref) for ref in live["spec"]["parentRefs"]))

    app = get("argocd", "application", "minecraft-shared")
    check("minecraft-shared Synced and Healthy",
          app["status"]["sync"]["status"] == "Synced"
          and app["status"]["health"]["status"] == "Healthy")
    deployment = get("minecraft-shared", "deployment", "minecraft-router")
    status = deployment["status"]
    replicas = deployment["spec"]["replicas"]
    check("router replicas available",
          replicas == 2 and status.get("availableReplicas", 0) == replicas
          and status.get("observedGeneration") == deployment["metadata"]["generation"])
    print("Client authentication, gameplay and source IP gates require separate verification.")
    return int(failures != 0)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        print(f"Preflight failed: {error}", file=sys.stderr)
        sys.exit(1)
