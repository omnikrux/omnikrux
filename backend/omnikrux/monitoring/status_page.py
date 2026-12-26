"""The public status page (M25): one HTML file with no script and nothing from outside, that the
team puts on any web host. OmniKrux hands it only to signed-in people and read tokens.

Strangers read the file, so `render` gets only `Service` and `Notice`: the title, the public
names, each check's state and uptime numbers, and for incidents a person switched on, the public
text and when they began and ended. Nothing else of a check or an incident reaches the page."""

from __future__ import annotations

import html
import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from omnikrux.monitoring.audit import begin_change, finish_change
from omnikrux.monitoring.checks.report import span
from omnikrux.monitoring.checks.store import cut, overdue
from omnikrux.monitoring.models import CheckDayRow, CheckRow, StatusPageRow, now, utc

if TYPE_CHECKING:
    from omnikrux.monitoring.services import MonitoringServices

router = APIRouter()

WINDOWS = (7, 30, 90)  # days, today included (UTC days)
CLOSED_FOR = timedelta(days=14)
MOST = 200


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _words(value: str) -> str:
    value = value.strip()
    if not value or not value.isprintable():
        raise ValueError("Type a name in plain text.")
    return value


class ShownCheck(_In):
    id: str = Field(min_length=1, max_length=64)
    name: str = Field(max_length=80)
    _plain = field_validator("name")(classmethod(lambda cls, v: _words(v)))


class SetupIn(_In):
    title: str = Field(max_length=100)
    checks: list[ShownCheck] = Field(max_length=MOST)
    _plain = field_validator("title")(classmethod(lambda cls, v: _words(v)))


class Setup(BaseModel):
    title: str | None
    checks: list[ShownCheck]


class Window(BaseModel):
    days: int
    percent: float | None  # None: nothing was measured
    since: datetime | None  # set when counting began inside these days
    measured: float | None  # percent of the time that was watched
    planned: int  # seconds down in a quiet window, not counted


class Service(BaseModel):
    name: str
    state: str  # up, down or unknown
    note: str | None
    windows: list[Window]


class Notice(BaseModel):
    text: str
    began: datetime
    ended: datetime | None


async def _web(services: MonitoringServices) -> dict[str, CheckRow]:
    return {c.id: c for c in await services.checks.list() if c.kind == "web"}


async def read_setup(services: MonitoringServices) -> Setup:
    """What is set up; checks deleted since are dropped."""
    async with services.sessionmaker() as session:
        row = await session.get(StatusPageRow, 1)
    if row is None:
        return Setup(title=None, checks=[])
    there = await _web(services)
    return Setup(title=row.title, checks=[c for c in json.loads(row.checks) if c["id"] in there])


async def is_set_up(services: MonitoringServices) -> bool:
    async with services.sessionmaker() as session:
        return await session.get(StatusPageRow, 1) is not None


def _state(row: CheckRow, at: datetime) -> tuple[str, str | None]:
    if row.paused:
        return "unknown", "It is not being checked at the moment."
    if row.state == "new" or row.last_at is None or overdue(row, at):
        return "unknown", "There is no fresh result."  # never green without one
    if row.state == "failing":
        return "down", None
    if row.fails:
        return "unknown", "The last look failed and it is being checked again."
    return "up", None


def _window(
    row: CheckRow, days: list[CheckDayRow], first: str | None, n: int, at: datetime
) -> Window:
    start = at.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=n - 1)
    mine = [d for d in days if d.day >= f"{start:%Y-%m-%d}"]
    up, down, planned = (sum(getattr(d, k) for d in mine) for k in ("up", "down", "planned"))
    began = datetime.strptime(first, "%Y-%m-%d").replace(tzinfo=UTC) if first else None
    measured = None
    if began:
        whole = mine
        if began >= start:  # counting began partway through that day: nothing was missed before
            began_at = began + timedelta(days=1)
            whole = [d for d in mine if d.day > first]
        else:
            began_at = start
        watched = (at - began_at).total_seconds()
        if row.last_at is not None and row.state != "new":  # the look not made yet is not missed
            waiting = max(0.0, (at - utc(row.last_at)).total_seconds())
            watched -= min(waiting, 2 * row.every_minutes * 60)
        if watched >= 1:
            measured = cut(sum(d.up + d.down + d.planned for d in whole), int(watched))
    return Window(
        days=n,
        percent=cut(up, up + down) if up + down else None,
        since=began if began and began > start else None,
        measured=measured,
        planned=planned,
    )


