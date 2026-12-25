"""Time off with approval: whose record a signed-in person has, who answers their requests, and
what each person may see of someone else's days.

Others see only that a person is away, and only once the days are approved. The kind, note, reason
and state go to the person, their approver and Calendar admins, on every route here. None of them
goes into an audit record. Nobody answers their own request, not with a token either."""

import asyncio
from datetime import UTC, date, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from omnikrux import team
from omnikrux.appkit import HubAnswered, HubUnreachable
from omnikrux.calendar.audit import run_audited
from omnikrux.calendar.evidence import gaps
from omnikrux.calendar.models import Person, Pto, Setting, Shift, utc
from omnikrux.calendar.web import Session, fail, new_id
from omnikrux.calendar.zones import get_zone, local_to_utc
from omnikrux.security.identity import SATISFIES, Identity, can, identity_of, require
from omnikrux.stamp import check, guard, stamp

router = APIRouter()
MAX_DAYS = 366
ANSWER_STAYS = timedelta(days=7)  # how long an answer shows on the person's Today
# Names and accounts are unique, so the check and the save run one request at a time (one process
# serves Calendar). Taken inside `guard("pto")`, never the other way round.
NAMES = asyncio.Lock()


# ---- who may do what


def approver_of(p: Person) -> str | None:
    """The one approver set for them; never the person themselves."""
    return p.approver_id if p.approver_id != p.account_id else None


def is_own(who: Identity, p: Person | None) -> bool:
    return p is not None and p.account_id == who.person


def may_decide(who: Identity, p: Person | None) -> bool:
    if is_own(who, p):
        return False
    return can(who, "calendar", "admin") or (p is not None and approver_of(p) == who.person)


def sees(who: Identity, p: Person | None) -> bool:
    return is_own(who, p) or may_decide(who, p)


def writer(request: Request) -> Identity:
    """Viewer is enough for a person's own days and for an approver. A token made read-only
    stays read-only."""
    who = identity_of(request)
    return require(request, "calendar", "operator") if who.kind != "user" else who


async def roles(hub, ids: list[str], standing: bool = True) -> dict[str, set[str]]:
    """What each account may do in Calendar, signed in lately or not (`standing`); 503 when the
    hub can't say."""
    held: dict[str, set[str]] = {}
    try:
        for n in range(0, len(ids), 1000):  # the hub's limit for one call
            sent = {"refs": [], "ids": ids[n : n + 1000], "standing": standing}
            by_id = (await hub.call("POST", "/internal/people/check", sent))["by_id"]
            for i, grants in by_id.items():
                held[i] = set().union(*(SATISFIES[g["role"]] for g in grants or ()))
    except (HubUnreachable, HubAnswered, KeyError, TypeError) as exc:
        message = "OmniKrux couldn't check who can approve days off. Nothing was saved. Try again."
        raise fail(503, "people_unknown", message) from exc
    return held


async def state_of_new(hub, p: Person) -> str:
    """`requested`, or `approved` at once when nobody but the person could answer."""
    everyone = await team.people(hub)
    held = await roles(hub, [a["id"] for a in everyone])
    own = held.pop(p.account_id, set())
    if "admin" in own and not approver_of(p):
        # every install has an emergency account, so for the only admin it is no second person
        # unless it is set as their approver
        for a in everyone:
            if a.get("kind") == "break_glass":
                held.pop(a["id"], None)
    answers = any("admin" in r for r in held.values()) or "viewer" in held.get(
        approver_of(p) or "", ()
    )
    return "requested" if answers else "approved"


# ---- whose record


async def record_of(session: AsyncSession, account_id: str) -> Person | None:
    return await session.scalar(select(Person).where(Person.account_id == account_id))


