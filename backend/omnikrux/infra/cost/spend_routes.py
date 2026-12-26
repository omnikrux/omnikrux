"""The Spend page: what each account really spent, from its own billing data. Read only."""

import re
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select

from omnikrux.audit.store import AppAuditEntry, AuditUnavailable, actor_of, no_audit_message
from omnikrux.cloud.http import CloudError
from omnikrux.infra.cost import spend
from omnikrux.infra.models import Environment, History, Spend, SpendLimit, SpendSource, utc
from omnikrux.infra.routes import Session, fail, iso
from omnikrux.stamp import check, guard, stamp

router = APIRouter()
_BUCKET = re.compile(r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$")
_PREFIX = re.compile(r"^[A-Za-z0-9._=/-]*$")
_REGION = re.compile(r"^[a-z]{2}(-[a-z]+)+-\d$")
AWS_SETUP = (
    "Create a cost and usage export in the AWS Billing console (Data Exports, type CUR 2.0), as CSV with gzip and "
    "resource IDs and tags included, delivered to an S3 bucket of yours. Then say where it is here. "
    "OmniKrux never creates the export. The export and reading it may add small S3 charges to "
    "your AWS bill."
)


class AwsSource(BaseModel):
    model_config = ConfigDict(extra="forbid")
    bucket: str = Field(max_length=63)
    prefix: str = Field("", max_length=200)
    region: str = Field(max_length=30)
    version: str | None = Field(default=None, max_length=40)  # what the form opened with


class Limit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    amount: float = Field(gt=0, le=1_000_000_000)
    currency: str = Field(min_length=3, max_length=3)
    version: str | None = Field(default=None, max_length=40)


def _limit_version(limit: SpendLimit | None) -> str:
    return "none" if limit is None else stamp(limit.amount, limit.currency)


def _limit_out(limit: SpendLimit | None, source: SpendSource | None, month: float) -> dict | None:
    if limit is None:
        return None
    percent, status = spend.use(limit, source, month)
    return {"amount": limit.amount, "currency": limit.currency, "percent": percent,
            "state": status, "version": _limit_version(limit)}  # fmt: skip


def _source_version(source: SpendSource | None) -> str:
    """The stamp of where the export is, never of what was read from it."""
    if source is None or not source.bucket:
        return "none"
    return stamp(source.bucket, source.prefix or "", source.region)


def _sums(rows: list[Spend], month_start: str, since: str) -> dict:
    """Last 30 days and the month so far, in total and by each name of the two views."""
    out: dict[str, dict[str, list[float]]] = {"total": defaultdict(lambda: [0.0, 0.0]),
                                              "service": defaultdict(lambda: [0.0, 0.0]),
                                              "environment": defaultdict(lambda: [0.0, 0.0])}  # fmt: skip
    for r in rows:
        if r.day >= since:
            out[r.kind][r.name][0] += r.amount
        if r.day >= month_start:
            out[r.kind][r.name][1] += r.amount
    return out


def _named(sums: dict[str, list[float]]) -> list[dict]:
    return sorted(
        ({"name": n, "last30": round(a, 2), "month": round(m, 2)} for n, (a, m) in sums.items()),
        key=lambda x: (-x["last30"], x["name"]),
    )


@router.get("/spend")
async def spend_page(request: Request, session: Session) -> dict:
    state = request.app.state
    try:
        accounts = await state.hub_cloud.accounts()
    except CloudError:
        raise fail(
            503, "hub_down", "OmniKrux's hub is not answering, so the accounts are unknown."
        ) from None
    now = state.clock()
    start, today = spend.window(now)
    since, month_start = (start + timedelta(days=1)).isoformat(), today.replace(day=1).isoformat()
    sources = {s.account_id: s for s in await session.scalars(select(SpendSource))}
    limits = {s.account_id: s for s in await session.scalars(select(SpendLimit))}
    held: dict[str, list[Spend]] = defaultdict(list)
    for r in await session.scalars(select(Spend).where(Spend.day >= min(since, month_start))):
        held[r.account_id].append(r)
    out, totals = [], defaultdict(lambda: [0.0, 0.0])
    for a in accounts:
        source, base = (
            sources.get(a["id"]),
            {"id": a["id"], "name": a["name"], "provider": a["provider"]},
        )
        item = base | {
            "state": "waiting",
            "message": None,
            "fix": None,
            "updated_at": iso(source and source.fetched_at),
        }
        if a["provider"] == "gcp":
            item |= {"state": "unavailable", "message": spend.GOOGLE}
        elif a["provider"] in ("proxmox", "vsphere"):
            item |= {"state": "unavailable", "message": "No cost data for on-premises."}
        elif a["provider"] not in spend.SUPPORTED:
            item |= {"state": "unavailable", "message": spend.LATER}
        else:
            if a["provider"] == "aws":
                item["aws"] = {"bucket": source.bucket if source else None, "prefix": (source.prefix if source else "") or "",
                               "region": source.region if source else None, "version": _source_version(source)}  # fmt: skip
                if not (source and source.bucket):
                    item |= {
                        "state": "setup",
                        "message": "Spend needs a cost export in your own S3 bucket.",
                        "fix": AWS_SETUP,
                    }
            if item["state"] == "waiting" and source and source.error:
                item |= {
                    "state": "failed",
                    "message": source.error["message"],
                    "fix": source.error.get("fix"),
                }
            elif item["state"] == "waiting" and source and source.fetched_at:
                sums = _sums(held[a["id"]], month_start, since)
                last30, month = sums["total"].get("", [0.0, 0.0])
                item |= {"state": "ok", "currency": source.currency or "USD", "last30": round(last30, 2), "month": round(month, 2),
                         "services": _named(sums["service"]), "environments": _named(sums["environment"])}  # fmt: skip
                item["limit"] = _limit_out(limits.get(a["id"]), source, month)
                totals[item["currency"]][0] += last30
                totals[item["currency"]][1] += month
        if "limit" not in item:  # not read yet, so the limit cannot be checked
            item["limit"] = _limit_out(limits.get(a["id"]), None, 0)
        item["running"] = a["id"] in state.spend_tasks
        out.append(item)
    return {
        "accounts": out,
        "totals": [
            {"currency": c, "last30": round(a, 2), "month": round(m, 2)}
            for c, (a, m) in sorted(totals.items())
        ],
        "since": since,
        "month_start": month_start,
        "running": bool(state.spend_tasks),
        "read_at": iso(now),
    }


def _periods(to: date, period: str, kept_since: date) -> tuple[date, date, date, date] | None:
    """This period and the one before, ending on the newest full day, cut so both hold the same
    days and none from before the first day kept; None when no day of the one before is kept."""
    if period == "week":
        now_from, before_from, before_to = (
            to - timedelta(days=6),
            to - timedelta(days=13),
            to - timedelta(days=7),
        )
    else:  # this month so far against the same days of last month
        now_from = to.replace(day=1)
        before_from = (now_from - timedelta(days=1)).replace(day=1)
        before_to = min(before_from + timedelta(days=to.day - 1), now_from - timedelta(days=1))
    cut = max(before_from, kept_since)
    if cut > before_to:
        return None
    now_from += cut - before_from
    return now_from, min(to, now_from + (before_to - cut)), cut, before_to


def _moves(sums: dict[str, list[float]]) -> list[dict]:
    """The ten biggest moves, up or down. New and Stopped are named, never a percent of zero."""
    rows = []
    for name, (now, before) in sums.items():
        now, before = round(now, 2), round(before, 2)
        if now == before:
            continue
        state = "new" if not before else "stopped" if not now else "up" if now > before else "down"
        rows.append({"name": name, "now": now, "before": before, "change": round(now - before, 2),
                     "state": state})  # fmt: skip
    return sorted(rows, key=lambda x: (-abs(x["change"]), x["name"]))[:10]


@router.get("/spend/change")
async def spend_change(
    request: Request,
    session: Session,
    period: Literal["week", "month"] = "week",
    account: Annotated[str | None, Query(max_length=100)] = None,
) -> dict:
    """What moved the bill: this period against the one before, per service and environment,
    from the days already kept (no billing call). An account whose last read failed is left
    out and says why; amounts in different currencies are never added."""
    state = request.app.state
    try:
        accounts = await state.hub_cloud.accounts()
    except CloudError:
        raise fail(
            503, "hub_down", "OmniKrux's hub is not answering, so the accounts are unknown."
        ) from None
    today = state.clock().date().isoformat()
    sources = {s.account_id: s for s in await session.scalars(select(SpendSource))}
    held: dict[str, list[Spend]] = defaultdict(list)
    # the longest period used is the month so far against the same days of last month, at most 62 days back
    recent = (date.fromisoformat(today) - timedelta(days=70)).isoformat()
    for r in await session.scalars(select(Spend).where(Spend.day >= recent)):
        held[r.account_id].append(r)
    skipped, ready = [], {}
    for a in accounts:
        if a["provider"] not in spend.SUPPORTED or account not in (None, a["id"]):
            continue
        source = sources.get(a["id"])
        days = sorted({r.day for r in held[a["id"]] if r.kind == "total" and r.day < today})
        if source is None or source.error or source.fetched_at is None or not days:
            why = (
                source.error["message"]
                if source and source.error
                else "No spend has been read yet."
            )
            skipped.append({"id": a["id"], "name": a["name"], "message": why})
        else:
            ready[a["id"]] = (source.currency or "USD", days)
    out = {"period": period, "from": None, "to": None, "before_from": None, "before_to": None,
           "kept_since": None, "currencies": [], "skipped": skipped}  # fmt: skip
    if not ready:
        return out
    # the account that is furthest behind ends the period, so none is cut short; but never more
    # than 4 days back, so one account whose billing stopped does not freeze the others (its
    # missing days count as zero and its services show Stopped)
    to = max(
        date.fromisoformat(min(d[-1] for _, d in ready.values())),
        date.fromisoformat(today) - timedelta(days=4),
    )
    kept_since = date.fromisoformat(max(d[0] for _, d in ready.values()))
    out["kept_since"] = kept_since.isoformat()
    span = _periods(to, period, kept_since)
    if span is None:
        return out
    nf, nt, bf, bt = (x.isoformat() for x in span)
    out |= {"from": nf, "to": nt, "before_from": bf, "before_to": bt}
    sums: dict[str, dict[str, dict[str, list[float]]]] = {}
    for account_id, (currency, _) in ready.items():
        by = sums.setdefault(
            currency,
            {k: defaultdict(lambda: [0.0, 0.0]) for k in ("total", "service", "environment")},
        )
        for r in held[account_id]:
            if nf <= r.day <= nt:
                by[r.kind][r.name][0] += r.amount
            elif bf <= r.day <= bt:
                by[r.kind][r.name][1] += r.amount
    envs = {e.id: e for e in await session.scalars(select(Environment))}
    applied = await session.scalars(
        select(History).where(History.kind == "apply", History.result == "done",
                              History.environment_id.in_(envs), History.finished_at >= datetime.combine(span[0], time.min),
                              History.finished_at < datetime.combine(span[1] + timedelta(days=1), time.min))
        .order_by(History.finished_at.desc()).limit(20)
    )  # fmt: skip
    changes = [{"at": iso(utc(h.finished_at)), "who": h.actor,
                "what": f"Applied changes to {envs[h.environment_id].service}/{envs[h.environment_id].name}",
                "link": f"#/infra/canvas/service/{quote(envs[h.environment_id].service, safe='')}/{quote(envs[h.environment_id].name, safe='')}"}
               for h in applied]  # fmt: skip
    for currency, by in sorted(sums.items()):
        now, before = by["total"].get("", [0.0, 0.0])
        out["currencies"].append({
            "currency": currency, "now": round(now, 2), "before": round(before, 2),
            "services": _moves(by["service"]), "environments": _moves(by["environment"]),
            "changes": changes,
        })  # fmt: skip
    return out


@router.post("/spend/refresh", status_code=202)
async def spend_refresh(request: Request) -> dict:
    state = request.app.state
    try:
        accounts = await state.hub_cloud.accounts(fresh=True)
    except CloudError:
        raise fail(
            503, "hub_down", "OmniKrux's hub is not answering, so the accounts are unknown."
        ) from None
    async with state.sessionmaker() as session:
        ready = {s.account_id for s in await session.scalars(select(SpendSource)) if s.bucket}
    started = spend.refresh(
        state, [a for a in accounts if a["provider"] != "aws" or a["id"] in ready]
    )
    return {"started": started}


async def _begin(request: Request, action: str, account_id: str, detail: dict):
    """The open audit record; 503 (nothing changes) without it. Details never hold a secret."""
    try:
        return await request.app.state.audit.begin_app(AppAuditEntry(
            actor_of(request), "infra", action, "account", account_id, detail))  # fmt: skip
    except AuditUnavailable as exc:
        raise fail(503, "audit_unavailable", no_audit_message(exc)) from None


@router.put("/spend/accounts/{account_id}/aws")
async def spend_aws(account_id: str, body: AwsSource, request: Request, session: Session) -> dict:
    """Where this AWS account's cost export is. Saving it reads the export at once."""
    state = request.app.state
    try:
        account = next((a for a in await state.hub_cloud.accounts() if a["id"] == account_id), None)
    except CloudError:
        raise fail(
            503, "hub_down", "OmniKrux's hub is not answering, so the accounts are unknown."
        ) from None
    if account is None or account["provider"] != "aws":
        raise fail(404, "unknown_account", "That is not an AWS login.")
    prefix = body.prefix.strip("/")
    if (
        not _BUCKET.fullmatch(body.bucket)
        or not _PREFIX.fullmatch(prefix)
        or ".." in prefix
        or not _REGION.fullmatch(body.region)
    ):
        raise fail(
            422,
            "invalid_source",
            "Give a bucket name, a folder inside it (optional) and its AWS region, like eu-west-1.",
        )
    async with guard(f"infra-spend:{account_id}"):
        source = await session.get(SpendSource, account_id)
        check(body.version, _source_version(source))
        record = await _begin(
            request, "infra_spend_source_set", account_id, {"bucket": body.bucket}
        )
        source = source or SpendSource(account_id=account_id)
        session.add(source)
        source.bucket, source.prefix, source.region = body.bucket, prefix, body.region
        source.error, source.fetched_at, source.tried_at = (
            None,
            None,
            None,
        )  # what was read is from another place
        await session.execute(delete(Spend).where(Spend.account_id == account_id))
        await session.commit()
    if running := state.spend_tasks.pop(account_id, None):
        running.cancel()  # it reads the old place
    await state.audit.finish(record, "succeeded", None)
    spend.refresh(state, [account])
    return {"saved": True, "version": _source_version(source)}


@router.delete("/spend/accounts/{account_id}/aws")
async def spend_aws_remove(account_id: str, request: Request, session: Session) -> dict:
    """Forgets where the export is and what was read from it. Nothing in the cloud changes."""
    source = await session.get(SpendSource, account_id)
    record = await _begin(
        request, "infra_spend_source_remove", account_id, {"bucket": source and source.bucket}
    )
    if running := request.app.state.spend_tasks.pop(account_id, None):
        running.cancel()
    # only an AWS source has a bucket: another cloud's spend is not removed here
    gone = await session.execute(
        delete(SpendSource).where(
            SpendSource.account_id == account_id, SpendSource.bucket.isnot(None)
        )
    )
    if gone.rowcount:
        await session.execute(delete(Spend).where(Spend.account_id == account_id))
        await session.execute(delete(SpendLimit).where(SpendLimit.account_id == account_id))
    await session.commit()
    await request.app.state.audit.finish(record, "succeeded", None)
    return {"removed": True}


@router.put("/spend/{account_id}/limit")
async def spend_limit_set(account_id: str, body: Limit, request: Request, session: Session) -> dict:
    """The most this account should spend in a month. OmniKrux only tells; it stops nothing."""
    async with guard(f"infra-spend-limit:{account_id}"):
        source = await session.get(SpendSource, account_id)
        if source is None or source.fetched_at is None or source.error:
            raise fail(409, "no_spend_yet", "Wait for the first spend figures.")
        if body.currency.upper() != (source.currency or "USD"):
            raise fail(422, "wrong_currency", f"This account bills in {source.currency or 'USD'}.")
        limit = await session.get(SpendLimit, account_id)
        check(body.version, _limit_version(limit))
        amount = round(body.amount, 2)
        if amount <= 0:
            raise fail(422, "invalid_limit", "The limit must be more than zero.")
        record = await _begin(
            request,
            "infra_spend_limit_set",
            account_id,
            {"amount": amount, "currency": body.currency.upper()},
        )
        limit = limit or SpendLimit(account_id=account_id, told_step=0)
        session.add(limit)
        limit.amount, limit.currency = amount, body.currency.upper()
        limit.told_step = 0  # a new limit starts its steps again
        limit.set_by, limit.set_at = actor_of(request), request.app.state.clock()
        await session.commit()
    await request.app.state.audit.finish(record, "succeeded", None)
    return {"saved": True, "version": _limit_version(limit)}


@router.delete("/spend/{account_id}/limit")
async def spend_limit_remove(account_id: str, request: Request, session: Session) -> dict:
    async with guard(f"infra-spend-limit:{account_id}"):
        record = await _begin(request, "infra_spend_limit_remove", account_id, {})
        await session.execute(delete(SpendLimit).where(SpendLimit.account_id == account_id))
        await session.commit()
    await request.app.state.audit.finish(record, "succeeded", None)
    return {"removed": True}
