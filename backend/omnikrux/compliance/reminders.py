"""Reminders through the hub's notices (bell and default channel): once when a policy waits for
a person or their task is past due, then weekly while it stays open. Also the message an owner
gets when someone asks for a request from them."""

import asyncio
import logging
from datetime import timedelta
from typing import Any

from sqlalchemy import select

from omnikrux.compliance import isms, scan
from omnikrux.compliance.models import Ack, Reminder, Task, utc

log = logging.getLogger(__name__)
REPEAT = timedelta(days=7)
UNNAMED = "someone not signed in yet"
NOOWNER = "no owner"
WHAT = {"policy": "a policy to accept", "task": "a task past due", "review": "a review past due"}


async def waiting(state: Any) -> dict[tuple[str, str], str] | None:
    """What is open: (person, item) to the person's name. None: the hub can't be read, so
    nothing is known."""
    facts = await state.read_facts(state)
    counted = isms.counted(facts)
    if counted is None:
        return None
    people, _ = counted
    users = {p["id"]: p for p in facts["access"]["people"]}
    today = state.clock().date()
    async with state.sessionmaker() as session:
        docs, _ = await isms.all_policies(session)
        versions = await isms.published(session)
        acks = {(a.item, a.version, a.person_id) for a in await session.scalars(select(Ack))}
        late = await session.scalars(select(Task).where(Task.done_at.is_(None), Task.due < today))
        owners = [(t.id, t.owner.strip(), t.owner_id) for t in late if (t.owner or "").strip()]
        reviews = await isms.late_reviews(session, today)
    wanted = [
        v for i, v in versions.items() if i in docs and i != isms.DESCRIPTION.id
    ]  # fmt: skip
    out = {
        (person, f"policy:{v.policy_id}:{v.version}"): users.get(person, {}).get("name") or UNNAMED
        for person in people
        for v in wanted
        if (v.policy_id, v.version, person) not in acks
    }
    # shortcut: a task's owner is free text, matched to a person by name or email.
    by_name = {
        n.casefold(): u["id"] for u in users.values() for n in (u.get("name"), u.get("email")) if n
    }
    for task, owner, owner_id in owners:
        person = owner_id or by_name.get(owner.casefold())
        name = (users.get(person, {}).get("name") if person else None) or owner
        out[person or f"owner:{owner.casefold()}", f"task:{task}"] = name
    for r in reviews:  # one line in the shared notice, whoever the owner is
        person = r.owner_id or by_name.get((r.owner or "").strip().casefold())
        name = (users.get(person, {}).get("name") if person else None) or (r.owner or "").strip()
        out[person or (f"owner:{name.casefold()}" if name else "no-owner"), r.key] = name or NOOWNER
    return out


def _what(items: set[str]) -> str:
    kinds = [
        k for k in WHAT if any(i.startswith(k) for i in items)
    ]  # "review-..." starts with review
    parts = [WHAT[k] for k in kinds]
    return ", ".join(parts[:-1]) + " or " + parts[-1] if len(parts) > 1 else parts[0]


def _title(names: list[str], items: set[str]) -> str:
    what = _what(items)
    orphans = names.count(NOOWNER)
    names = [n for n in names if n != NOOWNER]
    if not names:
        return f"Reminder: {what} has no owner"
    one = len(names) == 1
    who = "1 person has" if one else f"{len(names)} people have"
    named = sorted(n for n in names if n != UNNAMED)
    shown = ", ".join(named[:3])
    more = len(names) - len(named[:3])
    if shown and more:
        shown += f" and {more} more"
    title = f"Reminder: {who} {what}"
    title = f"{title}: {shown}" if shown else title
    return (title + " (and some with no owner)" if orphans else title)[:200]


async def remind(state: Any) -> None:
    """One notice naming everyone due now: the hub can't write to one person alone. A person is
    due when something of theirs is new or a week has passed; the notice then covers all of it.
    shortcut: one shared notice; send each person their own once the hub can address them."""
    open_now = await waiting(state)
    if open_now is None:
        return
    now = state.clock()
    async with state.sessionmaker() as session:
        sent = {r.key: utc(r.sent_at) for r in await session.scalars(select(Reminder))}
    keys = {f"{person} {item}": person for person, item in open_now}
    due = {p for k, p in keys.items() if k not in sent or now - sent[k] >= REPEAT}
    names = {person: name for (person, _), name in open_now.items() if person in due}
    if due and not await scan.notify(
        state,
        _title(list(names.values()), {i for p, i in open_now if p in due}),
        "/#/compliance/mine",
        "info",
    ):
        return  # not marked as sent: the next hour tries again
    async with state.writing, state.sessionmaker() as session:
        for row in await session.scalars(select(Reminder)):
            if row.key not in keys:  # done
                await session.delete(row)
        for key, person in keys.items():
            if person in due:
                await session.merge(Reminder(key=key, sent_at=now))
        await session.commit()


async def hourly(state: Any) -> None:
    while True:
        try:
            await remind(state)
        except Exception as exc:  # noqa: BLE001 (the next hour tries again)
            log.warning("The compliance reminders failed (%s: %s)", type(exc).__name__, exc)
        await asyncio.sleep(scan.LOOK_EVERY_SECONDS)
