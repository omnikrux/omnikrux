"""Monthly estimates from each cloud's list prices, kept for a day. For display only: nothing that
plans or applies waits on this."""

import asyncio
from datetime import datetime, timedelta

from sqlalchemy import select

from omnikrux.cloud.http import CloudError
from omnikrux.infra.cost import fetch
from omnikrux.infra.cost.needs import needs, region
from omnikrux.infra.models import Price, utc

KEPT = timedelta(days=1)
GCP_BILLING = "https://console.cloud.google.com/apis/library/cloudbilling.googleapis.com"
_PUBLIC = ("azure", "oci")  # their lists need no login
_UNITS = {"s3": "GB-month", "blob": "GB-month", "gcs": "GiB-month", "B91628": "GB-month"}


def why(provider: str, exc: Exception) -> tuple[str, str | None]:
    """The reason in plain words, and a link where there is one to follow."""
    if isinstance(exc, CloudError):
        if exc.code == "SERVICE_DISABLED":
            return "the Cloud Billing API is not enabled for this project", GCP_BILLING
        if exc.status == 403 or (exc.code or "").startswith("AccessDenied"):
            if provider == "aws":
                return "the AWS login needs pricing:GetProducts", None
            if provider == "digitalocean":
                return "the DigitalOcean token needs droplet:read", None
            return "the login may not read the price list", None
    return "the price list could not be reached", None


async def _prices(
    state, accounts: dict, provider: str, where: str, account_id: str, keys: set[str]
) -> tuple[dict[str, tuple[float | None, datetime]], tuple[str, str | None] | None]:
    """Each key's cached price and its date, reading the stale ones again; and why that failed."""
    # two pages asking at once read the list once
    async with state.price_locks[provider, where], state.sessionmaker() as session:
        rows = await session.scalars(
            select(Price).where(
                Price.provider == provider, Price.region == where, Price.sku.in_(keys)
            )
        )
        kept = {r.sku: (r.price, utc(r.fetched_at)) for r in rows}
        now = state.clock()
        stale = sorted(k for k in keys if k not in kept or now - kept[k][1] >= KEPT)
        if not stale:
            return kept, None
        account = accounts.get(account_id)
        if account is None:
            if provider not in _PUBLIC:
                return kept, ("the cloud login is gone", None)
            account = {"id": account_id, "provider": provider}
        try:
            read = await fetch.read(provider, state.syncer.ctx(account), where, stale)
        except (CloudError, TimeoutError, LookupError, TypeError, ValueError) as exc:
            return kept, why(provider, exc)
        for key, price in read.items():
            await session.merge(
                Price(provider=provider, region=where, sku=key, price=price, fetched_at=now)
            )
            kept[key] = (price, now)
        await session.commit()
        return kept, None


def line(key: str, monthly=None, reason=None, usage=False, **more) -> dict:
    return {
        "address": key,
        "monthly_usd": monthly,
        "reason": reason,
        "usage_based": usage,
        "unit": None,
        "note": None,
        "link": None,
    } | more


async def estimate(state, accounts: dict, definitions: list[dict]) -> tuple[list[dict], list]:
    """One line for each definition, `{address, monthly_usd | None, reason, usage_based, ...}`,
    and the dates of the prices used. `accounts` maps an id to the hub's login."""
    wanted = [(d, needs(d)) for d in definitions]
    groups: dict[tuple[str, str], tuple[str, set[str]]] = {}
    for d, n in wanted:
        keys = {k for k, _ in n.items} | ({n.unit} if n.unit else set())
        if keys:
            group = (d["provider"], region(d))
            groups.setdefault(group, (d["account_id"], set()))[1].update(keys)
    answers = await asyncio.gather(
        *(_prices(state, accounts, *group, *asked) for group, asked in groups.items())
    )
    prices = dict(zip(groups, answers, strict=True))
    lines, dates = [], []
    for d, n in wanted:
        kept, failed = prices.get((d["provider"], region(d)), ({}, None))
        key = d["key"]
        if n.reason:
            lines.append(line(key, reason=n.reason))
            continue
        total, missing = 0.0, False
        for sku, units in n.items:
            price, at = kept.get(sku, (None, None))
            if price is None:
                missing = True
            else:
                total += price * units
                dates.append(at)
        if missing:
            said, link = failed or ("not in the price list", None)
            lines.append(line(key, reason=said, link=link))
            continue
        unit, at = kept.get(n.unit, (None, None)) if n.unit else (None, None)
        if unit is not None:
            unit = f"${unit:.4f}".rstrip("0") + f" per {_UNITS[n.unit]}"
            dates.append(at)
        # nothing but usage has no monthly number of its own
        monthly = None if n.usage and not n.items else total
        lines.append(line(key, monthly, usage=n.usage, unit=unit, note=n.note))
    return lines, dates
