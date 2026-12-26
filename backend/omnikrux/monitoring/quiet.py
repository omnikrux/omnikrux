"""Quiet maintenance windows (M24). Calendar holds a window that names projects, checks and servers; while
it runs, Monitoring opens no incident and tells no one for them, and for nothing else.

A name matches a project, check or server name exactly, ignoring case and outer spaces. A project's
rules are quiet through a silence made here for the project (nothing is stored), so the engine,
the bell notices and the alert list all follow it. Calendar's last good answer counts for at most
5 minutes after it was read, and never past the window's own end: a Calendar that stops
answering mid window lets alerts go out. Prometheus and Grafana alerts sent on their own never
pass through here."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from aiohttp import ClientError
from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from omnikrux.appkit import HubAnswered, HubUnreachable
from omnikrux.monitoring.alerts.silences import Silence
from omnikrux.monitoring.models import utc
from omnikrux.monitoring.projects.types import Matcher
from omnikrux.monitoring.roles import _no_sign_in
from omnikrux.security.identity import can, identity_of

if TYPE_CHECKING:
    from omnikrux.monitoring.services import MonitoringServices

internal = APIRouter(prefix="/internal")
FRESH = timedelta(seconds=10)  # one read of Calendar serves a round of checks
RETRY = timedelta(seconds=30)  # after a failed read, the next try waits this long
STALE = timedelta(minutes=5)  # how long Calendar's last good answer counts when it is not answering


def norm(name: str) -> str:
    return name.strip().casefold()


@dataclass(frozen=True)
class Quiet:
    id: str
    title: str
    starts_at: datetime
    ends_at: datetime
    names: frozenset[str]

    def covers(self, name: str) -> bool:
        return norm(name) in self.names


def _window(raw: Any) -> Quiet | None:
    try:
        return Quiet(
            id=str(raw["id"]),
            title=str(raw["title"])[:200],
            starts_at=utc(datetime.fromisoformat(raw["starts_at"])),  # type: ignore[arg-type]
            ends_at=utc(datetime.fromisoformat(raw["ends_at"])),  # type: ignore[arg-type]
            names=frozenset(norm(n) for n in raw["names"] if isinstance(n, str)),
        )
    except (KeyError, TypeError, ValueError):
        return None  # an answer this Monitoring cannot read quiets nothing


class QuietWindows:
    def __init__(self, services: MonitoringServices) -> None:
        self._services = services
        self._read_at: datetime | None = None  # the last try
        self._good_at: datetime | None = None  # the last answer that came
        self._failed = False
        self._windows: list[Quiet] = []
        self._lock = (
            asyncio.Lock()
        )  # a second caller waits for the read instead of seeing no windows

    async def current(self, at: datetime) -> list[Quiet]:
        """The windows that quiet things at `at`."""
        async with self._lock:
            # rounds come with slightly older times, out of order: a time near the last read reuses it
            gap = RETRY if self._failed else FRESH
            if self._read_at is None or at - self._read_at >= gap:  # older times reuse the read
                self._read_at = at
                await self._read(at)
        found = []
        for w in self._windows:
            end = w.ends_at
            if self._failed and self._good_at is not None:
                end = min(end, self._good_at + STALE)
            if w.starts_at <= at < end:
                found.append(w)
        return found

    async def _read(self, at: datetime) -> None:
        hub = self._services.hub
        body: Any = None
        if hub is not None:
            try:
                body = await hub.call("GET", "/internal/relay/calendar/windows")
            except (
                HubUnreachable,
                ClientError,
                ValueError,
            ):  # a cut or unreadable answer is not an answer
                self._failed = True
                return
            except HubAnswered as exc:
                code = exc.detail.get("code") if isinstance(exc.detail, dict) else None
                if exc.status == 503 and code != "app_not_installed":
                    self._failed = True  # Calendar is not answering: the last answer ages out
                    return
                # not installed, or an older Calendar or hub without the route: nothing is quiet
        self._failed = False
        raw = body.get("windows") if isinstance(body, dict) else None
        listed = raw if isinstance(raw, list) else []
        self._windows = [w for w in map(_window, listed) if w is not None]
        self._good_at = at

    async def for_check(self, at: datetime, name: str) -> Quiet | None:
        return next((w for w in await self.current(at) if w.covers(name)), None)

    async def silences(self, at: datetime) -> list[Silence]:
        """One silence for each project a running window names."""
        windows = await self.current(at)
        if not windows:
            return []
        made = []
        for p in await self._services.projects.list():
            for w in windows:
                if w.covers(p.name):
                    made.append(
                        Silence(
                            id=f"quiet:{w.id}:{p.id}",
                            matchers=(Matcher("project", "=", p.name),),
                            starts_at=w.starts_at,
                            ends_at=w.ends_at,
                            comment=f"Quiet: {w.title}",  # the end time is shown by whoever reads it, in their zone
                            # shown as "Silenced by <this>"; an @ would be cut as an address
                            created_by=f"quiet window {w.title}".replace("@", " at "),
                            created_at=w.starts_at,
                            expired_at=None,
                        )
                    )
        return made


class Ask(BaseModel):
    names: list[str] = Field(max_length=50)


@internal.post("/quiet")
async def quiet_answer(body: Ask, request: Request) -> dict:
    """For Calendar's quiet window form (hub relay): may the person asking keep things quiet
    (Operator on Monitoring), and which of the names are a project, a check or a server here."""
    allowed = _no_sign_in(request) or can(identity_of(request), "monitoring", "operator")
    services = request.app.state.monitoring
    have = {norm(p.name) for p in await services.projects.list()}
    have |= {norm(c.name) for c in await services.checks.list()}
    have |= {norm(s.name) for s in await services.servers.list()}
    # names are told only to someone who may use them
    return {"allowed": allowed, "known": [n for n in body.names if allowed and norm(n) in have]}
