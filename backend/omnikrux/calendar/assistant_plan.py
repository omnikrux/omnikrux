"""Dry-run plan steps for the assistant's changes to Calendar (X169): tasks, windows, on-call
shifts, days off, own events and checklists.

Each step runs the checks of the write route it stands for, through the same functions, and stores
nothing, audits nothing and sends nothing (an event with guests is `blocked`: the invitations are
the person's to send). A save takes the fields it is given over the stored ones, so a partial save
never clears the rest; the answer's `apply` is the whole body the write route gets, with the
version it was planned on. The person applies through the write route."""

from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import func, select

from omnikrux.appkit_plan import answer
from omnikrux.calendar import checklists, oncall, tasks, time_off, windows
from omnikrux.calendar.checklists import ChecklistIn
from omnikrux.calendar.columns import check as check_column
from omnikrux.calendar.columns import done_key, first_key
from omnikrux.calendar.events import DeleteIn, EditIn, event_out, lookup, refused, stamp
from omnikrux.calendar.models import BoardColumn, Checklist, Person, Reminder, Shift, Window
from omnikrux.calendar.providers import NOT_ORGANIZER, EventIn, ProviderError, Scope
from omnikrux.calendar.web import Session, fail
from omnikrux.calendar.zones import get_zone, today
from omnikrux.security.identity import identity_of
from omnikrux.stamp import check

router = APIRouter()
Body = dict[str, Any]


def _blocked(*sentences: str) -> dict:
    return {"blocked": list(sentences)}


def _merged(model: type[BaseModel], current: Body, given: Body) -> BaseModel:
    """The write route's own body: what is stored, with the given fields over it. Every wrong
    field is named at once."""
    unknown = sorted(set(given) - set(model.model_fields))
    if unknown:
        raise fail(422, "unknown_field", f"Not a field of this change: {', '.join(unknown)}.")
    given = {
        k: {**current[k], **v} if isinstance(v, dict) and isinstance(current.get(k), dict) else v
        for k, v in given.items()
    }
    try:
        return model(**{k: v for k, v in current.items() if k in model.model_fields} | given)
    except ValidationError as exc:
        why = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
        raise fail(422, "invalid", why) from None


def _body(model: BaseModel) -> Body:
    return model.model_dump(mode="json", exclude_none=True)


# -- tasks --------------------------------------------------------------------------------------


async def _column_name(session, key: str) -> str:
    """The board shows a column by its name; `apply` keeps the key."""
    column = await session.get(BoardColumn, key)
    return column.name if column else key


def _task_view(body: tasks.TaskIn, column: str) -> dict:
    return {
        "title": body.title.strip(),
        "column": column,
        "due_date": body.due_date.isoformat() if body.due_date else None,
        "label": (body.label or "").strip() or None,
        "notes": body.notes,
        "steps": [s.model_dump() for s in body.steps],
    }


def _task_stored(task, last: str) -> dict:
    out = tasks.task_out(task, last)
    return {k: out[k] for k in ("title", "column", "due_date", "label", "notes", "steps")}


async def _stored_named(session, task, last: str) -> dict:
    stored = _task_stored(task, last)
    return stored | {"column": await _column_name(session, stored["column"])}


@router.post("/tasks/plan")
async def plan_task_create(body: Body, session: Session) -> dict:
    """What `POST /tasks` would add."""
    data = _merged(tasks.TaskIn, {}, body)
    column = await check_column(session, data.column) if data.column else await first_key(session)
    view = _task_view(data, await _column_name(session, column))
    return answer(
        "task_create",
        f"Add task {view['title']}",
        {"kind": "task", "id": None, "name": view["title"]},
        None,
        view,
        apply=_body(data),
    )


@router.post("/tasks/{task_id}/plan")
async def plan_task_save(task_id: str, body: Body, session: Session) -> dict:
    """What `PUT /tasks/{task_id}` would change."""
    task = await tasks.find(session, task_id)
    last = await done_key(session)
    stored = _task_stored(task, last) | {"version": task.version}
    data = _merged(tasks.TaskIn, stored, body)
    if data.version != task.version:
        raise tasks.changed()
    column = await check_column(session, data.column) if data.column else task.lane
    return answer(
        "task_save",
        f"Change task {task.title}",
        {"kind": "task", "id": task.id, "name": task.title},
        await _stored_named(session, task, last),
        _task_view(data, await _column_name(session, column)),
        base_version=task.version,
        apply=_body(data),
    )


class MoveIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    column: str


@router.post("/tasks/{task_id}/move/plan")
async def plan_task_move(task_id: str, body: MoveIn, session: Session) -> dict:
    """What `POST /tasks/{task_id}/move` would do."""
    task = await tasks.find(session, task_id)
    await check_column(session, body.column)
    if task.lane == body.column:
        return _blocked("The task is in that column already.")
    to = await _column_name(session, body.column)
    return answer(
        "task_move",
        f"Move task {task.title} to {to}",
        {"kind": "task", "id": task.id, "name": task.title},
        {"column": await _column_name(session, task.lane)},
        {"column": to},
        base_version=task.version,
    )


@router.post("/tasks/{task_id}/delete/plan")
async def plan_task_delete(task_id: str, session: Session) -> dict:
    """What `DELETE /tasks/{task_id}` would remove."""
    task = await tasks.find(session, task_id)
    last = await done_key(session)
    reminders = await session.scalar(
        select(func.count())
        .select_from(Reminder)
        .where(Reminder.target_kind == "task", Reminder.target_key == task.id)
    )
    return answer(
        "task_delete",
        f"Delete task {task.title}",
        {"kind": "task", "id": task.id, "name": task.title},
        await _stored_named(session, task, last),
        None,
        base_version=task.version,
        affects={"reminders_removed": reminders},
        warnings=["Its notes, steps and reminder go with it and cannot be brought back."],
        confirm_text=task.title,
    )


# -- maintenance and freeze windows -------------------------------------------------------------


def _window_view(body: windows.WindowIn) -> dict:
    w = Window(id="plan")
    windows.fill(w, body)
    return {k: v for k, v in windows._window_values(w).items() if k != "id"}


@router.post("/windows/plan")
async def plan_window_create(body: Body) -> dict:
    """What `POST /windows` would add."""
    data = _merged(windows.WindowIn, {}, body)
    view = _window_view(data)
    return answer(
        "window_create",
        f"Add {data.kind.replace('_', ' ')} {data.title}",
        {"kind": "window", "id": None, "name": data.title},
        None,
        view,
        apply=_body(data),
    )


@router.post("/windows/{window_id}/plan")
async def plan_window_save(window_id: str, body: Body, session: Session) -> dict:
    """What `PUT /windows/{window_id}` would change."""
    w = await windows.find(session, window_id)
    stored = windows.window_out(w)
    data = _merged(windows.WindowIn, stored, body)
    if data.kind != w.kind:
        raise fail(422, "kind_fixed", "A window's kind can't change; make a new one.")
    check(data.version, stored["version"])
    return answer(
        "window_save",
        f"Change {w.kind.replace('_', ' ')} {w.title}",
        {"kind": "window", "id": w.id, "name": w.title},
        {k: v for k, v in stored.items() if k not in ("id", "version")},
        _window_view(data),
        base_version=None,
        apply=_body(data),
    )


@router.post("/windows/{window_id}/delete/plan")
async def plan_window_delete(window_id: str, session: Session) -> dict:
    """What `DELETE /windows/{window_id}` would remove."""
    w = await windows.find(session, window_id)
    reminders = await session.scalar(
        select(func.count())
        .select_from(Reminder)
        .where(Reminder.target_kind == "window", Reminder.target_key == w.id)
    )
    stored = windows.window_out(w)
    return answer(
        "window_delete",
        f"Delete {w.kind.replace('_', ' ')} {w.title}",
        {"kind": "window", "id": w.id, "name": w.title},
        {k: v for k, v in stored.items() if k not in ("id", "version")},
        None,
        affects={"reminders_removed": reminders},
        warnings=["Its reminders go with it and it cannot be brought back."],
        confirm_text=w.title,
    )


# -- on-call shifts -----------------------------------------------------------------------------


async def _shift_view(session, row: Shift) -> dict:
    out = oncall.shift_out(row)
    view = {k: out[k] for k in ("name", "role", "override_of", "starts_at", "ends_at")}
    if row.override_of:  # whose shift it covers, and when, not an id
        base = await session.get(Shift, row.override_of)
        if base is not None:
            was = oncall.shift_out(base)
            view["override_of"] = f"{was['name']}, {was['starts_at']} to {was['ends_at']}"
    return view


