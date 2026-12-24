"""The SIEM read (S6c), part of the images scan so the daily scan and Scan now reach it, and run
by "Read now" (which refreshes the snapshot only: findings change on a scan, shortcut: no scan record is made for a button press). It stores a snapshot the screens read, and the SIEM findings.

A read that fails keeps the last good snapshot and says so (`wazuh.status` error, `last_read`):
numbers from before are never shown as current, and no finding closes on a read that did not
happen."""

from __future__ import annotations

import logging
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import select

from omnikrux.appkit import HubAnswered, HubUnreachable
from omnikrux.secops import rules
from omnikrux.secops.models import Connection, Finding, SiemLink, SiemState
from omnikrux.secops.rules import siem as checks
from omnikrux.secops.siem import hosts, sources
from omnikrux.secops.siem.wazuh import DirectReader, RelayReader, SiemError, link_dict, reader_for

log = logging.getLogger(__name__)
PLACE = "siem"  # the place (repo id) of every SIEM finding
LIVE = ("open", "accepted")
IDLE = {"version": None, "place": None, "status": "ok", "error": None, "last_read": None}


def parse(text: str | None) -> datetime | None:
    try:
        d = datetime.fromisoformat(str(text))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=UTC)


async def get_state(session, key: str) -> dict:
    row = await session.get(SiemState, key)
    return dict(row.data) if row else {}


async def put_state(session, key: str, data: dict, now: datetime) -> None:
    row = await session.get(SiemState, key) or SiemState(key=key)
    row.data, row.updated_at = data, now
    session.add(row)


async def _hub(state: Any, method: str, path: str, body=None):
    """(answer, problem): problem is None, "not_installed" or a plain sentence."""
    try:
        return await state.hub.call(method, path, body), None
    except HubAnswered as exc:
        if isinstance(exc.detail, dict) and exc.detail.get("code") == "app_not_installed":
            return None, "not_installed"
        return None, "The app refused the read."
    except HubUnreachable:
        return None, "The app could not be reached."


async def read_inventory(state: Any, link_mode: str) -> dict:
    """VMs from Cloud, nodes and cloud accounts: what Wazuh should be watching. Each part that
    could not be read is a line in `not_checked`, never a quiet zero."""
    out = {"vms": [], "nodes": [], "accounts": [], "not_checked": [], "machines_read": True, "accounts_read": False,
           "configured": set(), "agent_address": None}  # fmt: skip
    got, why = await _hub(state, "GET", "/internal/relay/infra/machines")
    if why is None and isinstance(got, dict):
        out["vms"] = got.get("items") or []
        if got.get("truncated"):
            out["not_checked"].append(
                "Cloud machines: more than 5,000 exist, the rest were not listed."
            )
    elif why != "not_installed":
        out["machines_read"] = False
        out["not_checked"].append(
            f"Cloud machines: not checked. {why or 'The answer could not be read.'}"
        )
    got, why = await _hub(state, "GET", "/internal/relay/infra/identity")
    if why is None and isinstance(got, dict):
        out["accounts"] = [a for a in got.get("accounts") or [] if isinstance(a, dict)]
        out["accounts_read"] = True
    elif why == "not_installed":
        out["accounts_read"] = True
    else:
        out["not_checked"].append("Log sources: not checked, the cloud accounts could not be read.")
    listing, why = await _hub(state, "GET", "/internal/clusters")
    if why is not None or not isinstance(listing, list):
        out["not_checked"].append("Cluster nodes: not checked, the cluster list could not be read.")
        out["machines_read"] = False
        return out
    for c in listing:
        cid, name = str(c.get("id", "")), str(c.get("name") or c.get("id"))
        got, why = await _hub(
            state, "POST", "/internal/relay/kubernetes/wazuh/state", {"cluster_id": cid}
        )
        if why == "not_installed":
            continue
        if why is not None or not isinstance(got, dict) or got.get("error"):
            out["not_checked"].append(f"Nodes of {name}: not checked.")
            out["machines_read"] = False
            continue
        out["nodes"] += [{"cluster_id": cid, "cluster": name, "name": str(n.get("name")),
                          "ips": n.get("ips") or []} for n in got.get("nodes") or []]  # fmt: skip
        if link_mode == "installed" and got.get("installed") and got.get("sources"):
            out["configured"] |= set(map(str, got["sources"]))
    return out


async def promote(state: Any, session, row: SiemLink) -> None:
    """An install in progress becomes "installed" once the manager and indexer are ready."""
    try:
        got = await RelayReader(state.hub, row.cluster_id).state()
    except SiemError:
        return
    if got.get("installed") and got.get("manager_ready") and got.get("indexer_ready"):
        row.mode = "installed"


async def _read_wazuh(state: Any, row: SiemLink, now: datetime) -> dict:
    reader = reader_for(state, row)
    out: dict = {"agents": await reader.agents()}
    out["alerts_day"] = await reader.alerts(
        now - timedelta(hours=24), 0, 4000
    )  # shortcut: 4,000 newest alerts of 24 hours (stays under the 5 MB cap), counts are low past that
    out["alerts_high"] = await reader.alerts(now - checks.FIRING, checks.HIGH_LEVEL, 1000)
    out["alert_cap"] = min(1000, reader.max_alerts)
    out["counts"] = await reader.source_counts(now - timedelta(hours=24))
    if row.mode == "linked":
        out["version"] = await DirectReader(link_dict(row, state.box)).version()
        out["place"] = urlsplit(row.manager_url).hostname
        out["agent_address"] = row.agent_address or out["place"]
    else:
        info = await reader.state()
        out["version"], out["place"] = info.get("version"), f"cluster {row.cluster_id}"
        out["agent_address"] = info.get("agent_address")
    return out


