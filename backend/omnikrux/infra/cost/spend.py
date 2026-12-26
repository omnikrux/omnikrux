"""What the clouds really billed, read from their own free billing data: Azure Cost Management
queries, Oracle's Usage API and the user's own AWS cost export in S3. Never a call that charges
(no Cost Explorer, no BigQuery). Each reader answers `(rows, currency)`, a row being
`(day, kind, name, amount)` with kind total, service or environment."""

import asyncio
import csv
import gzip
import io
import json
import logging
import re
from collections import defaultdict
from datetime import date, datetime, timedelta
from urllib.parse import quote

from sqlalchemy import delete, or_, select

from omnikrux.cloud.endpoints import same_origin
from omnikrux.cloud.http import CloudError
from omnikrux.infra import rules
from omnikrux.infra.models import Spend, SpendLimit, SpendSource, utc
from omnikrux.stamp import guard

DAYS = 30  # what one read asks the cloud for
KEEP_DAYS = 400  # what is kept: the days read again are replaced, older ones stay
SYNC_EVERY = timedelta(hours=24)
RETRY_EVERY = timedelta(hours=1)
UNTAGGED = "Untagged"
SUPPORTED = ("azure", "oci", "aws")
GOOGLE = (
    "Google Cloud spend needs a BigQuery billing export, and reading it can cost money, "
    "so OmniKrux does not read it."
)
LATER = "Spend for this cloud comes with a later release."
MAX_EXPORT_TEXT = 3_000_000_000
MAX_EXPORT_BYTES = 300 * 1024 * 1024
# shortcut: Azure and Oracle group by the tag keys "service" and "environment" only (one key per
# query); AWS reads every tag the landing knows. Upgrade when users tag with app= or env=.
SERVICE_KEY, ENV_KEY = "service", "environment"

log = logging.getLogger(__name__)
Rows = dict[tuple[str, str, str], float]


def window(now: datetime) -> tuple[date, date]:
    today = now.date()
    return today - timedelta(days=DAYS), today


def _add(rows: Rows, day: str, kind: str, name: str | None, amount: float) -> None:
    label = "" if kind == "total" else (name or "").strip().lower() or UNTAGGED
    rows[day, kind, label] += amount


def _one_currency(seen: set[str]) -> str | None:
    if len(seen) > 1:
        raise CloudError("This account bills in more than one currency, which Spend cannot add.")
    return next(iter(seen), None)


async def azure(ctx, source, start: date, end: date):
    """Cost Management Query API (free) of each enabled subscription, one query per view."""
    from omnikrux.infra.providers.azure import _listed, _send

    arm = ctx.endpoints.url("azure_arm")
    subs = await _listed(ctx, f"{arm}/subscriptions?api-version=2022-12-01", "list subscriptions")
    rows: Rows = defaultdict(float)
    currencies: set[str] = set()
    for sub in (s["subscriptionId"] for s in subs if s.get("state") not in ("Disabled", "Deleted")):
        for kind, key in (("total", None), ("service", SERVICE_KEY), ("environment", ENV_KEY)):
            dataset = {
                "granularity": "Daily",
                "aggregation": {"totalCost": {"name": "Cost", "function": "Sum"}},
            }
            if key:
                dataset["grouping"] = [{"type": "TagKey", "name": key}]
            body = {"type": "ActualCost", "timeframe": "Custom", "dataset": dataset,
                    "timePeriod": {"from": f"{start}T00:00:00Z", "to": f"{end}T23:59:59Z"}}  # fmt: skip
            url = f"{arm}/subscriptions/{sub}/providers/Microsoft.CostManagement/query?api-version=2023-11-01"
            while url:
                page = await _send(ctx, "POST", url, "read the costs", json_body=body)
                props = page.get("properties") or {}
                names = [str(c.get("name", "")).lower() for c in props.get("columns") or []]
                for values in props.get("rows") or []:
                    row = dict(zip(names, values, strict=False))
                    day = str(row["usagedate"])
                    day = f"{day[:4]}-{day[4:6]}-{day[6:8]}"
                    tag = row.get("tagvalue")
                    if tag is None and row.get("tag"):  # older answers say "service:shop"
                        tag = str(row["tag"]).partition(":")[2]
                    _add(rows, day, kind, tag, float(row["cost"]))
                    currencies.add(row.get("currency") or "USD")
                nxt = props.get("nextLink")
                url = nxt if isinstance(nxt, str) and same_origin(nxt, arm) else None
    return rows, _one_currency(currencies)