async def my_record(request: Request, session: AsyncSession) -> Person | None:
    """The caller's record in the on-call list. The old "Me" record is joined to them here, only
    while the hub knows exactly one account. The first time there are more, the mark is dropped
    for good, so it never passes to whoever is left later. Every other record without an account
    is a Calendar admin's to join: its name and mail are typed by any Operator, so they prove
    nothing. A read goes on when the hub can't answer."""
    who = identity_of(request)
    found = await record_of(session, who.person)
    if found or who.kind != "user":
        return found
    async with NAMES:
        if found := await record_of(session, who.person):
            return found
        mark = await old_me(session)
        if mark is None:
            return None
        try:
            alone = [a["id"] for a in await team.people(request.app.state.hub)] == [who.person]
            await _join(request, session, mark, who.person if alone else None)
        except HTTPException:  # the hub can't say who is in the team, or can't keep the record
            return None
        return mark if alone else None


async def old_me(session: AsyncSession) -> Person | None:
    return await session.scalar(
        select(Person).where(Person.is_me, Person.account_id.is_(None)).limit(1)
    )


async def _join(request: Request, session: AsyncSession, p: Person, account: str | None) -> None:
    async def work() -> None:
        p.account_id, p.is_me = account, False

    details = {"account": "joined" if account else "old Me mark dropped"}
    await run_audited(request, session, "calendar_person_change", "person", p.name, details, work)


async def new_record(request: Request, session: AsyncSession) -> Person:
    """A record for the caller's account, not saved yet, with the name the hub has for it."""
    who = identity_of(request)
    everyone = await team.people(request.app.state.hub)
    account = next((a for a in everyone if a["id"] == who.person), None)
    if account is None:
        raise fail(403, "no_account", "Your account is no longer in OmniKrux.")
    if await old_me(session):  # theirs or not is settled when a person opens the page
        raise fail(409, "open_first", "Open People and PTO in Calendar once, then ask again.")
    base = name = team.shown(account["name"], account["email"])[:76]
    taken = {p.name.casefold(): p.account_id for p in await session.scalars(select(Person))}
    if name.casefold() in taken and not taken[name.casefold()]:
        raise fail(
            409,
            "name_taken",
            f"{name} is in the on-call list without an account. A Calendar admin can join it to "
            "yours in People and PTO, then ask again.",
        )
    n = 2
    while name.casefold() in taken:
        name, n = f"{base} {n}", n + 1
    days = dict(
        (
            await session.execute(
                select(Setting.key, Setting.value).where(
                    Setting.key.in_(("pto_days", "national_days"))
                )
            )
        ).all()
    )
    return Person(
        id=new_id("p"),
        name=name,
        email="",
        phone="",
        pager="",
        role="",
        is_me=False,
        account_id=who.person,
        **{k: int(v) for k, v in days.items()},
        added_at=datetime.now(UTC),
    )


async def _own_record(request: Request, session: AsyncSession) -> Person:
    if found := await my_record(request, session):
        return found
    async with NAMES:
        p = await record_of(session, identity_of(request).person)
        if p is None:
            p = await new_record(request, session)

            async def work() -> None:
                session.add(p)

            await run_audited(request, session, "calendar_person_add", "person", p.name, None, work)
        return p


# ---- a person's account, approver and allowance (Calendar admins)


class TimeOffIn(BaseModel):
    account_id: str | None = Field(default=None, max_length=64)
    approver_id: str | None = Field(default=None, max_length=64)
    pto_days: int | None = Field(default=None, ge=0, le=366)
    national_days: int | None = Field(default=None, ge=0, le=366)
    version: str | None = None


def private(who: Identity, p: Person) -> dict:
    """The part of a person's record that not everyone may see."""
    out: dict = {"is_me": is_own(who, p)}
    if sees(who, p):
        out |= {
            "pto_days": p.pto_days,
            "national_days": p.national_days,
            "approver": p.approver if approver_of(p) else None,
        }
    if can(who, "calendar", "admin"):
        out |= {
            "account_id": p.account_id,
            "approver_id": p.approver_id,
            "time_off_version": _time_off_version(p),
        }
    return out


def _time_off_version(p: Person) -> str:
    return stamp(p.account_id, p.approver_id, p.pto_days, p.national_days)


@router.get("/team")
async def list_team(request: Request) -> list[dict]:
    """The accounts a Calendar admin can join to a person or set as approver: never a mail."""
    require(request, "calendar", "admin")
    everyone = await team.people(request.app.state.hub)
    named = [{"id": a["id"], "name": team.shown(a["name"], a["email"])} for a in everyone]
    return sorted(named, key=lambda a: a["name"].casefold())


