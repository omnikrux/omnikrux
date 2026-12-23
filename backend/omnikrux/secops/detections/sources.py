"""Polling (S7c): the scanner's tick calls `poll`. OmniKrux's audit feed and Kubernetes (Events and
Falco) every minute, the clouds every 5 minutes, one source at a time, each with its own cursor.
A source that fails keeps its last good read time and shows its error; the others carry on.
Every read after a cursor is a POST with a JSON body: the hub relay drops query strings."""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from sqlalchemy import select

from omnikrux.appkit import HubAnswered, HubUnreachable
from omnikrux.secops.detections import rules as R
from omnikrux.secops.detections import store
from omnikrux.secops.models import RegistryConn

log = logging.getLogger(__name__)
FAST, SLOW = (
    timedelta(seconds=50),
    timedelta(minutes=5),
)  # a little under 1 minute: the tick is 60 s
RECENT = timedelta(hours=24)  # an older event found on a first read is history, not a detection
PAGES = 20
KUBE = "/internal/relay/kubernetes/"
MANAGED = ("This cluster's API audit log needs the cloud's paid control-plane logging, so OmniKrux "
           "does not read it.")  # fmt: skip


async def call(state: Any, method: str, path: str, body=None):
    """(answer, problem): problem is None, "not_installed" or a plain sentence."""
    try:
        return await state.hub.call(method, path, body), None
    except HubAnswered as exc:
        d = exc.detail if isinstance(exc.detail, dict) else {}
        if d.get("code") == "app_not_installed":
            return None, "not_installed"
        return None, str(d.get("message") or "The app refused the read.")[:300]
    except HubUnreachable:
        return None, "The app could not be reached."


def say(why: str) -> str:
    if why == "not_installed":
        return "The Kubernetes app is not installed."
    # The Kubernetes app words it "while trying to <action>"; here the action is the cluster itself.
    return why.replace(" while trying to read the cluster.", ".")


async def set_row(session, key: str, now, *, source: str, place: str, error: str | None = None,
                  state: str = "ok", **extra) -> None:  # fmt: skip
    """A source's row. An error keeps the last good read time."""
    old = await store.get(session, f"src:{key}")
    last = old.get("last_read_at")
    if error is None:
        last = now.isoformat()
    await store.put(session, f"src:{key}", {"key": key, "source": source, "place": place,
                    "state": "error" if error else state, "last_read_at": last, "error": error, **extra})  # fmt: skip


async def build_ctx(state: Any, session, clusters: list[dict]) -> tuple[R.Ctx, set[str]]:
    on, settings = await store.rule_config(session)
    regs = [(r.kind, r.base_url) for r in await session.scalars(select(RegistryConn))]
    prod = {
        str(c["id"])
        for c in clusters
        if str(c.get("environment") or "").lower() in ("production", "prod")
    }
    return R.Ctx(settings, prod, R.hosts_of(regs)), on


async def _save(state, session, found: list, on: set[str]) -> list[str]:
    notices = []
    for m, source, event_id, when in found:
        if (note := await store.record(state, session, m, source, event_id, when, on)) is not None:
            notices.append(note)
    return notices


def old_first(first: bool, now, when) -> bool:
    """A match older than 24 h found on a source's first read is history; it is counted, not stored."""
    return first and now - when > RECENT


async def poll_omnikrux(state, ctx, on, now) -> None:
    async with state.sessionmaker() as session:
        cur = (await store.get(session, "cur:omnikrux")).get("after")
    first = cur is None
    found, after, dropped = [], cur or 0, 0
    # shortcut: the first read walks the feed to its end once and keeps only the last page, upgrade
    # when the hub can answer "the newest N" directly.
    for _ in range(10_000 if first else PAGES):
        got, why = await call(state, "GET", f"/internal/secops/audit?after={after}&limit=1000")
        if why:
            async with state.sessionmaker() as session:
                await set_row(
                    session,
                    "omnikrux",
                    now,
                    source="omnikrux",
                    place="OmniKrux audit log",
                    error=why,
                )
                await session.commit()
            return
        items = got.get("items") or []
        if first:
            found, dropped = [], 0
        for rec in items:
            when = R.parse_time(rec["at"])
            if m := R.omnikrux(rec, ctx):
                if old_first(first, now, when):
                    dropped += 1
                else:
                    found.append((m, "omnikrux", str(rec["id"]), when))
        after = got.get("next_after") or after
        if len(items) < 1000:
            break
    async with state.sessionmaker() as session:
        notices = await _save(state, session, found, on)
        await store.put(session, "cur:omnikrux", {"after": after})
        await set_row(
            session,
            "omnikrux",
            now,
            source="omnikrux",
            place="OmniKrux audit log",
            skipped_old=dropped,
        )
        await session.commit()
    await store.notify_all(state, notices)