async def oci(ctx, source, start: date, end: date):
    """Usage API (free) of the tenancy, from its home region."""
    from omnikrux.infra.providers.oci import _page

    creds = await ctx.creds()
    # shortcut: the first region of the login is taken as the home region the Usage API needs
    base = f"{ctx.endpoints.url('oci_usage', creds['regions'][0])}/20200107/usage"
    rows: Rows = defaultdict(float)
    currencies: set[str] = set()
    for kind, key in (("total", None), ("service", SERVICE_KEY), ("environment", ENV_KEY)):
        body = {"tenantId": creds["tenancy"], "granularity": "DAILY", "queryType": "COST",
                "timeUsageStarted": f"{start}T00:00:00Z",
                "timeUsageEnded": f"{end + timedelta(days=1)}T00:00:00Z"}  # fmt: skip
        if key:
            body["groupByTag"] = [{"key": key}]
        token = None
        while True:
            url = base + (f"?page={quote(token)}" if token else "")
            page, token = await _page(ctx, "POST", url, "read the costs", json.dumps(body).encode())
            for item in page.get("items") or []:
                tag = next(
                    (t.get("value") for t in item.get("tags") or [] if t.get("key") == key), None
                )
                _add(
                    rows,
                    str(item["timeUsageStarted"])[:10],
                    kind,
                    tag,
                    float(item.get("computedAmount") or 0),
                )
                currencies.add(item.get("currency") or "USD")
            if not token:
                break
    return rows, _one_currency(currencies)


_PERIOD = re.compile(r"BILLING_PERIOD=(\d{4}-\d{2})|/(\d{4})(\d{2})01-\d{8}/")


def _period(key: str) -> str | None:
    found = _PERIOD.search(key)
    return found and (found[1] or f"{found[2]}-{found[3]}")


def _tags_of(row: dict) -> dict[str, str]:
    """The user tags of one export line: a column each, or one JSON column (CUR 2.0)."""
    tags = {}
    for column, value in row.items():
        low = (column or "").lower()
        for lead in ("resource_tags_user_", "resourcetags/user:"):
            if low.startswith(lead) and value:
                tags[low[len(lead) :]] = value
        if low == "resource_tags" and value:
            try:
                for k, v in json.loads(value).items():
                    tags[k.lower().removeprefix("user_").removeprefix("user:")] = str(v)
            except (ValueError, AttributeError):
                pass
    return tags


def _read_export(
    data: bytes, gz: bool, start: date, end: date, rows: Rows, currencies: set
) -> None:
    text = io.TextIOWrapper(
        gzip.GzipFile(fileobj=io.BytesIO(data)) if gz else io.BytesIO(data), encoding="utf-8"
    )
    seen = 0
    for line in csv.DictReader(text):
        seen += sum(map(len, line.values()))
        if seen > MAX_EXPORT_TEXT:  # a gzip file can hold ten times its size
            raise CloudError("The cost export is larger than OmniKrux reads once unpacked.")
        low = {k.lower(): v for k, v in line.items() if k}
        when = low.get("line_item_usage_start_date") or low.get("lineitem/usagestartdate") or ""
        cost = low.get("line_item_unblended_cost") or low.get("lineitem/unblendedcost")
        if not when or cost in (None, ""):
            continue
        if not start <= date.fromisoformat(when[:10]) <= end:
            continue
        currencies.add(
            low.get("line_item_currency_code") or low.get("lineitem/currencycode") or "USD"
        )
        tags = _tags_of(line)
        for kind, keys in (
            ("total", ()),
            ("service", rules.SERVICE_TAGS),
            ("environment", rules.ENV_TAGS),
        ):
            _add(rows, when[:10], kind, rules.tag(tags, keys) if keys else None, float(cost))