async def read(state: Any, scan_id: str | None = None) -> int:
    """Read everything once; the new critical findings. With no Wazuh, nothing is read."""
    from omnikrux.secops import scanner

    now = state.clock()
    async with state.sessionmaker() as session:
        row = await session.get(SiemLink, "wazuh")
        if row is None:
            return 0
        if row.mode == "installing":
            await promote(state, session, row)
            await session.commit()
        if row.mode == "installing":
            return 0
        snap = await get_state(session, "read")
    wazuh = {**IDLE, **(snap.get("wazuh") or {})}
    inv = await read_inventory(state, row.mode)
    try:
        got = await _read_wazuh(state, row, now)
    except (SiemError, KeyError, TypeError, ValueError, AttributeError) as exc:
        say = str(exc) if isinstance(exc, SiemError) else "The Wazuh answer could not be read."
        async with state.sessionmaker() as session:
            if await session.get(SiemLink, "wazuh") is None:
                return 0  # removed while it was read
            wazuh.update(status="error", error=say)
            await put_state(session, "read", {**snap, "wazuh": wazuh}, now)
            await session.commit()
        return 0
    async with state.sessionmaker() as session:
        if await session.get(SiemLink, "wazuh") is None:
            return 0  # removed while it was read: nobody would ever close what is written now
        seen_before = await get_state(session, "seen")
        remembered = await get_state(session, "sources")
        github = [
            {"id": c.id, "kind": c.kind, "name": c.name}
            for c in await session.scalars(select(Connection))
        ]
        rows = hosts.build(inv["vms"], inv["nodes"], got["agents"], got["alerts_day"], Counter())
        uncovered = {r["key"]: r for r in rows if r["coverage"] == "no_agent"}
        seen = {k: v for k, v in seen_before.items() if k in uncovered}
        for k in uncovered:
            seen.setdefault(k, now.isoformat())
        if not inv["machines_read"]:
            seen = {**seen_before, **seen}  # a machine not listed this time keeps its start time
        defs = sources.catalog(inv["accounts"], github)
        items, remembered = sources.with_state(
            defs, got["counts"], remembered, inv["configured"], now
        )
        hits = checks.check_alerts(got["alerts_high"]) + checks.check_agents(
            got["agents"], now, parse
        )
        hits += checks.check_sources(items)
        hold = set()
        if not inv["accounts_read"]:
            hold.add("siem.source-silent")
        if len(got["alerts_high"]) >= got["alert_cap"]:
            hold.add("siem.alert")  # the newest 1,000 may hide other rules: keep what is open
        if inv["machines_read"]:
            hits += checks.check_uncovered(
                list(uncovered.values()), {k: parse(v) for k, v in seen.items()}, now
            )
        else:
            hold.add("siem.no-agent")
        critical = await scanner.keep(state, session, scan_id, PLACE, hits, {}, frozenset(), complete=True,
                                      areas=frozenset({"siem"}), hold=lambda f: f.check_id in hold) if scan_id else 0  # fmt: skip
        per = Counter()
        for f in await session.scalars(
            select(Finding).where(Finding.repo_id == PLACE, Finding.status == "open")
        ):
            if f.check_id == "siem.no-agent":
                per[f.path] += 1
            elif f.check_id == "siem.alert":
                per[f"agent:{f.path.split(':')[0]}"] += 1
            elif f.check_id == "siem.agent-disconnected":
                per[f"agent:{f.path}"] += 1
        for r in rows:
            r["findings"] = per.get(r["key"], 0) + (per.get(f"agent:{r['agent']['id']}", 0) if r["agent"] and r["kind"] != "agent" else 0)  # fmt: skip
        wazuh = {"version": got["version"], "place": got["place"], "status": "ok", "error": None,
                 "last_read": now.isoformat()}  # fmt: skip
        await put_state(session, "read", {"read_at": now.isoformat(), "wazuh": wazuh, "hosts": rows,
                                          "sources": items, "coverage": hosts.coverage(rows),
                                          "not_checked": inv["not_checked"],
                                          "agent_address": got["agent_address"], "accounts": inv["accounts"],
                                          "github": github}, now)  # fmt: skip
        await put_state(session, "seen", seen, now)
        await put_state(session, "sources", remembered, now)
        await session.commit()
    return critical


async def run(state: Any, scan_id: str) -> int:
    """The scanner's hook: never stops the rest of the scan."""
    try:
        return await read(state, scan_id)
    except Exception as exc:  # noqa: BLE001 (the SIEM part never stops the images scan)
        log.warning("The SIEM part of the scan failed (%s)", type(exc).__name__)
        return 0


async def close_findings(session, now: datetime, note: str) -> None:
    """The Wazuh was unlinked: its findings are gone with it, not fixed."""
    for f in await session.scalars(
        select(Finding).where(Finding.repo_id == PLACE, Finding.status.in_(LIVE))
    ):
        f.status, f.closed_at, f.note = "gone", now, note
    row = await session.get(SiemState, "read")
    if row is not None:
        await session.delete(row)
    _ = rules  # the checks register themselves on import