@router.put("/people/{person_id}/time-off")
async def set_time_off(person_id: str, body: TimeOffIn, request: Request, session: Session) -> dict:
    who = require(request, "calendar", "admin")
    hub = request.app.state.hub
    async with guard("pto"), NAMES:
        p = await find_person(session, person_id)
        check(body.version, _time_off_version(p))
        changed = [k for k in TimeOffIn.model_fields if k != "version" and getattr(p, k) != getattr(body, k)]  # fmt: skip
        if body.account_id and body.account_id == body.approver_id:
            raise fail(422, "own_approver", "Nobody approves their own days off.")
        if {"account_id", "approver_id"} & set(changed):
            check_own_approver(who, p)
        if "account_id" in changed:
            # They are private to that account, whoever gets the record next. This also keeps an
            # admin from moving their own request away from themselves to approve it.
            if p.account_id and await session.scalar(
                select(Pto.id).where(Pto.person_id == p.id).limit(1)
            ):
                message = (
                    f"{p.name} holds days off that only their account may see. "
                    "It can move to another account once they are removed."
                )
                raise fail(409, "holds_days", message)
            account, name = await team.resolve(hub, body.account_id)
            other = await record_of(session, account) if account else None
            if other:
                raise fail(409, "account_taken", f"{name} already belongs to {other.name}.")
        approver = p.approver
        if "approver_id" in changed:
            _, approver = await team.resolve(hub, body.approver_id)
            if body.approver_id and "viewer" not in (await roles(hub, [body.approver_id])).get(
                body.approver_id, ()
            ):
                message = f"{approver} can't open Calendar. Give them Viewer on Calendar first."
                raise fail(422, "approver_no_access", message)

        async def work() -> dict:
            for key in changed:
                setattr(p, key, getattr(body, key))
            p.approver = approver
            if p.account_id:
                p.is_me = False
            await session.flush()
            return private(who, p)

        details = {"changed": ", ".join(k.removesuffix("_id") for k in changed)}
        return await run_audited(
            request, session, "calendar_person_change", "person", p.name, details, work
        )


def check_own_approver(who: Identity, p: Person) -> None:
    """Nobody drops their own approver: an admin nobody else could answer for would then
    approve themselves."""
    if is_own(who, p) and approver_of(p):
        message = "Another Calendar admin has to change who approves your days off."
        raise fail(403, "own_approver", message)


async def find_person(session: AsyncSession, person_id: str) -> Person:
    p = await session.get(Person, person_id)
    if p is None:
        raise fail(404, "not_found", "That person no longer exists.")
    return p


# ---- days off


class PtoIn(BaseModel):
    kind: Literal["vacation", "national", "sick", "other"]
    start_date: date
    end_date: date
    note: str = Field(default="", max_length=300)
    version: str | None = None

    @model_validator(mode="after")
    def _ordered(self) -> "PtoIn":
        if self.end_date < self.start_date:
            raise ValueError("The last day can't be before the first.")
        if (self.end_date - self.start_date).days >= MAX_DAYS:
            raise ValueError("Days off can last at most a year.")
        if self.start_date.year < 2000 or self.end_date.year > 2100:
            raise ValueError("Those dates are too far away.")
        return self


class DecisionIn(BaseModel):
    approve: bool
    reason: str = Field(default="", max_length=300)
    version: str  # always sent: an answer is to what the approver read

    @field_validator("reason")
    @classmethod
    def _trim(cls, value: str) -> str:
        return value.strip()

    @model_validator(mode="after")
    def _says_why(self) -> "DecisionIn":
        if not self.approve and not self.reason:
            raise ValueError("Say why, so the person knows.")
        return self


def _version(t: Pto) -> str:
    return stamp(t.kind, t.start_date, t.end_date, t.note, t.state, t.reason)


def pto_name(t: Pto | PtoIn) -> str:
    """For the person's own eyes: the kind never goes into an audit record."""
    return f"{t.kind} {t.start_date.isoformat()} to {t.end_date.isoformat()}"