async def aws(ctx, source, start: date, end: date):
    """The cost export (CSV, gzip) the user keeps in their own S3 bucket. Never Cost Explorer."""
    from omnikrux.infra.providers.aws import _call, _keys

    if not source.bucket:
        raise CloudError("Say which S3 bucket holds the cost export.")
    _, keys = await _keys(ctx)
    wanted = {(start + timedelta(days=i)).strftime("%Y-%m") for i in range((end - start).days + 1)}
    listed, token = [], None
    while True:
        asked = {"Bucket": source.bucket, "Prefix": source.prefix or ""} | (
            {"ContinuationToken": token} if token else {}
        )
        page = await _call(
            ctx, keys, "s3", "list_objects_v2", source.region, "list the cost export", **asked
        )
        listed += [o for o in page.get("Contents") or [] if _period(o["Key"]) in wanted]
        token = page.get("NextContinuationToken")
        if not token:
            break
    # an export that keeps every version in its own folder: only the newest one of a month counts
    folders: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for o in listed:
        if o["Key"].endswith((".csv", ".csv.gz")):
            folders[_period(o["Key"]), o["Key"].rpartition("/")[0]].append(o)
    newest: dict[str, list[dict]] = {}
    for (period, _), files in folders.items():
        if period not in newest or max(f["LastModified"] for f in files) > max(
            f["LastModified"] for f in newest[period]
        ):
            newest[period] = files
    files = [f for fs in newest.values() for f in fs]
    if not files:
        raise CloudError(
            "No CSV cost export files were found for this month under that prefix. Make the export as CSV with gzip."
        )
    if sum(f.get("Size", 0) for f in files) > MAX_EXPORT_BYTES:
        raise CloudError("The cost export is larger than OmniKrux reads (300 MB).")
    rows: Rows = defaultdict(float)
    currencies: set[str] = set()
    for f in files:
        got = await _call(
            ctx,
            keys,
            "s3",
            "get_object",
            source.region,
            "read the cost export",
            Bucket=source.bucket,
            Key=f["Key"],
        )
        data = await asyncio.to_thread(got["Body"].read)
        await asyncio.to_thread(
            _read_export, data, f["Key"].endswith(".gz"), start, end, rows, currencies
        )
    return rows, _one_currency(currencies)


READERS = {"azure": azure, "oci": oci, "aws": aws}


async def sync(state, account: dict) -> None:
    """Reads one account's billing data and keeps it; a failure keeps no numbers, only its reason."""
    from omnikrux.infra.sync import failure

    now = state.clock()
    start, end = window(now)
    async with state.sessionmaker() as session:
        source = await session.get(SpendSource, account["id"]) or SpendSource(
            account_id=account["id"]
        )
        session.add(source)
        source.tried_at = now
        recount = False
        try:
            rows, currency = await asyncio.wait_for(
                READERS[account["provider"]](state.syncer.ctx(account), source, start, end), 600
            )
        except CloudError as exc:
            source.error = failure(exc, account["provider"])
            # for AWS the person typed the name, so say what to check
            if exc.code == "NoSuchBucket":
                source.error["message"] = "That bucket was not found."
                source.error["fix"] = "Check the bucket name and region."
        except TimeoutError:
            source.error = failure(None, account["provider"])
        except Exception as exc:  # noqa: BLE001 (a bad answer must not stop the loop)
            log.error("Reading spend of %s failed: %s", account["id"], type(exc).__name__)
            source.error = {
                "code": "unreadable",
                "message": "OmniKrux couldn't read this cloud's billing data.",
                "fix": "Try Refresh in a few minutes.",
            }
        else:
            # a new currency makes every kept day foreign: start the account's days again
            recount = source.currency not in (None, currency)
            source.error, source.fetched_at, source.currency = None, now, currency
            rows = {k: v for k, v in rows.items() if start.isoformat() <= k[0] <= end.isoformat()}
        if source.error:
            source.fetched_at = None  # a failed source shows its reason, never an old date
        if source.error is None:
            # only the days just read are replaced; a failed read keeps what was there (the
            # comparison leaves such an account out, the Spend page shows only its reason)
            await session.execute(
                delete(Spend).where(
                    Spend.account_id == account["id"],
                    or_(
                        recount,
                        Spend.day >= start.isoformat(),
                        Spend.day < (end - timedelta(days=KEEP_DAYS)).isoformat(),
                    ),
                )
            )
            session.add_all(
                Spend(account_id=account["id"], day=d, kind=k, name=n, amount=round(a, 4))
                for (d, k, n), a in rows.items()
            )
        await session.commit()


