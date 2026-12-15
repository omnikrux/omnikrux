"""Management events of every cloud account, read only, for the Security app through the hub
relay (only Security may ask). Each account is read with its read login, from the cloud's own
free log: AWS CloudTrail LookupEvents, the Azure Activity Log, GCP Admin Activity and OCI Audit.
Nothing is turned on and nothing is created (no trail, no sink); a log that is off or a login
without the right is said in `errors`, never answered as "no events". A secret never leaves: the
cloud's reply is not kept, and a request's secret-sounding keys are dropped."""

import asyncio
import logging
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from omnikrux.cloud.http import CloudError
from omnikrux.infra.approvals import fail
from omnikrux.infra.models import Account, Resource
from omnikrux.infra.routes import Session

log = logging.getLogger(__name__)

internal = APIRouter(prefix="/internal")

CAP = 1000  # events per account and call
FIRST = timedelta(hours=24)  # where an account without a cursor starts
BACK = timedelta(days=90)  # CloudTrail keeps 90 days, so no cursor reaches further back
LATE = timedelta(
    minutes=30
)  # CloudTrail and Azure deliver late; the next read starts this much early; events repeat, ids stay
LEAST = timedelta(minutes=1)  # a capped window is halved until it is this short
NO_HUB = "The hub did not list the cloud logins."
NOT_LISTED = "The hub no longer lists this login."
NO_PLACE = "No place was scanned yet, so there is no log to read. Scan this account first."
UNREADABLE = "The activity log could not be read."
TOO_MANY = f"More than {CAP} events were waiting. The newest are read; older ones were skipped."
HOME = "us-east-1"  # CloudTrail keeps global events (sign-ins, IAM) here


class AuditBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    after: dict[str, str] = {}


def _cursor(value: str | None, now: datetime) -> datetime:
    if value is None:
        return now - FIRST
    try:
        at = datetime.fromisoformat(value)
    except ValueError:
        raise fail(422, "cursor", "A cursor is the time text this read gave before.") from None
    at = at if at.tzinfo else at.replace(tzinfo=UTC)
    return min(max(at, now - BACK), now)


async def _scopes(session, account: Account, listed: dict) -> list:
    """Where to read: AWS regions, Azure subscriptions, GCP projects, OCI (region, compartment)."""
    if account.provider == "aws":
        return list(dict.fromkeys([HOME, *(r["region"] for r in account.regions if r.get("enabled"))]))  # fmt: skip
    rows = (await session.execute(
        select(Resource.native_id, Resource.scope, Resource.region)
        .where(Resource.account_id == account.id).distinct()
    )).all()  # fmt: skip
    if account.provider == "azure":
        return sorted({n.split("/")[2] for n, _, _ in rows if n.startswith("/subscriptions/")})
    if account.provider == "gcp":
        return sorted({s for _, s, _ in rows if s})
    places = {(r, s) for _, s, r in rows if s and r}  # OCI identity resources have no region
    tenancy = str(listed.get("scope") or "")
    if tenancy.startswith("ocid1.tenancy."):  # IAM changes are logged in the tenancy itself
        places |= {(r, tenancy) for r, _ in places}
    return sorted(places)


def _out(row: dict, account: Account) -> dict:
    return {"id": row["id"], "time": row["at"].astimezone(UTC).isoformat(),
            "account_id": account.id, "account_name": account.name, "provider": account.provider,
            "region": row["region"], "actor": row["actor"], "actor_type": row["actor_type"],
            "action": row["action"], "resource": row["resource"], "source_ip": row["source_ip"],
            "outcome": row["outcome"], "detail": row["detail"]}  # fmt: skip


async def _bad():
    return [], None, {"code": "cursor", "message": "The cursor is not a time this read gave."}


async def _one(state, account: Account, listed: dict | None, scopes: list, since, until):
    """(events, cursor, error) of one account; an error leaves the cursor where it was. A read
    over the cap is read again over half the window, so no scope hides the others and no event
    falls between two calls."""
    reader = getattr(state.debuggers.get(account.provider), "audit", None)
    if listed is None:
        return [], None, {"code": "not_listed", "message": NOT_LISTED}
    if not scopes:
        return [], None, {"code": "no_place", "message": NO_PLACE}
    end = until
    try:
        while True:
            found, capped = await reader(state.syncer.ctx(listed), scopes, since, end, CAP)
            if not capped or end - since <= LEAST:
                break
            end = since + (end - since) / 2
    except CloudError as exc:
        return [], None, {"code": exc.code or "cloud_error", "message": exc.message}
    except Exception as exc:  # noqa: BLE001 (said in words; logged by type, never the reply)
        log.error("Reading the audit log of %s failed: %s", account.id, type(exc).__name__)
        return [], None, {"code": "unreadable", "message": UNREADABLE}
    found.sort(key=lambda r: r["at"])
    if capped:  # even the shortest window was over the cap: the newest are read
        return found, found[-1]["at"] if found else end, {"code": "too_many", "message": TOO_MANY}
    return found, end if end < until else max(since, until - LATE), None


@internal.post("/audit-events")
async def audit_events(body: AuditBody, request: Request, session: Session) -> dict:
    state = request.app.state
    now = state.clock()
    now = now if now.tzinfo else now.replace(tzinfo=UTC)
    since, bad = {}, set()
    for a, c in body.after.items():  # a bad cursor spoils its own account only
        try:
            since[a] = _cursor(c, now)
        except HTTPException:
            bad.add(a)
    try:
        listed = {a["id"]: a for a in await state.hub_cloud.accounts()}
    except CloudError as exc:
        raise fail(502, "hub", exc.message or NO_HUB) from None
    accounts = [
        a for a in await session.scalars(select(Account).order_by(Account.name, Account.id))
        if getattr(state.debuggers.get(a.provider), "audit", None)
    ]  # fmt: skip
    work = [(a, listed.get(a.id), await _scopes(session, a, listed.get(a.id) or {})) for a in accounts]  # fmt: skip
    results = await asyncio.gather(*(
        _bad() if a.id in bad else _one(state, a, li, sc, since.get(a.id) or now - FIRST, now)
        for a, li, sc in work
    ))  # fmt: skip
    events, cursors, errors = [], {}, []
    for (account, _, _), (found, cursor, error) in zip(work, results, strict=True):
        events += [_out(r, account) for r in found]
        if cursor:
            cursors[account.id] = cursor.astimezone(UTC).isoformat()
        if not cursor and account.id in body.after:
            cursors[account.id] = body.after[account.id]  # a failed read leaves it where it was
        if error:
            errors.append({"account_id": account.id, **error})
    events.sort(key=lambda e: e["time"])
    return {"events": events, "cursors": cursors, "errors": errors}
