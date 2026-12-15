"""Identity scan (S5d): OmniKrux's own people from the hub and the people of the cloud accounts
from the Cloud app, through the hub. Part of the images scan, so a daily scan and Scan now reach
it. A place that can't be read keeps its earlier findings and says why: never passed by not
looking."""

import logging
from typing import Any

from sqlalchemy import select

from omnikrux.appkit import HubAnswered, HubUnreachable
from omnikrux.secops import rules
from omnikrux.secops.models import Finding, IdentityPlace

log = logging.getLogger(__name__)

OMNIKRUX = "idn:omnikrux"
CLOUD = "idn:cloud:"
LIVE = ("open", "accepted")


async def _get(state: Any, path: str) -> tuple[dict | None, str | None]:
    """(answer, why not): the hub, or the app behind it, may be down or may refuse."""
    try:
        got = await state.hub.call("GET", path)
    except (HubUnreachable, HubAnswered):
        return None, "The hub could not be reached."
    if not isinstance(got, dict):
        return None, "The answer could not be read."
    if got.get("error"):
        return None, str(got["error"])[:200]
    return got, None


async def _place(session, pid: str, kind: str, name: str, *, read: bool, reason, now, not_checked):
    row = await session.get(IdentityPlace, pid) or IdentityPlace(id=pid)
    row.kind, row.name, row.read, row.reason = kind, name, read, reason
    if read:
        row.read_at = now
    row.not_checked = not_checked if read else row.not_checked or []
    session.add(row)


async def _keep(state, session, scan_id, pid, hits, held) -> int:
    from omnikrux.secops import scanner

    return await scanner.keep(state, session, scan_id, pid, hits, {}, frozenset(), complete=True,
                              areas=frozenset({"identity"}),
                              hold=lambda f: f.check_id in held)  # fmt: skip


async def run(state: Any, scan_id: str) -> int:
    """Read every identity source; the new critical findings."""
    now = state.clock()
    critical = 0
    people, why = await _get(state, "/internal/secops/people")
    async with state.sessionmaker() as session:
        if people is None:
            await _place(session, OMNIKRUX, "omnikrux", "OmniKrux", read=False,
                         reason=f"OmniKrux's people were not read. {why}", now=now,
                         not_checked=[])  # fmt: skip
        else:
            await _place(session, OMNIKRUX, "omnikrux", "OmniKrux", read=True, reason=None,
                         now=now, not_checked=rules.identity.omnikrux_not_checked(people))  # fmt: skip
            held = rules.identity.held_by(rules.identity.omnikrux_not_checked(people))
            critical += await _keep(state, session, scan_id, OMNIKRUX,
                                    rules.identity.check_omnikrux(people, now), held)  # fmt: skip
        await session.commit()
    cloud, why = await _get(state, "/internal/relay/infra/identity")
    async with state.sessionmaker() as session:
        if cloud is None:  # every known account keeps what it had, with the reason
            for row in await session.scalars(select(IdentityPlace).where(IdentityPlace.id.like(CLOUD + "%"))):  # fmt: skip
                row.read, row.reason = False, f"The Cloud app's identity read failed. {why}"
        else:
            seen = []
            for acc in cloud.get("accounts") or []:
                pid = CLOUD + str(acc.get("account_id"))
                seen.append(pid)
                kind = str(acc.get("provider") or "other")
                name = str(acc.get("name") or acc.get("account_id"))
                if not acc.get("read"):
                    await _place(session, pid, kind, name, read=False, now=now, not_checked=[],
                                 reason=str(acc.get("reason") or "This account could not be read.")[:300])  # fmt: skip
                    continue
                nc = rules.identity.cloud_not_checked(acc)
                cut = (
                    set().union(*rules.identity.HELD.values()) if cloud.get("truncated") else set()
                )  # a cut answer proves nothing is fixed
                await _place(session, pid, kind, name, read=True, reason=None, now=now,
                             not_checked=nc)  # fmt: skip
                critical += await _keep(state, session, scan_id, pid,
                                        rules.identity.check_cloud(acc, now),
                                        rules.identity.held_by(nc) | rules.identity.unread(acc) | cut)  # fmt: skip
            for row in await session.scalars(select(IdentityPlace).where(IdentityPlace.id.like(CLOUD + "%"))):  # fmt: skip
                if row.id not in seen:  # the account is no longer connected
                    for f in await session.scalars(select(Finding).where(Finding.repo_id == row.id, Finding.status.in_(LIVE))):  # fmt: skip
                        f.status, f.closed_at = "gone", now
                        f.note = "The cloud account is no longer connected."
                    await session.delete(row)
        await session.commit()
    return critical