def _audit_name(t: Pto, p: Person | None) -> str:
    """Whose days and which only once approved, when everyone may know them."""
    if t.state != "approved":
        return f"a request ({t.id})"
    return f"{p.name if p else 'Unknown'}, {t.start_date} to {t.end_date}"


def day_names(days: list[date]) -> str:
    """ "Thu 10 and Fri 11 Dec"; a long unbroken overlap reads "Thu 10 Dec to Mon 14 Dec"."""
    full = [f"{d:%a} {d.day} {d:%b}" for d in days]
    if len(days) > 4 and (days[-1] - days[0]).days == len(days) - 1:
        return f"{full[0]} to {full[-1]}"
    suffix = ""
    if len({(d.year, d.month) for d in days}) == 1:  # one month: say it once, at the end
        full = [f"{d:%a} {d.day}" for d in days]
        suffix = f" {days[-1]:%b}"
    return (full[0] if len(full) == 1 else ", ".join(full[:-1]) + " and " + full[-1]) + suffix


def _days(t: Pto) -> list[date]:
    return [t.start_date + timedelta(n) for n in range((t.end_date - t.start_date).days + 1)]


async def refuse_overlap(
    session: AsyncSession, person_id: str, body: PtoIn, own: str | None
) -> None:
    """A person's days off may not overlap, so the balance never counts a day twice."""
    rows = await session.scalars(
        select(Pto).where(
            Pto.person_id == person_id,
            Pto.state != "rejected",
            Pto.start_date <= body.end_date,
            Pto.end_date >= body.start_date,
            Pto.id != (own or ""),
        )
    )
    taken = {d for t in rows for d in _days(t) if body.start_date <= d <= body.end_date}
    if taken:
        raise fail(422, "pto_overlap", f"You already have days off on {day_names(sorted(taken))}.")


async def _beside(session: AsyncSession, rows: list[Pto], people: dict[str, Person]) -> dict:
    """What an approver needs next to each request: the roles the person holds on call then, as
    the rota draws them, and who else is away."""
    if not rows:
        return {}
    zone = await get_zone(session)
    first, last = min(t.start_date for t in rows), max(t.end_date for t in rows)

    def span(t: Pto) -> tuple:
        return (
            local_to_utc(t.start_date, "00:00", zone),
            local_to_utc(t.end_date + timedelta(1), "00:00", zone),
        )

    # a day of room on both sides: shifts are in UTC, days off in the saved zone
    shifts = list(
        await session.scalars(
            select(Shift).where(
                Shift.starts_at < datetime.combine(last + timedelta(2), datetime.min.time()),
                Shift.ends_at > datetime.combine(first - timedelta(1), datetime.min.time()),
            )
        )
    )
    away = list(
        await session.scalars(
            select(Pto).where(
                Pto.state == "approved", Pto.start_date <= last, Pto.end_date >= first
            )
        )
    )
    out = {}
    for t in rows:
        lo, hi = span(t)
        on_call = []
        for role in ("primary", "secondary"):
            held = [s for s in shifts if s.role == role]
            # the days off leave a hole in the role only when the person holds it then
            if gaps(held, [(t.person_id, lo, hi)], lo, hi) != gaps(held, [], lo, hi):
                on_call.append(role)
        names = {
            people[a.person_id].name
            for a in away
            if a.person_id in people
            and a.person_id != t.person_id
            and a.start_date <= t.end_date
            and a.end_date >= t.start_date
        }
        out[t.id] = {"on_call": on_call, "also_away": sorted(names)}
    return out


async def _people(session: AsyncSession) -> dict[str, Person]:
    return {p.id: p for p in await session.scalars(select(Person))}