async def build(services: MonitoringServices, at: datetime) -> str | None:
    """The file as it would be written now; None while nobody has set the page up."""
    setup = await read_setup(services)
    if setup.title is None:
        return None
    rows = await _web(services)
    ids = [c.id for c in setup.checks]
    oldest = f"{at - timedelta(days=WINDOWS[-1] - 1):%Y-%m-%d}"
    first, days = await services.checks.days(ids, oldest)
    shown = []
    for c in setup.checks:
        row = rows.get(c.id)
        if row is None:
            continue
        state, note = _state(row, at)
        mine = [d for d in days if d.check_id == c.id]
        windows = [_window(row, mine, first.get(c.id), n, at) for n in WINDOWS]
        shown.append(Service(name=c.name, state=state, note=note, windows=windows))
    notices = [
        Notice(text=r.public_text, began=utc(r.opened_at), ended=utc(r.closed_at))
        for r in await services.incidents.public(at - CLOSED_FOR)
    ]
    return render(setup.title, shown, notices, at)


def _when(moment: datetime) -> str:
    return f"{moment.day} {moment:%B %Y, %H:%M} UTC"


def _day(moment: datetime) -> str:
    return f"{moment.day} {moment:%B %Y}"


STATE_WORDS = {"up": "Works", "down": "Does not work", "unknown": "Not known"}

STYLE = """
:root{color-scheme:light dark;--bg:#fff;--ink:#14181f;--soft:#4c5564;--line:#d8dde5;
--up:#146c2e;--down:#a61b1b;--unknown:#6b5200}
@media (prefers-color-scheme:dark){:root{--bg:#12161c;--ink:#e8ecf2;--soft:#aab3c2;
--line:#2c3441;--up:#6fd08c;--down:#ff9d96;--unknown:#e3c565}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);overflow-wrap:anywhere;
font:1rem/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
main{max-width:40rem;margin:0 auto;padding:2rem 1.25rem 4rem}
h1{font-size:1.75rem;line-height:1.2;margin:0 0 .25rem}
h2{font-size:1.125rem;margin:2.5rem 0 .25rem}
h3{font-size:1rem;margin:0}
p{margin:0}
.soft,dt,dd small{color:var(--soft);font-size:.875rem}
.overall{font-size:1.25rem;font-weight:600;margin-top:1.5rem}
ul{list-style:none;margin:0;padding:0}
li{border-top:1px solid var(--line);padding:1rem 0}
.text{white-space:pre-wrap}
.head{display:flex;flex-wrap:wrap;justify-content:space-between;gap:.25rem 1rem}
.state{font-weight:600}
.state::before{content:"";display:inline-block;width:.7em;height:.7em;margin-right:.45em;
background:currentColor;border-radius:50%}
.state[data-state=up]{color:var(--up)}
.state[data-state=down]{color:var(--down)}
.state[data-state=down]::before{border-radius:0}
.state[data-state=unknown]{color:var(--unknown)}
.state[data-state=unknown]::before{background:none;border:2px dashed currentColor}
dl{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:1rem;margin:.75rem 0 0}
dd{margin:0;font-variant-numeric:tabular-nums}
dd small{display:block;line-height:1.35}
"""


def _uptime(w: Window) -> str:
    value = "Not measured" if w.percent is None else f"{w.percent:.2f}%"
    notes = []
    if w.since and w.percent is not None:
        notes.append(f"since {_day(w.since)}")
    if w.percent is not None and w.measured is not None and w.measured < 100:
        notes.append(f"watched {w.measured:.2f}% of the time")
    if w.planned >= 60:
        notes.append(f"{span(w.planned)} of planned work not counted")
    small = "".join(f"<small>{n}</small>" for n in notes)
    return f"<div><dt>Uptime, {w.days} days</dt><dd>{value}{small}</dd></div>"