@router.post("/oncall/plan")
async def plan_shift_create(body: Body, session: Session) -> dict:
    """What `POST /oncall` would add: one shift, a repeating rota or an override."""
    data = _merged(oncall.RotationIn, {}, body)
    rows = await oncall.build_shifts(session, data)
    label = oncall.shifts_label(data, rows)
    return answer(
        "oncall_create",
        f"Add on-call: {label}",
        {"kind": "oncall", "id": None, "name": label},
        None,
        {
            "shifts": [
                {"id": f"new{i + 1}", **await _shift_view(session, r)} for i, r in enumerate(rows)
            ]
        },
        affects={"shifts_added": len(rows)},
        apply=_body(data),
    )


@router.post("/oncall/{shift_id}/plan")
async def plan_shift_save(shift_id: str, body: Body, session: Session) -> dict:
    """What `PUT /oncall/{shift_id}` would change."""
    row = await oncall.find_shift(session, shift_id)
    stored = oncall.shift_out(row)
    data = _merged(oncall.ShiftIn, stored, body)
    names, role = await oncall.check_shift_change(session, row, data)
    before = await _shift_view(session, row)
    after = {
        "name": names[data.person_id],
        "role": role,
        "override_of": before["override_of"],
        "starts_at": data.starts_at.isoformat().replace("+00:00", "Z"),
        "ends_at": data.ends_at.isoformat().replace("+00:00", "Z"),
    }
    return answer(
        "oncall_save",
        f"Change on-call shift of {row.name}",
        {"kind": "oncall", "id": row.id, "name": row.name},
        before,
        after,
        apply=_body(data),
    )


@router.post("/oncall/{shift_id}/delete/plan")
async def plan_shift_delete(shift_id: str, session: Session) -> dict:
    """What `DELETE /oncall/{shift_id}` would remove."""
    row = await oncall.find_shift(session, shift_id)
    overrides = await session.scalar(
        select(func.count()).select_from(Shift).where(Shift.override_of == row.id)
    )
    return answer(
        "oncall_delete",
        f"Delete on-call shift of {row.name}",
        {"kind": "oncall", "id": row.id, "name": row.name},
        await _shift_view(session, row),
        None,
        affects={"overrides_removed": overrides},
        warnings=[f"The {overrides} override(s) inside it go too."] if overrides else None,
        confirm_text=row.name,
    )


# -- time off -----------------------------------------------------------------------------------

_PTO = {"kind", "start_date", "end_date", "note"}


def _asks(p: Person) -> list[str]:
    who = p.approver if time_off.approver_of(p) else "a Calendar admin"
    return [f"These days wait until {who} approves them."]


@router.post("/pto/plan")
async def plan_pto_create(body: Body, request: Request, session: Session) -> dict:
    """What `POST /pto` would add: always the caller's own days."""
    data = _merged(time_off.PtoIn, {}, body)
    p = await time_off.record_of(session, identity_of(request).person)
    if p is None:
        if await time_off.old_me(session):  # theirs or not is settled when a person opens the page
            message = "Open People and PTO in Calendar once, then ask again."
            raise fail(409, "open_first", message)
        p = await time_off.new_record(request, session)
    await time_off.refuse_overlap(session, p.id, data, None)
    waits = await time_off.state_of_new(request.app.state.hub, p) == "requested"
    name = time_off.pto_name(data)
    return answer(
        "pto_create",
        f"{'Ask for' if waits else 'Add'} days off: {name}",
        {"kind": "pto", "id": None, "name": name},
        None,
        data.model_dump(mode="json", include=_PTO),
        warnings=_asks(p) if waits else None,
        apply=_body(data),
    )


@router.post("/pto/{pto_id}/plan")
async def plan_pto_save(pto_id: str, body: Body, request: Request, session: Session) -> dict:
    """What `PUT /pto/{pto_id}` would change: only the caller's own days."""
    who = identity_of(request)
    t, p = await time_off.find_own(session, who, pto_id)
    [stored] = await time_off.rows_out(who, session, [t])
    data = _merged(time_off.PtoIn, stored, body)
    again = await time_off.check_pto_change(session, t, data)
    waits = again and await time_off.state_of_new(request.app.state.hub, p) == "requested"
    return answer(
        "pto_save",
        f"Change days off {time_off.pto_name(t)}",
        {"kind": "pto", "id": t.id, "name": time_off.pto_name(t)},
        {k: stored[k] for k in _PTO},
        data.model_dump(mode="json", include=_PTO),
        warnings=_asks(p) if waits else None,
        apply=_body(data),
    )