async def rows_out(who: Identity, session: AsyncSession, rows: list[Pto]) -> list[dict]:
    """`rows` as this caller may see them: the only way days off leave this app."""
    people = await _people(session)
    asked = [t for t in rows if t.state == "requested" and may_decide(who, people.get(t.person_id))]
    beside = await _beside(session, asked, people)
    out = []
    for t in rows:
        away = {
            "id": t.id,
            "person_id": t.person_id,
            "start_date": t.start_date.isoformat(),
            "end_date": t.end_date.isoformat(),
        }
        p = people.get(t.person_id)
        if sees(who, p):
            out.append(
                away
                | {
                    "version": _version(t),
                    "kind": t.kind,
                    "note": t.note,
                    "state": t.state,
                    "reason": t.reason,
                    "decided_by": t.decided_by,
                    "mine": is_own(who, p),
                }
                | beside.get(t.id, {})
            )
        elif t.state == "approved":
            out.append(away)  # no version either: it is a hash of the kind and the note
    return out


@router.get("/pto")
async def list_pto(request: Request, session: Session) -> list[dict]:
    await my_record(request, session)
    # shortcut: every row at once; page by year when an install has years of a big team's days.
    rows = list(await session.scalars(select(Pto).order_by(Pto.start_date, Pto.id)))
    return await rows_out(identity_of(request), session, rows)


async def _find(session: AsyncSession, who: Identity, pto_id: str) -> tuple[Pto, Person | None]:
    """404 too when the caller may not see the row in full: it says nothing about it."""
    t = await session.get(Pto, pto_id)
    p = await session.get(Person, t.person_id) if t else None
    if t is None or not sees(who, p):
        raise fail(404, "not_found", "Those days off no longer exist.")
    return t, p


async def find_own(session: AsyncSession, who: Identity, pto_id: str) -> tuple[Pto, Person]:
    t, p = await _find(session, who, pto_id)
    if not is_own(who, p):
        raise fail(403, "not_yours", "Only the person can change their days off.")
    return t, p


async def check_pto_change(session: AsyncSession, t: Pto, body: PtoIn) -> bool:
    """The checks of `PUT /pto/{id}`; whether the change has to be asked again."""
    check(body.version, _version(t))
    moved = (body.start_date, body.end_date) != (t.start_date, t.end_date)
    if moved or t.state == "rejected":  # a note edit never trips on older overlaps
        await refuse_overlap(session, t.person_id, body, t.id)
    return moved or t.state == "rejected" or body.kind != t.kind


@router.post("/pto")
async def add_pto(body: PtoIn, request: Request, session: Session) -> dict:
    who = writer(request)
    async with guard("pto"):  # two saves at once must not both pass the overlap check
        p = await _own_record(request, session)
        await refuse_overlap(session, p.id, body, None)
        t = Pto(
            id=new_id("t"),
            person_id=p.id,
            **body.model_dump(exclude={"version"}),
            state=await state_of_new(request.app.state.hub, p),
            reason="",
            added_at=datetime.now(UTC),
        )

        async def work() -> dict:
            session.add(t)
            await session.flush()
            return (await rows_out(who, session, [t]))[0]

        return await run_audited(
            request, session, "calendar_pto_add", "pto", _audit_name(t, p), {"state": t.state}, work
        )


@router.put("/pto/{pto_id}")
async def change_pto(pto_id: str, body: PtoIn, request: Request, session: Session) -> dict:
    """The person's own change. New dates or another kind are asked again, and the days don't
    count as away until they are approved."""
    who = writer(request)
    async with guard("pto"):
        t, p = await find_own(session, who, pto_id)
        if await check_pto_change(session, t, body):
            t.state = await state_of_new(request.app.state.hub, p)
            t.reason, t.decided_by, t.decided_at = "", None, None
        for key, value in body.model_dump(exclude={"version"}).items():
            setattr(t, key, value)

        async def work() -> dict:
            await session.flush()
            return (await rows_out(who, session, [t]))[0]

        return await run_audited(
            request,
            session,
            "calendar_pto_change",
            "pto",
            _audit_name(t, p),
            {"state": t.state},
            work,
        )


