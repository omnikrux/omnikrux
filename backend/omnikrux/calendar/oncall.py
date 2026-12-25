"""The on-call rota: people, their Primary and Secondary shifts, overrides and the handover time.
Days off are in `time_off`. Contact details never go into audit records."""

from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from omnikrux import team
from omnikrux.calendar import time_off
from omnikrux.calendar.audit import run_audited
from omnikrux.calendar.models import Person, Pto, Setting, Shift, utc
from omnikrux.calendar.status import iso
from omnikrux.calendar.time_off import NAMES
from omnikrux.calendar.web import Session, fail, new_id
from omnikrux.calendar.zones import get_zone, local_to_utc
from omnikrux.security.identity import Identity, identity_of, require
from omnikrux.stamp import check, guard, stamp

router = APIRouter()
BAD_RANGE = "The end must be after the start."
MAX_SHIFT_DAYS = 366
LIST_MAX = 2000
HANDOVER = "09:00"
Role = Literal["primary", "secondary"]
PersonId = Annotated[str, Field(min_length=1, max_length=40)]


# ---- settings


class SettingsIn(BaseModel):
    handover: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")


async def read_settings(session: AsyncSession) -> dict:
    """The handover, and the days per year a new person starts with: the single numbers from
    before each person had their own (`time_off.set_time_off`), None when nobody set them."""
    rows = {
        s.key: s.value
        for s in await session.scalars(
            select(Setting).where(Setting.key.in_(("handover", "pto_days", "national_days")))
        )
    }
    return {
        "handover": rows.get("handover", HANDOVER),
        "pto_days": int(rows["pto_days"]) if "pto_days" in rows else None,
        "national_days": int(rows["national_days"]) if "national_days" in rows else None,
    }


@router.get("/oncall-settings")
async def get_settings(session: Session) -> dict:
    return await read_settings(session)


@router.put("/oncall-settings")
async def put_settings(body: SettingsIn, request: Request, session: Session) -> dict:
    async def work() -> dict:
        await session.merge(Setting(key="handover", value=body.handover))
        await session.flush()
        return await read_settings(session)

    return await run_audited(
        request, session, "calendar_oncall_set", "oncall", "settings", None, work
    )


# ---- people


class PersonIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    email: str = Field(default="", max_length=200)
    phone: str = Field(default="", max_length=40)
    pager: str = Field(default="", max_length=80)
    role: str = Field(default="", max_length=40)
    version: str | None = None

    @field_validator("name", "email", "phone", "pager", "role")
    @classmethod
    def _trim(cls, value: str) -> str:
        return value.strip()

    @model_validator(mode="after")
    def _valid(self) -> "PersonIn":
        if not self.name:
            raise ValueError("A name is needed.")
        if self.email and ("@" not in self.email or " " in self.email):
            raise ValueError("That email address doesn't look right.")
        return self


def _person_version(p: Person) -> str:
    return stamp(p.name, p.email, p.phone, p.pager, p.role)


def person_out(who: Identity, p: Person) -> dict:
    return {
        "version": _person_version(p),
        "id": p.id,
        "name": p.name,
        "email": p.email,
        "phone": p.phone,
        "pager": p.pager,
        "role": p.role,
    } | time_off.private(who, p)


async def fill_person(session: AsyncSession, p: Person, body: PersonIn) -> None:
    clash = await session.scalar(
        select(Person.id).where(func.lower(Person.name) == body.name.lower(), Person.id != p.id)
    )
    if clash:
        raise fail(409, "name_taken", f"{body.name} is already in the list.")
    p.name, p.email, p.phone, p.pager = body.name, body.email, body.phone, body.pager
    p.role = body.role


@router.get("/people")
async def list_people(request: Request, session: Session) -> list[dict]:
    await time_off.my_record(request, session)
    who = identity_of(request)
    rows = await session.scalars(select(Person).order_by(func.lower(Person.name)))
    return sorted((person_out(who, p) for p in rows), key=lambda p: not p["is_me"])


