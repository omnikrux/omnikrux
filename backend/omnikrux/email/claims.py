"""I have this (E18): one name on a conversation of a shared mailbox. Held only here: nothing
changes on the mail server and nothing is sent."""

from datetime import datetime

from sqlalchemy import delete, select, tuple_, update
from sqlalchemy.exc import IntegrityError

from omnikrux.email.models import ClaimRow, utc


def sharing(account: dict) -> list[str]:
    """The people who may use the mailbox, when more than one can; else none. An older hub does
    not say, which reads as not shared."""
    people = account.get("people") or []
    return people if len(people) > 1 else []


def shown(row: ClaimRow | None, account: dict, me: str) -> dict | None:
    """What a list or thread carries: gone when the mailbox is not shared or the person lost it."""
    people = sharing(account)
    if row is None or row.person_id not in people:
        return None
    return {
        "person_id": row.person_id,
        "name": row.name,
        "at": utc(row.at).isoformat(),
        "mine": row.person_id == me,
    }


async def of_threads(session, keys: set[tuple[str, str]]) -> dict[tuple[str, str], ClaimRow]:
    if not keys:
        return {}
    rows = await session.scalars(
        select(ClaimRow).where(tuple_(ClaimRow.account_id, ClaimRow.thread_id).in_(keys))
    )
    return {(r.account_id, r.thread_id): r for r in rows}


async def take(
    session, account_id: str, thread_id: str, me: str, name: str, at: datetime, instead_of
) -> bool:
    """One atomic step: a free conversation, or the one `instead_of` names, becomes `me`'s.
    False when somebody else got there first (nothing is overwritten)."""
    key = (ClaimRow.account_id == account_id) & (ClaimRow.thread_id == thread_id)
    if instead_of is not None:
        done = await session.execute(
            update(ClaimRow)
            .where(key, ClaimRow.person_id == instead_of)
            .values(person_id=me, name=name, at=at)
        )
        return done.rowcount == 1
    try:
        async with session.begin_nested():
            session.add(
                ClaimRow(account_id=account_id, thread_id=thread_id, person_id=me, name=name, at=at)
            )
            await session.flush()
    except IntegrityError:
        return False
    return True


async def give_back(session, account_id: str, thread_id: str, me: str) -> None:
    await session.execute(
        delete(ClaimRow).where(
            ClaimRow.account_id == account_id,
            ClaimRow.thread_id == thread_id,
            ClaimRow.person_id == me,
        )
    )