async def poll_cluster(state, cluster, ctx, on, now) -> None:
    cid, name = str(cluster["id"]), str(cluster.get("name") or cluster["id"])
    c = {"id": cid, "name": name}
    # Every relay call comes first; the database is written once, afterwards, in one short block.
    async with state.sessionmaker() as session:
        ev_cur = (await store.get(session, f"cur:events:{cid}")).get("after")
        fa_cur = (await store.get(session, f"cur:falco:{cid}")).get("after")
    got, ev_why = await call(state, "POST", f"{KUBE}events/{cid}", {"after": ev_cur, "limit": 1000})
    st, st_why = await call(state, "GET", f"{KUBE}falco/{cid}/state")
    alerts, al_cur, al_why = [], fa_cur, None
    if not st_why and st.get("installed"):
        for _ in range(4):
            page, al_why = await call(
                state, "POST", f"{KUBE}falco/{cid}/alerts", {"after": al_cur, "limit": 500}
            )
            if al_why:
                break
            alerts += page.get("alerts") or []
            al_cur = page.get("cursor") or al_cur
            if len(page.get("alerts") or []) < 500:
                break
    notices: list[str] = []
    async with state.sessionmaker() as session:
        if ev_why:
            await set_row(
                session, f"events:{cid}", now, source="events", place=name, error=say(ev_why)
            )
        else:
            first, dropped, found = ev_cur is None, 0, []
            for ev in got.get("events") or []:
                when = R.parse_time(ev["time"])
                if m := R.kube_event(ev, c, ctx):
                    if old_first(first, now, when):
                        dropped += 1
                    else:
                        found.append((m, "events", f"{cid}:{ev['uid']}", when))
            notices += await _save(state, session, found, on)
            await store.put(session, f"cur:events:{cid}", {"after": got.get("cursor")})
            await set_row(
                session, f"events:{cid}", now, source="events", place=name, skipped_old=dropped
            )
        if st_why:
            await set_row(
                session, f"falco:{cid}", now, source="falco", place=name, error=say(st_why)
            )
        else:
            notices += await _falco(
                state, session, c, st, ctx, on, now, alerts, fa_cur, al_cur, al_why
            )
        await session.commit()
    await store.notify_all(state, notices)


async def _falco(state, session, c, st, ctx, on, now, alerts, was, cur, why) -> list[str]:
    cid, name = c["id"], c["name"]
    k8s = st.get("k8saudit")
    if k8s is None:
        await set_row(session, f"k8saudit:{cid}", now, source="k8saudit", place=name, state="not_read", error=None, note=MANAGED)  # fmt: skip
    else:
        flow = (
            "receiving"
            if k8s.get("receiving")
            else "waiting"
            if k8s.get("enabled")
            else "not_set_up"
        )
        await set_row(session, f"k8saudit:{cid}", now, source="k8saudit", place=name, state=flow, k8saudit=k8s,
                      last_event_at=k8s.get("last_event_at"))  # fmt: skip
    if not st.get("installed"):
        await set_row(
            session,
            f"falco:{cid}",
            now,
            source="falco",
            place=name,
            state="not_installed",
            falco=st,
        )
        return []
    first, dropped, found = was is None, 0, []
    for al in alerts:
        when = R.parse_time(al["time"])
        if m := R.falco(al, c, ctx):
            if old_first(first, now, when):
                dropped += 1
            else:
                found.append(
                    (
                        m,
                        "k8saudit" if al.get("source") == "k8saudit" else "falco",
                        str(al["id"]),
                        when,
                    )
                )
    if why:
        await set_row(
            session, f"falco:{cid}", now, source="falco", place=name, error=say(why), falco=st
        )
    else:
        flow = "alerts_flowing" if st.get("last_alert_at") or alerts else "no_alerts"
        await set_row(session, f"falco:{cid}", now, source="falco", place=name, state=flow, falco=st,
                      skipped_old=dropped)  # fmt: skip
    notices = await _save(state, session, found, on)
    await store.put(session, f"cur:falco:{cid}", {"after": cur})
    return notices