@router.post("/pto/{pto_id}/decide")
async def decide_pto(pto_id: str, body: DecisionIn, request: Request, session: Session) -> dict:
    who = writer(request)
    async with guard("pto"):
        t, p = await _find(session, who, pto_id)
        if not may_decide(who, p):
            raise fail(403, "own_request", "Someone else has to answer your own request.")
        if t.state != "requested":
            by = f"{t.decided_by} already {t.state} this." if t.decided_by else "Already saved."
            raise fail(409, "decided", by)
        check(body.version, _version(t))
        t.state = "approved" if body.approve else "rejected"
        t.reason = "" if body.approve else body.reason
        t.decided_by = team.shown(who.name, who.email)
        t.decided_at = request.app.state.clock().replace(tzinfo=None)

        async def work() -> dict:
            await session.flush()
            return (await rows_out(who, session, [t]))[0]

        return await run_audited(
            request,
            session,
            "calendar_pto_change",
            "pto",
            _audit_name(t, p),
            {"answer": t.state},
            work,
        )


@router.delete("/pto/{pto_id}", status_code=204)
async def remove_pto(pto_id: str, request: Request, session: Session) -> None:
    who = writer(request)
    async with guard("pto"):
        t, p = await find_own(session, who, pto_id)

        async def work() -> None:
            await session.delete(t)

        await run_audited(
            request, session, "calendar_pto_remove", "pto", _audit_name(t, p), None, work
        )


# ---- Today


def _words(t: Pto) -> tuple[str, str]:
    """("2 days", "Thu 10 and Fri 11 Dec"): weekdays, or every day of a weekend."""
    days = _days(t)
    n = len([d for d in days if d.weekday() < 5]) or len(days)
    return f"{n} day{'' if n == 1 else 's'}", day_names(days)


async def attention(request: Request) -> list[dict]:
    """For the caller's Today: requests that wait for their answer, and the answers to their own.
    A request goes to the person's approver; to every Calendar admin when none is set or the one
    set can't open Calendar any more."""
    who = identity_of(request)
    now = request.app.state.clock()
    async with request.app.state.sessionmaker() as session:
        people = await _people(session)
        rows = list(
            await session.scalars(
                select(Pto)
                .where(
                    (Pto.state == "requested")
                    | (Pto.decided_at >= (now - ANSWER_STAYS).replace(tzinfo=None))
                )
                .order_by(Pto.start_date, Pto.id)
            )
        )
        asked = [
            t for t in rows if t.state == "requested" and may_decide(who, people.get(t.person_id))
        ]
        set_for = {t.id: approver_of(people[t.person_id]) for t in asked if t.person_id in people}
        others = {a for a in set_for.values() if a and a != who.person}
        try:
            # not `standing`: whoever left through their company would hide it from every admin
            held = await roles(request.app.state.hub, sorted(others), False) if others else {}
        except HTTPException:
            held = {}  # not known: better one admin too many than nobody
        asked = [t for t in asked if "viewer" not in held.get(set_for.get(t.id) or "", ())]
        beside = await _beside(session, asked, people)
    items = []
    for t in asked:
        count, dates = _words(t)
        name = people[t.person_id].name if t.person_id in people else "Someone"
        on_call, away = beside[t.id]["on_call"], beside[t.id]["also_away"]
        detail = [dates]
        if on_call:
            detail.append(f"On call then: {' and '.join(on_call)}")
        if away:
            more = f" and {len(away) - 3} more" if len(away) > 3 else ""
            detail.append(f"Also away: {', '.join(away[:3])}{more}")
        items.append(
            {
                "id": f"time_off:{t.id}",
                "severity": "warning" if on_call else "info",
                "label": "Time off",
                "title": f"{name} asks for {count}",
                "detail": ". ".join(detail)[:300],
                "link": f"#/calendar/people/{t.id}",
                "at": utc(t.added_at).isoformat(),
            }
        )
    items.sort(key=lambda i: i["severity"] != "warning")
    for t in rows:
        if t.decided_by and t.state != "requested" and is_own(who, people.get(t.person_id)):
            count, dates = _words(t)
            items.append(
                {
                    "id": f"time_off:{t.id}",
                    "severity": "info",
                    "label": "Time off",
                    "title": f"{t.decided_by[:100]} {t.state} your {count} off",
                    "detail": dates
                    if t.state == "approved"
                    else f"{dates}. Open it for the reason",
                    "link": f"#/calendar/people/{t.id}",
                    "at": utc(t.decided_at).isoformat(),
                }
            )
    return items