@router.post("/people")
async def add_person(body: PersonIn, request: Request, session: Session) -> dict:
    days = await read_settings(session)
    p = Person(
        id=new_id("p"),
        is_me=False,
        pto_days=days["pto_days"],
        national_days=days["national_days"],
        added_at=datetime.now(UTC),
    )

    async def work() -> dict:
        session.add(p)
        await session.flush()
        return person_out(identity_of(request), p)

    async with NAMES:
        await fill_person(session, p, body)
        return await run_audited(
            request, session, "calendar_person_add", "person", p.name, None, work
        )


@router.put("/people/{person_id}")
async def change_person(person_id: str, body: PersonIn, request: Request, session: Session) -> dict:
    async with NAMES:
        p = await time_off.find_person(session, person_id)
        check(body.version, _person_version(p))
        # The name is what an approver reads, so another Operator can't put theirs on it.
        renamed = (body.name, body.email) != (p.name, p.email)
        if p.account_id and renamed and not time_off.is_own(identity_of(request), p):
            require(request, "calendar", "admin")

        async def work() -> dict:
            await session.flush()
            await session.execute(update(Shift).where(Shift.person_id == p.id).values(name=p.name))
            return person_out(identity_of(request), p)

        await fill_person(session, p, body)
        return await run_audited(
            request, session, "calendar_person_change", "person", p.name, None, work
        )


@router.delete("/people/{person_id}", status_code=204)
async def remove_person(person_id: str, request: Request, session: Session) -> None:
    """A person with an account is a Calendar admin's to remove. Their days off go along only
    when nobody can still ask for them: the account is gone, or there never was one."""
    async with guard("pto"), NAMES:
        p = await time_off.find_person(session, person_id)
        moment = request.app.state.clock().replace(tzinfo=None)
        if await session.scalar(
            select(Shift.id).where(Shift.person_id == p.id, Shift.ends_at > moment).limit(1)
        ):
            message = f"{p.name} still has shifts to come. Move or remove them first."
            raise fail(409, "in_use", message)
        days = await session.scalar(select(Pto.id).where(Pto.person_id == p.id).limit(1))
        if p.account_id or days:
            require(request, "calendar", "admin")
        time_off.check_own_approver(identity_of(request), p)
        if p.account_id and days:
            accounts = await team.people(request.app.state.hub)
            if p.account_id in {a["id"] for a in accounts}:
                message = f"{p.name} still has days off. They can remove them in People and PTO."
                raise fail(409, "in_use", message)

        async def work() -> None:
            # Past shifts keep the name they were drawn with.
            await session.execute(
                update(Shift).where(Shift.person_id == p.id).values(person_id=None)
            )
            await session.execute(delete(Pto).where(Pto.person_id == p.id))
            await session.delete(p)

        await run_audited(request, session, "calendar_person_remove", "person", p.name, None, work)


# ---- shifts


class RepeatIn(BaseModel):
    cycle_days: int = Field(ge=1, le=366)  # 1 daily, 7 weekly, anything else a custom cycle
    count: int = Field(ge=2, le=104)


class SpanIn(BaseModel):
    starts_at: datetime
    ends_at: datetime

    @field_validator("starts_at", "ends_at")
    @classmethod
    def _aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("a time with a zone is needed")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def _ordered(self) -> "SpanIn":
        if self.ends_at <= self.starts_at:
            raise ValueError(BAD_RANGE)
        if self.ends_at - self.starts_at > timedelta(days=MAX_SHIFT_DAYS):
            raise ValueError("A shift can last at most a year.")
        return self


class ShiftIn(SpanIn):
    """A change to one shift. An override keeps the role of the shift it covers."""

    person_id: PersonId
    role: Role = "primary"
    version: str | None = None


