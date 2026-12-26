"""Tokens per person, provider and month, and the optional admin cap (spec D11).

Reported tokens are counted as they are; with none reported the count is characters/4, rounded
up, and marked estimated. An estimate counts toward the cap. No cap never stops anything; a cap
warns at 80% and stops at 100%."""

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.ext.asyncio import AsyncSession

from omnikrux.assistant.models import Provider, ProviderModel, Usage

WARN_AT = 0.8


def month_of(moment: datetime) -> str:
    return f"{moment.year:04d}-{moment.month:02d}"


def estimate(*texts: str | int) -> int:
    """Tokens guessed from characters; a number is a character count already."""
    return -(-sum(t if isinstance(t, int) else len(t) for t in texts) // 4)


def cost_micros(model: ProviderModel | None, tokens: int, out: int) -> int | None:
    """Millionths of a dollar for `tokens`, `out` of them written by the model, at the model's
    price now (a price per million tokens is millionths of a dollar per token); None: no price."""
    if model is None or model.price_in is None or model.price_out is None:
        return None
    out = min(out, tokens)
    return round((tokens - out) * model.price_in + out * model.price_out)


async def record(
    session: AsyncSession,
    provider_id: str,
    person: str,
    month: str,
    tokens: int,
    *,
    guessed: bool,
    model_id: str,
    out: int,
) -> None:
    """Add one turn's tokens and their cost in one statement, so two turns at once both count
    (the caller commits). The price is the one at this turn: a change later counts from then."""
    cost = cost_micros(await session.get(ProviderModel, (provider_id, model_id)), tokens, out)
    row = {"provider_id": provider_id, "person": person, "month": month, "tokens": tokens,
           "estimated": tokens if guessed else 0, "cost_micros": cost or 0,
           "unpriced_tokens": tokens if cost is None else 0}  # fmt: skip
    add = insert(Usage).values(**row)
    await session.execute(add.on_conflict_do_update(
        index_elements=["provider_id", "person", "month"],
        set_={"tokens": Usage.tokens + add.excluded.tokens,
              "estimated": Usage.estimated + add.excluded.estimated,
              "cost_micros": Usage.cost_micros + add.excluded.cost_micros,
              "unpriced_tokens": Usage.unpriced_tokens + add.excluded.unpriced_tokens},
    ))  # fmt: skip


async def used(session: AsyncSession, provider: Provider, person: str, month: str) -> int:
    """What counts against the cap: everyone's, or this person's."""
    query = select(func.coalesce(func.sum(Usage.tokens), 0)).where(
        Usage.provider_id == provider.id, Usage.month == month
    )
    if provider.cap_per == "person":
        query = query.where(Usage.person == person)
    return int((await session.execute(query)).scalar_one())


def level(provider: Provider, spent: int) -> str:
    """ok, warn or stop."""
    cap = provider.cap_tokens
    if not cap:
        return "ok"
    return "stop" if spent >= cap else "warn" if spent >= cap * WARN_AT else "ok"


async def standing(session: AsyncSession, provider: Provider, person: str, month: str) -> dict:
    spent = await used(session, provider, person, month)
    return {"used": spent, "cap": provider.cap_tokens, "level": level(provider, spent)}