SPEND_LINK = "/#/infra/spend"
NOTICES = {
    80: ("A cloud account reached 80% of its spending limit for this month", "warning"),
    100: ("A cloud account is over its spending limit for this month", "warning"),
}


def use(limit: SpendLimit, source: SpendSource | None, month: float) -> tuple[float | None, str]:
    """How much of the limit this month used (percent) and what that means: ok, near, over,
    unknown (spend not read, so nothing can be said) or currency_changed (the bill changed
    currency, so the limit must be set again)."""
    if source is None or source.error or source.fetched_at is None:
        return None, "unknown"
    if (source.currency or "USD") != limit.currency:
        return None, "currency_changed"
    percent = round(month / limit.amount * 100, 1)  # the state follows the number shown
    return percent, "over" if percent >= 100 else "near" if percent >= 80 else "ok"


def month_total(rows: list[Spend], month_start: str) -> float:
    return sum(r.amount for r in rows if r.kind == "total" and r.day >= month_start)


async def tell_limits(state, now: datetime) -> None:
    """One notice at 80% and one at 100% of an account's limit each month. The step is kept only
    when the hub took the notice, so a hub that was away is asked again on the next turn. A notice
    holds no account name and no amount: it goes to everybody with a role in Cloud."""
    month_start, month = now.date().replace(day=1).isoformat(), now.strftime("%Y-%m")
    async with state.sessionmaker() as session:
        ids = list(await session.scalars(select(SpendLimit.account_id)))
    for account_id in ids:
        async with guard(f"infra-spend-limit:{account_id}"), state.sessionmaker() as session:
            limit = await session.get(SpendLimit, account_id)
            if limit is None:
                continue
            source = await session.get(SpendSource, account_id)
            rows = list(
                await session.scalars(
                    select(Spend).where(Spend.account_id == account_id, Spend.day >= month_start)
                )
            )
            percent, status = use(limit, source, month_total(rows, month_start))
            if percent is None:
                continue
            step = 100 if status == "over" else 80 if status == "near" else 0
            told = limit.told_step if limit.told_month == month else 0
            step = max(step, told)  # spend that dips and rises again tells nothing twice
            if step > told:
                title, level = NOTICES[step]
                if not await state.hub_cloud.notify(title, SPEND_LINK, level=level):
                    continue
            if (limit.told_month, limit.told_step) != (month, step):
                limit.told_month, limit.told_step = month, step
                await session.commit()


def refresh(state, accounts: list[dict]) -> list[str]:
    """Starts a read of each account not being read already."""
    started = []
    for account in accounts:
        if account["provider"] in SUPPORTED and account["id"] not in state.spend_tasks:
            task = asyncio.create_task(sync(state, account))
            state.spend_tasks[account["id"]] = task
            task.add_done_callback(
                lambda t, i=account["id"]: (
                    state.spend_tasks.get(i) is t and state.spend_tasks.pop(i)
                )
            )
            started.append(account["id"])
    return started


async def loop(state) -> None:
    """Once a day for each account (an hour after a failure); an AWS account waits for its bucket."""
    while True:
        try:
            now = state.clock()
            accounts = await state.hub_cloud.accounts(fresh=True)
            async with state.sessionmaker() as session:
                sources = {s.account_id: s for s in await session.scalars(select(SpendSource))}
            due = []
            for a in accounts:
                s = sources.get(a["id"])
                if a["provider"] == "aws" and not (s and s.bucket):
                    continue
                gap = RETRY_EVERY if s and s.error else SYNC_EVERY
                if s is None or s.tried_at is None or now - utc(s.tried_at) >= gap:
                    due.append(a)
            refresh(state, due)
            await tell_limits(state, now)
        except CloudError:
            pass  # the hub is away; the page says so
        except Exception:
            log.exception("The spend loop failed; trying again later")
        await asyncio.sleep(600)