class RotationIn(SpanIn):
    """One shift, a rotation (the shift repeated every `cycle_days`, taking the people in turn),
    or an override: one person covering part of another shift."""

    person_ids: list[PersonId] = Field(min_length=1, max_length=20)
    role: Role = "primary"
    override_of: str | None = Field(default=None, max_length=40)
    repeat: RepeatIn | None = None

    @model_validator(mode="after")
    def _fits(self) -> "RotationIn":
        # an hour of room: a clock change makes a shift of the whole cycle one hour longer or shorter
        longest = timedelta(days=self.repeat.cycle_days, hours=1) if self.repeat else None
        if longest and (self.ends_at - self.starts_at) > longest:
            raise ValueError("A shift can't be longer than the cycle it repeats in.")
        if self.override_of and (self.repeat or len(self.person_ids) != 1):
            raise ValueError("An override is one person, once.")
        return self


def _shift_version(row: Shift) -> str:
    return stamp(row.person_id, row.role, iso(utc(row.starts_at)), iso(utc(row.ends_at)))


def shift_out(row: Shift) -> dict:
    return {
        "version": _shift_version(row),
        "id": row.id,
        "person_id": row.person_id,
        "name": row.name,
        "role": row.role,
        "override_of": row.override_of,
        "starts_at": iso(utc(row.starts_at)),
        "ends_at": iso(utc(row.ends_at)),
        "added_at": iso(utc(row.added_at)),
    }


def _on_day(moment: datetime, days: int, zone: ZoneInfo) -> datetime:
    """The same wall-clock time `days` later in the zone (daylight saving moves the UTC time)."""
    local = moment.astimezone(zone).replace(tzinfo=None) + timedelta(days=days)
    return local.replace(tzinfo=zone).astimezone(UTC)


async def find_shift(session: AsyncSession, shift_id: str) -> Shift:
    row = await session.get(Shift, shift_id)
    if row is None:
        raise fail(404, "not_found", "That shift no longer exists.")
    return row


async def people_named(session: AsyncSession, ids: list[str]) -> dict[str, str]:
    found = dict(
        (await session.execute(select(Person.id, Person.name).where(Person.id.in_(ids)))).all()
    )
    if set(ids) - found.keys():
        raise fail(422, "unknown_person", "That person is no longer in the list.")
    return found


def check_override(parent: Shift, person_id: str, starts: datetime, ends: datetime) -> None:
    if parent.override_of:
        raise fail(422, "nested_override", "An override can't be overridden; change it instead.")
    if person_id == parent.person_id:
        raise fail(422, "same_person", "Pick someone else to cover this shift.")
    if starts < utc(parent.starts_at) or ends > utc(parent.ends_at):
        raise fail(422, "outside_shift", "An override must fit inside the shift it covers.")


@router.get("/oncall")
async def list_oncall(
    request: Request,
    response: Response,
    session: Session,
    start: Annotated[date | None, Query(alias="from")] = None,
    end: Annotated[date | None, Query(alias="to")] = None,
) -> list[dict]:
    """Shifts overlapping the days from..to (dates, read in the saved zone), by default 60 days back to 190 days ahead of
    now; ask with another range for more. At most 2000 rows: when more match, the header
    `X-Truncated: 1` says the list is cut (shortcut: no paging, add it when a rota needs more)."""
    moment = request.app.state.clock()
    zone = await get_zone(session)
    try:
        start = local_to_utc(start, "00:00", zone) if start else moment - timedelta(days=60)
        end = (
            local_to_utc(end + timedelta(days=1), "00:00", zone)
            if end
            else moment + timedelta(days=190)
        )
    except (OverflowError, ValueError):  # a date near year 1 or 9999
        raise fail(422, "bad_range", "Those dates are too far away.") from None
    rows = (
        await session.scalars(
            select(Shift)
            .where(
                Shift.starts_at <= end.replace(tzinfo=None),
                Shift.ends_at >= start.replace(tzinfo=None),
            )
            .order_by(Shift.starts_at, Shift.added_at)
            .limit(LIST_MAX + 1)
        )
    ).all()
    if len(rows) > LIST_MAX:
        response.headers["X-Truncated"] = "1"
    return [shift_out(r) for r in rows[:LIST_MAX]]


