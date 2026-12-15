"""SIEM checks (S6c): Wazuh alerts of level 12 and up, agents that went quiet, machines with no
agent and log sources that stopped. Pure: no network, no database. Never shows `full_log` or the
alert's data fields: they can hold user names and secrets (the readers do not carry them)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta

from .base import Hit, hit, register

QUIET = timedelta(hours=24)  # disconnected, uncovered or silent for longer than this is a finding
FIRING = timedelta(days=7)  # an alert's finding is fixed when its rule was quiet this long
HIGH_LEVEL = 12

register(
    "any",
    [
        ("siem.alert", "high", "Wazuh raised a high-level alert"),
        ("siem.agent-disconnected", "medium", "A Wazuh agent has not been connected for a day"),
        ("siem.no-agent", "low", "A machine has no Wazuh agent"),
        ("siem.source-silent", "medium", "A log source has stopped reporting to Wazuh"),
    ],
    area="siem",
)


def level_name(level: int) -> str:
    """15 critical, 12 to 14 high, 7 to 11 medium, below 7 low."""
    return (
        "critical" if level >= 15 else "high" if level >= 12 else "medium" if level >= 7 else "low"
    )


def check_alerts(alerts: Sequence[dict]) -> list[Hit]:
    """One finding per agent and rule: the worst level seen, how often, and when last."""
    groups: dict[tuple[str, str], list[dict]] = {}
    for a in alerts:
        if int(a.get("level") or 0) >= HIGH_LEVEL:
            groups.setdefault((str(a["agent"]["id"]), str(a["rule_id"])), []).append(a)
    out = []
    for (agent, rule), rows in sorted(groups.items()):
        top = max(int(r["level"]) for r in rows)
        last = max(rows, key=lambda r: r["timestamp"])
        base = hit("siem.alert", f"{agent}:{rule}", None,
                   "Wazuh rates this event level 12 or higher: a likely attack or a serious "
                   "fault on this machine.",
                   f"Rule {rule} (level {top}) fired {len(rows)} time(s); last {last['timestamp']}",
                   steps="Open the alert in Wazuh, check what the machine did at that time and "
                         "whether it is expected. Fix the cause, or accept the finding with a reason.",
                   place=f"{last['agent'].get('name') or agent}: {last['description']}"[:200])  # fmt: skip
        out.append(Hit(**{**base.__dict__, "severity": level_name(top)}))
    return out


def check_agents(agents: Sequence[dict], now: datetime, parse) -> list[Hit]:
    out = []
    for a in agents:
        seen = parse(a.get("last_keep_alive"))
        if a.get("status") == "disconnected" and seen and now - seen > QUIET:
            days = (now - seen).total_seconds() / 3600
            out.append(hit("siem.agent-disconnected", str(a["id"]), None,
                           "A machine whose agent is silent sends Wazuh nothing, so attacks on it "
                           "go unseen.",
                           f"Agent {a.get('name')} last seen {seen.isoformat()} ({days:.0f} hours)",
                           steps="Check the machine is on and the Wazuh agent service runs; "
                                 "reinstall the agent from the SIEM page if it does not.",
                           place=str(a.get("name") or a["id"])))  # fmt: skip
    return out


def check_uncovered(
    rows: Sequence[dict], seen_first: dict[str, datetime], now: datetime
) -> list[Hit]:
    """`rows`: VMs and nodes with no agent; `seen_first` says since when OmniKrux saw each so."""
    out = []
    for r in rows:
        since = seen_first.get(r["key"])
        if since and now - since > QUIET:
            out.append(hit("siem.no-agent", r["key"], None,
                           "A machine with no agent is invisible to Wazuh: nothing on it is "
                           "watched or logged.",
                           f"{r['name']} ({r['provider']}) has had no agent since "
                           f"{since.date().isoformat()}",
                           steps="Install the Wazuh agent from the SIEM page (Install agent), or "
                                 "copy the install command shown there.",
                           place=r["name"]))  # fmt: skip
    return out


def check_sources(rows: Sequence[dict]) -> list[Hit]:
    return [
        hit(
            "siem.source-silent",
            r["id"],
            None,
            "A log source that stops reporting means attacks in that part of the cloud go "
            "unseen, with no error shown.",
            f"{r['name']}: last event {r['last_event']}",
            steps="Check the source still writes logs and the login Wazuh uses still works.",
            place=f"{r['name']} ({r['place']})",
        )
        for r in rows
        if r["state"] == "silent"
    ]