def _service(s: Service) -> str:
    note = f'<p class="soft">{s.note}</p>' if s.note else ""
    return (
        f'<li><div class="head"><h3>{html.escape(s.name)}</h3>'
        f'<p class="state" data-state="{s.state}">{STATE_WORDS[s.state]}</p></div>{note}'
        f"<dl>{''.join(_uptime(w) for w in s.windows)}</dl></li>"
    )


def _notices(heading: str, notices: list[Notice]) -> str:
    if not notices:
        return ""
    items = "".join(
        f'<li><p class="text">{html.escape(n.text)}</p><p class="soft">'
        + (f"From {_when(n.began)} to {_when(n.ended)}" if n.ended else f"Since {_when(n.began)}")
        + "</p></li>"
        for n in notices
    )
    return f"<h2>{heading}</h2><ul>{items}</ul>"


def render(title: str, shown: list[Service], notices: list[Notice], at: datetime) -> str:
    going = sorted((n for n in notices if not n.ended), key=lambda n: n.began, reverse=True)
    past = sorted((n for n in notices if n.ended), key=lambda n: n.ended, reverse=True)
    states = {s.state for s in shown}
    if "down" in states:
        overall = "Something is not working."
    elif going:
        overall = "There is an open incident."
    elif "unknown" in states:
        overall = "The state of some services is not known."
    elif shown:
        overall = "Every service listed here works."
    else:
        overall = "No incident is listed here."
    listed = f"<h2>Services</h2><ul>{''.join(map(_service, shown))}</ul>" if shown else ""
    name = html.escape(title)
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
        "style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'\">"
        f"<title>{name}</title><style>{STYLE}</style></head><body><main>"
        f'<h1>{name}</h1><p class="soft">Written on {_when(at)}. '
        "This page does not update by itself.</p>"
        f'<p class="overall">{overall}</p>'
        f"{_notices('Happening now', going)}{listed}"
        f"{_notices('Ended in the last 14 days', past)}"
        "</main></body></html>\n"
    )


def _services(request: Request) -> MonitoringServices:
    return request.app.state.monitoring


def _fail(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


async def _audited(request: Request, details: dict, change) -> None:
    record = await begin_change(request, "status_page", "status_page", "Status page", details)
    try:
        await change()
    except BaseException:
        await finish_change(request, record, False, "failed")
        raise
    await finish_change(request, record, True)


@router.get("/status-page")
async def get_status_page(request: Request) -> Setup:
    return await read_setup(_services(request))


@router.put("/status-page")
async def put_status_page(body: SetupIn, request: Request) -> Setup:
    services = _services(request)
    ids = [c.id for c in body.checks]
    if len(set(ids)) != len(ids) or set(ids) - set(await _web(services)):
        raise _fail(422, "bad_checks", "One of those website checks is not there. Reload.")

    async def put() -> None:
        checks = json.dumps([c.model_dump() for c in body.checks])
        async with services.sessionmaker.begin() as session:
            await session.merge(StatusPageRow(id=1, title=body.title, checks=checks))

    await _audited(request, {"title": body.title, "checks": [c.name for c in body.checks]}, put)
    return await read_setup(services)


@router.delete("/status-page")
async def delete_status_page(request: Request) -> Setup:
    services = _services(request)

    async def remove() -> None:
        async with services.sessionmaker.begin() as session:
            row = await session.get(StatusPageRow, 1)
            if row is not None:
                await session.delete(row)

    await _audited(request, {"on": False}, remove)
    return await read_setup(services)


@router.get("/status-page/file")
async def status_file(request: Request) -> HTMLResponse:
    page = await build(_services(request), now())
    if page is None:
        raise _fail(404, "not_set_up", "The status page is not set up yet.")
    # Sent as a download and sandboxed: OmniKrux never shows it as a page of its own.
    return HTMLResponse(
        page,
        headers={
            "Content-Disposition": 'attachment; filename="status.html"',
            "Content-Security-Policy": "sandbox",
            "Cache-Control": "no-store",
        },
    )