async def build_shifts(session: AsyncSession, body: RotationIn) -> list[Shift]:
    """The shifts a `POST /oncall` would add, checked, not stored."""
    names = await people_named(session, body.person_ids)
    role = body.role
    if body.override_of:
        parent = await find_shift(session, body.override_of)
        check_override(parent, body.person_ids[0], body.starts_at, body.ends_at)
        role = parent.role
    zone = await get_zone(session)
    count = body.repeat.count if body.repeat else 1
    cycle = body.repeat.cycle_days if body.repeat else 0
    stamp = datetime.now(UTC)
    return [
        Shift(
            id=new_id("o"),
            person_id=(who := body.person_ids[i % len(body.person_ids)]),
            name=names[who],
            role=role,
            override_of=body.override_of,
            starts_at=_on_day(body.starts_at, i * cycle, zone),
            ends_at=_on_day(body.ends_at, i * cycle, zone),
            added_at=stamp,
        )
        for i in range(count)
    ]


def shifts_label(body: RotationIn, rows: list[Shift]) -> str:
    return f"override by {rows[0].name}" if body.override_of else f"{len(rows)} shift(s)"


@router.post("/oncall")
async def add_shifts(body: RotationIn, request: Request, session: Session) -> list[dict]:
    rows = await build_shifts(session, body)

    async def work() -> list[dict]:
        session.add_all(rows)
        await session.flush()
        return [shift_out(r) for r in rows]

    return await run_audited(
        request, session, "calendar_oncall_set", "oncall", shifts_label(body, rows), None, work
    )


async def check_shift_change(
    session: AsyncSession, row: Shift, body: ShiftIn
) -> tuple[dict[str, str], str]:
    """Every check of `PUT /oncall/{id}`: the names and the role the shift would get."""
    check(body.version, _shift_version(row))
    names = await people_named(session, [body.person_id])
    role = body.role
    if row.override_of:
        parent = await find_shift(session, row.override_of)
        check_override(parent, body.person_id, body.starts_at, body.ends_at)
        role = parent.role
    else:
        outside = await session.scalar(
            select(Shift.id)
            .where(
                Shift.override_of == row.id,
                (Shift.starts_at < body.starts_at.replace(tzinfo=None))
                | (Shift.ends_at > body.ends_at.replace(tzinfo=None)),
            )
            .limit(1)
        )
        if outside:
            raise fail(
                422,
                "overrides_outside",
                "This shift has an override outside the new times. Change or remove it first.",
            )
        if await session.scalar(
            select(Shift.id)
            .where(Shift.override_of == row.id, Shift.person_id == body.person_id)
            .limit(1)
        ):
            raise fail(
                422,
                "same_person",
                "That person already covers part of this shift. Change or remove the override first.",
            )
    return names, role


@router.put("/oncall/{shift_id}")
async def change_shift(shift_id: str, body: ShiftIn, request: Request, session: Session) -> dict:
    async with guard(f"shift:{shift_id}"):
        row = await find_shift(session, shift_id)
        names, role = await check_shift_change(session, row, body)
        row.person_id, row.name, row.role = body.person_id, names[body.person_id], role
        row.starts_at, row.ends_at = body.starts_at, body.ends_at

        async def work() -> dict:
            await session.execute(
                update(Shift).where(Shift.override_of == row.id).values(role=role)
            )
            await session.flush()
            return shift_out(row)

        return await run_audited(
            request, session, "calendar_oncall_set", "oncall", shift_id, None, work
        )


@router.delete("/oncall/{shift_id}", status_code=204)
async def remove_shift(shift_id: str, request: Request, session: Session) -> None:
    row = await find_shift(session, shift_id)

    async def work() -> None:
        await session.execute(delete(Shift).where(Shift.override_of == row.id))
        await session.delete(row)

    await run_audited(request, session, "calendar_oncall_remove", "oncall", shift_id, None, work)
