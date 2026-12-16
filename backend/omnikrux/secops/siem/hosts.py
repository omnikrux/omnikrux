"""Hosts (S6c): the VMs Cloud knows, the nodes of the clusters and the Wazuh agents, matched.

A VM matches an agent by IP (private or public), then by name (case-insensitive, short host
name). A cluster node matches by node name, then by IP. An agent that matches nothing is listed
as "Other agent". Coverage: covered (agent active), disconnected (agent in any other state) or
no_agent."""

from __future__ import annotations

from collections import Counter

from omnikrux.secops.rules.siem import level_name

NO_IP = {"", "any", "0.0.0.0", "127.0.0.1", "::1"}  # an agent that reports these says nothing


def short(name: str) -> str:
    return name.strip().casefold().split(".")[0]


def match(machines: list[dict], agents: list[dict]) -> list[tuple[dict, dict | None]]:
    """(machine, its agent or None); an agent belongs to one machine."""
    by_ip: dict[str, dict] = {}
    by_name: dict[str, dict] = {}
    for a in agents:
        if a.get("ip") not in NO_IP:
            by_ip.setdefault(str(a["ip"]), a)
        by_name.setdefault(short(a["name"]), a)
    taken: set[str] = set()
    out = []
    for m in machines:
        found = next(
            (by_ip[i] for i in m["ips"] if i in by_ip and by_ip[i]["id"] not in taken), None
        )
        if found is None:
            c = by_name.get(short(m["name"]))
            found = c if c and c["id"] not in taken else None
        if found:
            taken.add(found["id"])
        out.append((m, found))
    return out


def alerts_by_agent(alerts: list[dict]) -> dict[str, dict[str, int]]:
    per: dict[str, Counter] = {}
    for a in alerts:
        per.setdefault(str(a["agent"]["id"]), Counter())[level_name(int(a["level"]))] += 1
    return {
        k: {lv: c.get(lv, 0) for lv in ("critical", "high", "medium", "low")}
        for k, c in per.items()
    }


def build(vms: list[dict], nodes: list[dict], agents: list[dict], alerts: list[dict],
          findings: Counter) -> list[dict]:  # fmt: skip
    """`vms`: Cloud machines; `nodes`: {cluster_id, cluster, name, ips}. `findings`: open SIEM
    findings per host key."""
    machines = [{"key": f"vm:{v['account_id']}:{v['id']}", "kind": "vm", "name": v["name"],
                 "provider": v["provider"], "place": v["account_name"], "cluster_id": None,
                 "ips": [*(v.get("private_ips") or []), *(v.get("public_ips") or [])],
                 "os": v.get("os"), "one_click": v.get("one_click"), "why_not": v.get("why_not")}
                for v in vms if v.get("state") != "terminated"]  # fmt: skip
    machines += [{"key": f"node:{n['cluster_id']}:{n['name']}", "kind": "node", "name": n["name"],
                  "provider": "kubernetes", "place": n["cluster"], "cluster_id": n["cluster_id"],
                  "ips": n.get("ips") or [], "os": "linux", "one_click": None,
                  "why_not": "Cluster nodes get the agent with Add agent to every node."}
                 for n in nodes]  # fmt: skip
    counts = alerts_by_agent(alerts)
    zero = {"critical": 0, "high": 0, "medium": 0, "low": 0}
    rows, used = [], set()

    def agent_out(a):
        return {"id": a["id"], "status": a["status"], "version": a.get("version"),
                "last_seen": a.get("last_keep_alive")}  # fmt: skip

    for m, a in match(machines, agents):
        used.add(a["id"] if a else None)
        cov = "no_agent" if a is None else "covered" if a["status"] == "active" else "disconnected"
        rows.append({**m, "agent": agent_out(a) if a else None, "coverage": cov,
                     "alerts_24h": counts.get(a["id"], zero) if a else zero,
                     "findings": findings.get(m["key"], 0) + (findings.get(f"agent:{a['id']}", 0) if a else 0)})  # fmt: skip
    for a in agents:
        if a["id"] not in used:
            rows.append({"key": f"agent:{a['id']}", "kind": "agent", "name": a["name"],
                         "provider": "other", "place": "Not matched to a machine", "cluster_id": None,
                         "ips": [a["ip"]] if a.get("ip") not in NO_IP else [], "os": a.get("os"),
                         "agent": agent_out(a), "one_click": None, "why_not": None,
                         "coverage": "covered" if a["status"] == "active" else "disconnected",
                         "alerts_24h": counts.get(a["id"], zero),
                         "findings": findings.get(f"agent:{a['id']}", 0)})  # fmt: skip
    return rows


def coverage(rows: list[dict]) -> dict:
    mine = [r for r in rows if r["kind"] != "agent"]
    return {"machines": len(mine), "covered": sum(r["coverage"] == "covered" for r in mine),
            "no_agent": sum(r["coverage"] == "no_agent" for r in mine),
            "disconnected": sum(r["coverage"] == "disconnected" for r in mine),
            "unmatched": len(rows) - len(mine)}  # fmt: skip