async def poll_cloud(state, ctx, on, now) -> None:
    async with state.sessionmaker() as session:
        cur = (await store.get(session, "cur:cloud")).get("after") or {}
    got, why = await call(state, "POST", "/internal/relay/infra/audit-events", {"after": cur})
    ident, _ = await call(state, "GET", "/internal/relay/infra/identity")
    names = {
        str(a.get("id")): str(a.get("name"))
        for a in (ident or {}).get("accounts") or []
        if isinstance(a, dict)
    }
    async with state.sessionmaker() as session:
        if why:
            if why == "not_installed":
                for k in [
                    k for k in await _src_keys(session) if k == "cloud" or k.startswith("cloud:")
                ]:
                    await session.delete(await session.get(store.DetectionState, f"src:{k}"))
            else:
                await set_row(
                    session, "cloud", now, source="cloud", place="Cloud accounts", error=why
                )
            await session.commit()
            return
        if old := await session.get(
            store.DetectionState, "src:cloud"
        ):  # an earlier failed read is over
            await session.delete(old)
        events = got.get("events") or []
        found, dropped = [], {}
        for ev in events:
            when = R.parse_time(ev["time"])
            if m := R.cloud(ev, ctx):
                if old_first(str(ev["account_id"]) not in cur, now, when):
                    dropped[str(ev["account_id"])] = dropped.get(str(ev["account_id"]), 0) + 1
                else:
                    found.append((m, "cloud", f"{ev['account_id']}:{ev['id']}", when))
        notices = await _save(state, session, found, on)
        await store.put(session, "cur:cloud", {"after": {**cur, **(got.get("cursors") or {})}})
        errors = {
            str(e["account_id"]): str(e.get("message") or e.get("code"))
            for e in got.get("errors") or []
        }
        accounts = (
            set(got.get("cursors") or {}) | errors.keys() | {str(ev["account_id"]) for ev in events}
        )
        for aid in accounts:
            place = names.get(aid) or next(
                (str(e["account_name"]) for e in events if str(e["account_id"]) == aid), aid
            )
            await set_row(session, f"cloud:{aid}", now, source="cloud", place=place, error=errors.get(aid),
                          skipped_old=dropped.get(aid, 0))  # fmt: skip
        if isinstance(ident, dict) and isinstance(
            ident.get("accounts"), list
        ):  # Cloud still lists them
            for k in await _src_keys(session):
                if k.startswith("cloud:") and k[6:] not in names.keys() | accounts:
                    await session.delete(await session.get(store.DetectionState, f"src:{k}"))
        await session.commit()
    await store.notify_all(state, notices)


async def _src_keys(session) -> list[str]:
    rows = await session.scalars(
        select(store.DetectionState.key).where(store.DetectionState.key.like("src:%"))
    )
    return [k[4:] for k in rows]


async def poll(state: Any) -> None:
    """Whatever is due; never raises (the scan tick goes on)."""
    now = state.clock()
    try:
        async with state.sessionmaker() as session:
            polled = await store.get(session, "polled")
        due = lambda key, every: key not in polled or now - R.parse_time(polled[key]) >= every
        want = [
            k
            for k, e in (("fast", FAST), ("cloud", SLOW), ("prune", timedelta(hours=1)))
            if due(k, e)
        ]
        if not want:
            return
        for k in want:
            polled[k] = now.isoformat()
        async with state.sessionmaker() as session:
            await store.put(session, "polled", polled)
            if "prune" in want:
                await store.prune(session, now)
            await session.commit()
        listing, why = await call(state, "GET", "/internal/clusters")
        clusters = listing if why is None and isinstance(listing, list) else None
        async with state.sessionmaker() as session:
            ctx, on = await build_ctx(state, session, clusters or [])
        if "fast" in want:
            if clusters is None:
                async with (
                    state.sessionmaker() as session
                ):  # production is unknown: do not read past it
                    await set_row(session, "omnikrux", now, source="omnikrux", place="OmniKrux audit log",
                                  error="The cluster list could not be read, so production is not known.")  # fmt: skip
                    await session.commit()
            else:
                await _safe(poll_omnikrux(state, ctx, on, now))
            for c in clusters or []:
                await _safe(poll_cluster(state, c, ctx, on, now))
            await _forget_clusters(
                state, {str(c["id"]) for c in clusters} if clusters is not None else None
            )
        if "cloud" in want:
            await _safe(poll_cloud(state, ctx, on, now))
    except Exception as exc:  # noqa: BLE001 (detections never stop the scan tick)
        log.warning("Detections polling failed (%s)", type(exc).__name__)


async def _safe(coro) -> None:
    try:
        await coro
    except Exception as exc:  # noqa: BLE001 (one source never stops the others)
        log.warning("A detections source failed (%s)", type(exc).__name__)


async def _forget_clusters(state, ids: set[str] | None) -> None:
    if ids is None:
        return
    async with state.sessionmaker() as session:
        for k in await _src_keys(session):
            kind, _, cid = k.partition(":")
            if kind in ("events", "falco", "k8saudit") and cid not in ids:
                await session.delete(await session.get(store.DetectionState, f"src:{k}"))
        await session.commit()