# -- checklists ---------------------------------------------------------------------------------


async def _checklist_view(request: Request, session, body: ChecklistIn, row: Checklist) -> dict:
    """The checklist as the write would leave it: the same `fill` on a copy that is never stored."""
    day = today(request.app.state.clock(), await get_zone(session))
    copy = Checklist(id=row.id, start_on=row.start_on)
    checklists.fill(copy, body)
    out = checklists.checklist_out(copy, None, day)
    return {k: v for k, v in out.items() if k not in ("id", "version", "last")}


@router.post("/checklists/plan")
async def plan_checklist_create(body: Body, request: Request, session: Session) -> dict:
    """What `POST /checklists` would add."""
    data = _merged(ChecklistIn, {}, body)
    day = today(request.app.state.clock(), await get_zone(session))
    view = await _checklist_view(request, session, data, Checklist(id="plan", start_on=day))
    return answer(
        "checklist_create",
        f"Add checklist {data.title}",
        {"kind": "checklist", "id": None, "name": data.title},
        None,
        view,
        apply=_body(data),
    )


@router.post("/checklists/{checklist_id}/plan")
async def plan_checklist_save(
    checklist_id: str, body: Body, request: Request, session: Session
) -> dict:
    """What `PUT /checklists/{checklist_id}` would change."""
    row = await checklists.find(session, checklist_id)
    day = today(request.app.state.clock(), await get_zone(session))
    stored = checklists.checklist_out(row, None, day)
    data = _merged(ChecklistIn, stored, body)
    check(data.version, stored["version"])
    before = {k: v for k, v in stored.items() if k not in ("id", "version", "last")}
    return answer(
        "checklist_save",
        f"Change checklist {row.title}",
        {"kind": "checklist", "id": row.id, "name": row.title},
        before,
        await _checklist_view(request, session, data, row),
        apply=_body(data),
        warnings=["A changed repeat starts counting from today."]
        if before["schedule"] != _body(data)["schedule"]
        else None,
    )


# -- own events ---------------------------------------------------------------------------------

_GUESTS = "Add the guests yourself in Calendar: an event with guests sends invitations."
_EVENT = ("title", "start", "end", "all_day", "description", "location", "repeat", "until", "count")


class EventArgs(BaseModel):
    """The fields of an event, flat, as the assistant gives them."""

    model_config = ConfigDict(extra="forbid")
    account_id: str
    calendar_id: str
    guests: list[str] | None = None  # only to refuse it with a sentence
    title: str
    start: str
    end: str
    all_day: bool
    description: str | None = None
    location: str | None = None
    repeat: Literal["daily", "weekly", "monthly", "yearly"] | None = None
    until: date | None = None
    count: int | None = Field(default=None, ge=1, le=999)


def _when(value: Any) -> Any:
    """A date string stays a date, so an all-day event is not read as midnight."""
    if isinstance(value, str) and len(value) == 10:
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass  # EventIn then refuses it with a 422 that names the field
    return value


def _event_in(fields: Body) -> EventIn:
    try:
        return EventIn(
            **{k: v for k, v in fields.items() if k in _EVENT}
            | {"start": _when(fields["start"]), "end": _when(fields["end"])}
        )
    except ValidationError as exc:
        why = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
        raise fail(422, "invalid", why) from None


def _event_view(event: EventIn) -> dict:
    return event.model_dump(mode="json", include=set(_EVENT))


@router.post("/events/plan")
async def plan_event_create(body: Body, request: Request) -> dict:
    """What `POST /events` would add to one of the person's own calendars."""
    data = _merged(EventArgs, {}, body)
    if data.guests:
        return _blocked(_GUESTS)
    event = _event_in(data.model_dump())
    _, _, info = await lookup(request, data.account_id, data.calendar_id)
    if not info.writable:
        return _blocked(f"The calendar {info.name} is read only.")
    return answer(
        "event_create",
        f"Add event {event.title} to {info.name}",
        {"kind": "event", "id": None, "name": event.title, "calendar": info.name},
        None,
        _event_view(event),
        apply={
            "account_id": data.account_id,
            "calendar_id": data.calendar_id,
            "event": _body(event),
        },
    )


