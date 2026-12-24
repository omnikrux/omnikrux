"""Sending (S6d): Security's finding changes and OmniKrux's audit records go to the destinations the
Admin set up (Wazuh, Splunk, Elastic, Sentinel, syslog over TLS). It works with no Wazuh.

Only changes are sent: a finding that is new, changed, fixed, accepted or reopened, and each audit
record once. A cycle (every few seconds) finds the changes by comparing the findings with what it
saw last time, puts each event in the queue of every destination that wants it, then sends each
queue in batches of 500. A failed batch stays; the retry waits 30 seconds, then doubles up to 30
minutes. A queue keeps 7 days or 200,000 events; the oldest beyond that go and are counted."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select

from omnikrux.secops.detections import store as detections
from omnikrux.secops.models import Finding, SiemDestination, SiemLink, SiemQueued, SiemState, utc
from omnikrux.secops.siem import scan
from omnikrux.secops.siem.senders import (
    Dest,
    Rejected,
    SendError,
    TooBig,
    elastic,
    sentinel,
    splunk,
    syslog,
    wazuh,
)
from omnikrux.secops.siem.wazuh import link_dict, relay_target

log = logging.getLogger(__name__)
BATCH = 500
KEEP = timedelta(days=7)
QUEUE_MAX = 200_000
BACKOFF_FIRST, BACKOFF_MAX = timedelta(seconds=30), timedelta(minutes=30)
TICK = 5.0  # seconds between cycles
BATCHES_PER_CYCLE = 20
AUDIT_PAGES = 50  # pages of 1,000 a cycle reads from the hub
SENDERS = {"splunk": splunk.send, "elastic": elastic.send, "sentinel": sentinel.send,
           "syslog": syslog.send, "wazuh": wazuh.send}  # fmt: skip
# kind: (config fields with a default or None when required, optional fields, secret fields, required secrets)
SPEC = {
    "splunk": ({"url": None, "sourcetype": "omnikrux:event"}, ("index", "ca_pem"), ("token",), ("token",)),
    "elastic": ({"url": None, "data_stream": "logs-omnikrux-default"}, ("ca_pem",), ("api_key",), ("api_key",)),
    "sentinel": ({"tenant_id": None, "client_id": None, "dce_url": None, "dcr_immutable_id": None,
                  "stream": None}, (), ("client_secret",), ("client_secret",)),
    "syslog": ({"host": None, "port": 6514}, ("ca_pem",), ("client_cert", "client_key"), ()),
    "wazuh": ({}, (), (), ()),
}  # fmt: skip
URLS = {"url", "dce_url"}
NAMES = re.compile(r"^[A-Za-z0-9._-]{1,200}$")
HOST = re.compile(r"^[A-Za-z0-9._:-]{1,253}$")
LOOPBACK = {"127.0.0.1", "localhost", "::1"}


class Invalid(Exception):
    """A plain sentence for the person who typed it."""


# --- what the person typed ---------------------------------------------------------------------


def _url(value: str, name: str) -> str:
    from urllib.parse import urlsplit

    try:
        p = urlsplit(value)
        host, _ = p.hostname, p.port
    except ValueError:
        host = None
    plain = p.scheme == "http" and host in LOOPBACK if host else False
    if not host or (p.scheme != "https" and not plain) or p.username or p.query or p.fragment:
        raise Invalid(
            f"{name}: give the address as https://host (plain http only for this machine)."
        )
    return value.rstrip("/")


def clean(kind: str, config: dict, secret: dict) -> tuple[dict, dict]:
    """The config and secret fields to keep, checked. Unknown fields are refused."""
    if kind not in SPEC:
        raise Invalid("That kind of destination is not supported.")
    need, optional, secrets, required = SPEC[kind]
    if set(config) - set(need) - set(optional):
        raise Invalid("A setting that this destination does not have was given.")
    if set(secret) - set(secrets):
        raise Invalid("A secret that this destination does not have was given.")
    out: dict = {}
    for k, default in need.items():
        v = config.get(k, default)
        if v in (None, ""):
            raise Invalid(f"{k}: this is needed.")
        out[k] = v
    for k in optional:
        if config.get(k):
            out[k] = config[k]
    for k in URLS & set(out):
        out[k] = _url(str(out[k]), k)
    for k in (
        "tenant_id",
        "client_id",
        "dcr_immutable_id",
        "stream",
        "data_stream",
        "sourcetype",
        "index",
    ):
        if k in out and not NAMES.fullmatch(str(out[k]).replace(":", ".")):
            raise Invalid(f"{k}: use letters, digits, dots, dashes and underscores only.")
    if kind == "syslog":
        if not HOST.fullmatch(str(out["host"])):
            raise Invalid("host: give a host name or address.")
        try:
            out["port"] = int(out["port"])
        except (TypeError, ValueError):
            raise Invalid("port: give a number.") from None
        if not 1 <= out["port"] <= 65535:
            raise Invalid("port: give a number from 1 to 65535.")
        if bool(secret.get("client_cert")) != bool(secret.get("client_key")):
            raise Invalid("Give both the client certificate and its key, or neither.")
    if {k for k in required if not secret.get(k)}:
        raise Invalid(f"{required[0].replace('_', ' ')}: this is needed.")
    for k in ("token", "api_key", "client_secret"):  # these go in a header or a form
        if any(c in secret.get(k, "") for c in "\r\n"):
            raise Invalid(f"{k.replace('_', ' ')}: it must be one line.")
    return out, {k: v for k, v in secret.items() if v}


def seal(state: Any, secret: dict) -> bytes | None:
    return state.box.encrypt(json.dumps(secret).encode()) if secret else None


def unseal(state: Any, row: SiemDestination) -> dict:
    return json.loads(state.box.decrypt(row.secret)) if row.secret else {}


async def queued(session, dest_id: str) -> int:
    return await session.scalar(select(func.count()).select_from(SiemQueued)
                                .where(SiemQueued.destination_id == dest_id)) or 0  # fmt: skip


async def out(session, row: SiemDestination) -> dict:
    return {"id": row.id, "kind": row.kind, "name": row.name, "enabled": row.enabled,
            "send": {"findings": row.send_findings, "audit": row.send_audit}, "config": row.config,
            "secret_set": bool(row.secret),
            "state": {"last_sent_at": utc(row.last_sent_at).isoformat() if row.last_sent_at else None,
                      "last_error": row.last_error, "queued": await queued(session, row.id),
                      "dropped": row.dropped}}  # fmt: skip


# --- events ------------------------------------------------------------------------------------


def finding_event(f: Finding, change: str, at: datetime) -> dict:
    return {"type": "finding", "at": at.isoformat(), "source": "omnikrux", "change": change, "id": f.id,
            "check_id": f.check_id, "area": f.area, "severity": f.severity, "title": f.title,
            "place": f.place, "status": f.status, "url": f"/api/secops/findings/{f.id}"}  # fmt: skip


def change_of(before: list | None, status: str, severity: str) -> str | None:
    if before is None:
        return "new" if status in ("open", "accepted") else None
    if before[0] != status:
        return {"fixed": "fixed", "accepted": "accepted"}.get(
            status, "reopened" if status == "open" else None
        )
    return "changed" if before[1] != severity else None


async def finding_events(state: Any, session) -> list[dict]:
    """The changes since the last cycle. The first cycle only remembers: it sends nothing."""
    now = state.clock()
    known = await scan.get_state(session, "sent")
    first = await session.get(SiemState, "sent") is None
    seen, events = {}, []
    for fid, status, severity in await session.execute(
        select(Finding.id, Finding.status, Finding.severity)
    ):
        seen[fid] = [status, severity]
        change = None if first else change_of(known.get(fid), status, severity)
        if change:
            events.append(finding_event(await session.get(Finding, fid), change, now))
    if first or seen != known:
        await scan.put_state(session, "sent", seen, now)
    return events


async def audit_events(state: Any, session) -> list[dict]:
    """New hub audit records, oldest first. With no cursor yet it only moves to the end."""
    cursor = (await scan.get_state(session, "audit_cursor")).get("after")
    events, after = [], cursor
    for _ in range(
        AUDIT_PAGES if cursor is not None else 10_000
    ):  # the first read walks to the end
        got = await state.hub.call("GET", f"/internal/secops/audit?after={after or 0}&limit=1000")
        items = got.get("items") or []
        if cursor is not None:
            events += [{"type": "audit", "at": r.get("at"), "source": "omnikrux", "id": r["id"],
                        "app": r.get("app"), "actor": r.get("actor"), "action": r.get("action"),
                        "target": r.get("target"), "outcome": r.get("outcome"),
                        "detail": r.get("detail")} for r in items]  # fmt: skip
        after = got.get("next_after") or after
        if not items or len(items) < 1000:
            break
    if after != cursor:
        await scan.put_state(session, "audit_cursor", {"after": after}, state.clock())
    return events


async def enqueue(
    state: Any, session, dests: list[SiemDestination], findings: list, audit: list
) -> None:
    now = state.clock()
    for d in dests:
        wanted = (findings if d.send_findings else []) + (audit if d.send_audit else [])
        session.add_all(SiemQueued(destination_id=d.id, at=now, event=e) for e in wanted)


async def trim(state: Any, session, dest: SiemDestination) -> None:
    now = state.clock()
    q = SiemQueued.destination_id == dest.id
    old = (
        await session.execute(delete(SiemQueued).where(q, SiemQueued.at < now - KEEP))
    ).rowcount or 0
    over = max(0, await queued(session, dest.id) - QUEUE_MAX)
    if over:
        oldest = select(SiemQueued.id).where(q).order_by(SiemQueued.id).limit(over)
        await session.execute(delete(SiemQueued).where(SiemQueued.id.in_(oldest)))
    dest.dropped += old + over


# --- sending -----------------------------------------------------------------------------------


async def build(state: Any, session, row: SiemDestination) -> Dest:
    d = Dest(row.kind, row.config, unseal(state, row))
    if row.kind == "wazuh":
        link = await session.get(SiemLink, "wazuh")
        if link is not None and link.mode == "linked":
            d.link = {**link_dict(link, state.box), "mode": "linked"}
        elif link is not None and link.mode in ("installed", "found"):
            d.link = {"mode": "installed", "cluster_id": link.cluster_id,
                      "target": relay_target(link, state.box)}  # fmt: skip
        d.hub = state.hub
    return d


def sentence(exc: Exception) -> str:
    return (
        str(exc) if isinstance(exc, SendError) else "The send failed for a reason this can't tell."
    )


async def push(send, dest: Dest, events: list[dict]) -> None:
    """Send; a batch over the receiver's size limit goes in halves.
    shortcut: if the second half fails after the first went, the batch is retried whole and the
    first half arrives twice; upgrade when a receiver is seen to need it."""
    try:
        await send(dest, events)
    except TooBig:
        if len(events) == 1:
            raise Rejected("The receiver refused an event for being too big.") from None
        mid = len(events) // 2
        refused: list[tuple[Rejected, int]] = []
        for half in (
            events[:mid],
            events[mid:],
        ):  # a refusal in the first half must not lose the second
            try:
                await push(send, dest, half)
            except Rejected as exc:
                refused.append((exc, exc.count or len(half)))
        if refused:
            raise Rejected(str(refused[0][0]), sum(n for _, n in refused))


async def deliver(state: Any, row: SiemDestination) -> None:
    """Send the queue of one destination, a batch at a time, until empty or a batch fails."""
    for _ in range(BATCHES_PER_CYCLE):
        async with state.sessionmaker() as session:
            dest = await session.get(SiemDestination, row.id)
            if dest is None or not dest.enabled:
                return
            batch = list(await session.scalars(select(SiemQueued).where(SiemQueued.destination_id == dest.id)
                                               .order_by(SiemQueued.id).limit(BATCH)))  # fmt: skip
            if not batch:
                return
            now = state.clock()
            try:
                await push(
                    SENDERS[dest.kind], await build(state, session, dest), [b.event for b in batch]
                )
            except Rejected as exc:  # a retry would get the same answer: drop and count
                await session.execute(
                    delete(SiemQueued).where(SiemQueued.id.in_([b.id for b in batch]))
                )
                dest.dropped += exc.count or len(batch)
                dest.last_error, dest.fails, dest.retry_at = str(exc), 0, None
                await session.commit()
                continue
            except Exception as exc:  # noqa: BLE001 (a failed batch stays queued and is retried)
                if not isinstance(exc, SendError):
                    log.warning("Sending to a SIEM destination failed (%s)", type(exc).__name__)
                dest.fails += 1
                dest.last_error = sentence(exc)
                dest.retry_at = now + min(BACKOFF_FIRST * 2 ** min(dest.fails - 1, 6), BACKOFF_MAX)
                await session.commit()
                return
            await session.execute(
                delete(SiemQueued).where(SiemQueued.id.in_([b.id for b in batch]))
            )
            dest.last_sent_at, dest.last_error, dest.fails, dest.retry_at = now, None, 0, None
            await session.commit()


IDLE_EVERY = timedelta(minutes=1)


async def cycle(state: Any) -> None:
    """One pass: find the changes, queue them, trim, send what is due."""
    async with state.sessionmaker() as session:
        dests = list(await session.scalars(select(SiemDestination)))
        audit = []  # read first: the hub is never waited on with a write open
        if any(d.enabled and d.send_audit for d in dests):
            try:
                audit = await audit_events(state, session)
            except Exception as exc:  # noqa: BLE001 (the hub may be down: the cursor stays, nothing is lost)
                log.warning("The audit feed could not be read (%s)", type(exc).__name__)
        findings = []
        last = getattr(state, "siem_idle_read", None)
        # with nothing to send to, the baseline only needs to stay fresh, so once a minute is enough
        if any(d.enabled for d in dests) or last is None or state.clock() - last >= IDLE_EVERY:
            state.siem_idle_read = state.clock()
            findings = await finding_events(state, session)  # so the baseline is never stale
            findings += await detections.detection_events(session, state.clock())
        await enqueue(state, session, [d for d in dests if d.enabled], findings, audit)
        gone = SiemQueued.destination_id.not_in([d.id for d in dests])  # deleted while this ran
        await session.execute(delete(SiemQueued).where(gone))
        for d in dests:
            await trim(state, session, d)
        await session.commit()
    now = state.clock()
    for d in dests:
        if d.enabled and (d.retry_at is None or utc(d.retry_at) <= now):
            try:
                await deliver(state, d)
            except Exception as exc:  # noqa: BLE001 (one destination never starves the others)
                log.warning("Sending to a SIEM destination failed (%s)", type(exc).__name__)


async def loop(state: Any) -> None:
    while True:
        try:
            await cycle(state)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 (sending never stops the app)
            log.warning("A sending cycle failed (%s)", type(exc).__name__)
        await asyncio.sleep(TICK)


async def test_event(state: Any, row: SiemDestination) -> dict:
    """One event of type "test", sent now and not queued. The answer is {ok, error}."""
    async with state.sessionmaker() as session:
        dest = await build(state, session, row)
    event = {"type": "test", "at": state.clock().isoformat(), "source": "omnikrux",
             "title": "OmniKrux test event"}  # fmt: skip
    try:
        await SENDERS[row.kind](dest, [event])
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": sentence(exc)}
    return {"ok": True, "error": None}
