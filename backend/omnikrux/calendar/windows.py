"""Maintenance windows and change freezes. Notes and the systems' impact
text never go into audit records."""

from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from omnikrux.appkit import HubAnswered, HubUnreachable
from omnikrux.calendar.audit import run_audited
from omnikrux.calendar.models import Reminder, Window, utc
from omnikrux.calendar.reminders import recompute
from omnikrux.calendar.status import iso
from omnikrux.calendar.web import Session, fail, new_id
from omnikrux.security.identity import identity_of
from omnikrux.stamp import check, guard, stamp

router = APIRouter()
internal = APIRouter(prefix="/internal")
BAD_RANGE = "The end must be after the start."
QUIET_DAYS = 7
QUIET_AHEAD = timedelta(minutes=10)  # Monitoring reads a window a little before it starts


class System(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    impact: str = Field(default="", max_length=500)


class WindowIn(BaseModel):
    kind: Literal["maintenance", "code_freeze", "maintenance_freeze"]
    title: str = Field(min_length=1, max_length=200)
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    start_date: date | None = None
    end_date: date | None = None
    change_ref: str | None = Field(default=None, max_length=80)
    systems: list[System] = Field(default_factory=list, max_length=50)
    applies_to: str | None = Field(default=None, max_length=300)
    exceptions: str | None = Field(default=None, max_length=300)
    linked_task_id: str | None = Field(default=None, max_length=40)
    quiet: bool = False
    notes: str = Field(default="", max_length=20_000)
    version: str | None = None

    @field_validator("starts_at", "ends_at")
    @classmethod
    def _aware(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            raise ValueError("a time with a zone is needed")
        return value

    @model_validator(mode="after")
    def _complete(self) -> "WindowIn":
        needed = (
            (self.starts_at, self.ends_at)
            if self.kind == "maintenance"
            else (self.start_date, self.end_date)
        )
        if None in needed:
            raise ValueError("a start and an end are needed")
        if self.quiet:
            if self.kind != "maintenance":
                raise ValueError("only a maintenance window can keep things quiet")
            if not self.systems:
                raise ValueError("name at least one system to keep quiet")
            if self.ends_at - self.starts_at > timedelta(days=QUIET_DAYS):
                raise ValueError(f"a quiet window lasts at most {QUIET_DAYS} days")
        return self


def audit_kind(w: Window) -> str:
    return w.kind if w.kind == "maintenance" else "freeze"


def window_out(w: Window) -> dict:
    return {**_window_values(w), "version": stamp(_window_values(w))}


def _window_values(w: Window) -> dict:
    base = {"id": w.id, "kind": w.kind, "title": w.title, "notes": w.notes}
    if w.kind != "maintenance":
        return {
            **base,
            "start_date": w.start_date.isoformat(),
            "end_date": w.end_date.isoformat(),
            "applies_to": w.applies_to,
            "exceptions": w.exceptions,
        }
    return {
        **base,
        "starts_at": iso(utc(w.starts_at)),
        "ends_at": iso(utc(w.ends_at)),
        "change_ref": w.change_ref,
        "systems": w.systems,
        "linked_task_id": w.linked_task_id,
        "quiet": w.quiet,
    }


def fill(w: Window, body: WindowIn) -> None:
    if body.kind == "maintenance":
        starts, ends = body.starts_at.astimezone(UTC), body.ends_at.astimezone(UTC)
        if ends <= starts:
            raise fail(422, "bad_range", BAD_RANGE)
        w.starts_at, w.ends_at = starts, ends
        w.change_ref, w.linked_task_id = body.change_ref, body.linked_task_id
        w.quiet = body.quiet
        w.systems = [s.model_dump() for s in body.systems]
    else:
        if body.end_date < body.start_date:
            raise fail(422, "bad_range", BAD_RANGE)
        w.start_date, w.end_date = body.start_date, body.end_date
        w.applies_to, w.exceptions = body.applies_to, body.exceptions
    w.kind, w.title, w.notes = body.kind, body.title, body.notes


async def find(session: AsyncSession, window_id: str) -> Window:
    w = await session.get(Window, window_id)
    if w is None:
        raise fail(404, "not_found", "That window no longer exists.")
    return w


@router.get("/windows")
async def list_windows(
    session: Session,
    first: Annotated[date, Query(alias="from")],
    last: Annotated[date, Query(alias="to")],
) -> list[dict]:
    """Windows touching the days `from` to `to` (inclusive, UTC days for maintenance)."""
    # A day further each side: the browser's days are local, these are UTC days.
    try:
        start = datetime.combine(first - timedelta(days=1), time.min, UTC)
        end = datetime.combine(last + timedelta(days=2), time.min, UTC)
    except OverflowError:  # a date near year 1 or 9999
        raise fail(422, "bad_range", "Those dates are too far away.") from None
    rows = (
        await session.scalars(
            select(Window).where(
                (
                    (Window.kind == "maintenance")
                    & (Window.starts_at < end)
                    & (Window.ends_at > start)
                )
                | (
                    (Window.kind != "maintenance")
                    & (Window.start_date <= last)
                    & (Window.end_date >= first)
                )
            )
        )
    ).all()
    rows = sorted(
        rows, key=lambda w: utc(w.starts_at) or datetime.combine(w.start_date, time.min, UTC)
    )
    return [window_out(w) for w in rows]


async def monitoring_says(request: Request, names: list[str]) -> dict:
    """Whether the person asking may keep things quiet in Monitoring (Operator there), and which
    of `names` Monitoring knows. Nothing is kept quiet on a guess: no answer is a 503."""
    hub = getattr(request.app.state, "hub", None)
    down = fail(503, "monitoring_unreachable", "Monitoring did not answer, so nothing was saved.")
    if hub is None:
        raise down
    try:
        body = await hub.call(
            "POST",
            "/internal/relay/monitoring/quiet",
            {"names": names[:50]},
            person=identity_of(request),
        )
    except (HubUnreachable, HubAnswered):
        raise down from None
    if not isinstance(body, dict) or not isinstance(body.get("known"), list):
        raise down
    return {"allowed": body.get("allowed") is True, "known": body["known"]}


async def may_quiet(request: Request, body: WindowIn) -> None:
    if not body.quiet:
        return
    said = await monitoring_says(request, [s.name for s in body.systems])
    if not said["allowed"]:
        raise fail(
            403,
            "quiet_needs_operator",
            "Keeping alerts quiet needs the Operator role in Monitoring. Ask someone who has it.",
        )


@router.get("/windows/quiet")
async def quiet_names(request: Request, name: Annotated[list[str], Query(max_length=50)]) -> dict:
    """For the form: which of the typed names Monitoring knows, and may this person quiet them."""
    return await monitoring_says(request, name)


@internal.get("/windows")
async def quiet_now(request: Request) -> dict:
    """Quiet maintenance windows running now or starting soon, for Monitoring (hub relay, read
    only). Names and times only: no notes, no impact text."""
    now = request.app.state.clock().astimezone(UTC)
    async with request.app.state.sessionmaker() as session:
        rows = (
            await session.scalars(
                select(Window).where(
                    Window.kind == "maintenance",
                    Window.quiet.is_(True),
                    Window.starts_at <= now + QUIET_AHEAD,
                    Window.ends_at > now,
                )
            )
        ).all()
    return {
        "windows": [
            {
                "id": w.id,
                "title": w.title,
                "starts_at": iso(utc(w.starts_at)),
                "ends_at": iso(utc(w.ends_at)),
                "names": [s["name"] for s in w.systems],
            }
            for w in rows
        ]
    }


def quiet_detail(w: Window) -> dict | None:
    """Whether alerts are kept quiet in Monitoring: a yes or no, so the log shows who hid them."""
    return {"quiet": w.quiet} if w.kind == "maintenance" else None


@router.post("/windows")
async def create_window(body: WindowIn, request: Request, session: Session) -> dict:
    await may_quiet(request, body)
    w = Window(id=new_id("w"))
    fill(w, body)

    async def work() -> dict:
        session.add(w)
        await session.flush()
        return window_out(w)

    return await run_audited(
        request, session, "calendar_window_add", audit_kind(w), w.title, quiet_detail(w), work
    )


@router.put("/windows/{window_id}")
async def change_window(window_id: str, body: WindowIn, request: Request, session: Session) -> dict:
    async with guard(f"window:{window_id}"):
        w = await find(session, window_id)
        if body.kind != w.kind:
            raise fail(422, "kind_fixed", "A window's kind can't change; make a new one.")
        check(body.version, window_out(w)["version"])
        await may_quiet(request, body)
        fill(w, body)

        async def work() -> dict:
            await session.flush()
            await recompute(request.app.state, session)
            return window_out(w)

        return await run_audited(
            request,
            session,
            "calendar_window_change",
            audit_kind(w),
            w.title,
            quiet_detail(w),
            work,
        )


@router.delete("/windows/{window_id}", status_code=204)
async def delete_window(window_id: str, request: Request, session: Session) -> None:
    w = await find(session, window_id)

    async def work() -> None:
        await session.execute(
            delete(Reminder).where(Reminder.target_kind == "window", Reminder.target_key == w.id)
        )
        await session.delete(w)

    await run_audited(
        request, session, "calendar_window_remove", audit_kind(w), w.title, None, work
    )