class EventSave(EventArgs):
    event_id: str
    scope: Scope = "this"
    title: str | None = None  # type: ignore[assignment]
    start: str | None = None  # type: ignore[assignment]
    end: str | None = None  # type: ignore[assignment]
    all_day: bool | None = None  # type: ignore[assignment]


async def _held(request: Request, a: str, c: str, event_id: str):
    """The event as the calendar holds it now, or the sentence for why it cannot be changed."""
    _, provider, info = await lookup(request, a, c)
    try:
        now = await provider.get_event(c, event_id, with_rule=True)
    except ProviderError as exc:
        raise refused(exc) from None
    if now is None:
        raise fail(404, "not_found", "This event is no longer in the calendar.")
    if now.invited:
        return info, now, NOT_ORGANIZER
    if now.guests:
        return info, now, "This event has guests: change it in Calendar so the guests are told."
    if not info.writable:
        return info, now, f"The calendar {info.name} is read only."
    return info, now, None


def _series(scope: str, verb: str) -> list[str]:
    """Said in plain words when a change or a delete reaches more than one event."""
    if scope == "following":
        return [f"It {verb} this event and every later one in the series."]
    return [f"It {verb} the whole series."] if scope == "all" else []


@router.post("/events/change/plan")
async def plan_event_save(body: Body, request: Request, session: Session) -> dict:
    """What `PUT /events` would change in an event of the person's own, that has no guests."""
    given = _merged(EventSave, {}, body)
    if given.guests is not None:
        return _blocked(_GUESTS)
    info, now, why = await _held(request, given.account_id, given.calendar_id, given.event_id)
    if why:
        return _blocked(why)
    asked = {k: body[k] for k in ("repeat", "until", "count") if body.get(k) is not None}
    if asked and given.scope == "this":
        return _blocked(
            "A repeat changes the series: ask again with scope all, or following for this and every later one."
        )
    if asked and now.repeat == "custom":
        return _blocked("This event repeats in a way only Calendar's own form can keep.")
    out = event_out(given.account_id, given.calendar_id, now)
    before = {k: out[k] for k in _EVENT}
    current = before | (
        dict.fromkeys(("repeat", "until", "count")) if now.repeat == "custom" else {}
    )
    merged = current | {k: v for k, v in body.items() if k in _EVENT}
    if "until" in asked or "count" in asked:  # a new end replaces how the stored one ended
        merged |= {"until": asked.get("until"), "count": asked.get("count")}
    event = _event_in(merged)
    if asked:  # like the form: the rule goes only when it changed, with the saved zone
        send = event.model_copy(update={"zone": (await get_zone(session)).key})
    else:
        send = event.model_copy(update={"repeat": None, "until": None, "count": None})
    kept = {k: before[k] for k in ("repeat", "until", "count")}
    view = _event_view(event) | (kept if now.repeat == "custom" else {})
    return answer(
        "event_save",
        f"Change event {now.title} in {info.name}",
        {"kind": "event", "id": now.id, "name": now.title, "calendar": info.name},
        before,
        view,
        apply=EditIn(
            account_id=given.account_id,
            calendar_id=given.calendar_id,
            event_id=given.event_id,
            scope=given.scope,
            etag=now.etag,
            event=send,
        ).model_dump(mode="json", exclude_none=True),
        warnings=_series(given.scope, "changes") or None,
    )


@router.post("/events/delete/plan")
async def plan_event_delete(body: DeleteIn, request: Request) -> dict:
    """What `POST /events/delete` would remove."""
    info, now, why = await _held(request, body.account_id, body.calendar_id, body.event_id)
    if why:
        return _blocked(why)
    out = event_out(body.account_id, body.calendar_id, now)
    return answer(
        "event_delete",
        f"Delete event {now.title} from {info.name}",
        {"kind": "event", "id": now.id, "name": now.title, "calendar": info.name},
        {k: out[k] for k in _EVENT} | {"start": stamp(now.start), "end": stamp(now.end)},
        None,
        affects={"scope": body.scope},
        apply=body.model_dump() | {"etag": now.etag},
        warnings=[
            "It is removed from the calendar at its provider and cannot be brought back here.",
            *_series(body.scope, "removes"),
        ],
        confirm_text=now.title,
    )
