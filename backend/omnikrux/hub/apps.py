"""The apps registered with the hub: their heartbeats, their states and the calls the hub makes
to them (cluster status, removal, uses)."""

import asyncio
import ipaddress
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from urllib.parse import urlsplit

import aiohttp
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from omnikrux.audit.store import AuditLog
from omnikrux.blocked_hosts import is_blocked_ip
from omnikrux.clusters.apps import UNKNOWN_STATUS, ClusterStatus
from omnikrux.hub import (
    ADMIN_APPS,
    APP_NEEDS,
    APP_PREFIXES,
    CLUSTER_SCOPED,
    HUB_CLUSTER_PATHS,
    HUB_PATHS,
    HUB_VERSION,
    KNOWN_APPS,
    prefix_matches,
    version_key,
)
from omnikrux.hub.models import AppRecord
from omnikrux.joinkey import HEADER

log = logging.getLogger(__name__)

ANSWER_SECONDS = 30  # an app that sent no heartbeat for this long is not responding
CALL_SECONDS = 3
REMOVING_SECONDS = 40  # the Kubernetes app waits up to 30 s for node shells to clean up
AppState = Literal["running", "not_responding", "needs_newer_hub"]
_VERSION = r"^\d+\.\d+\.\d+([-+][0-9A-Za-z.+-]*)?$"


def utcnow() -> datetime:
    return datetime.now(UTC)


# The apps that read clusters; the others never get a cluster's credentials (nor its uses and forget).
CLUSTER_APPS = ("kubernetes", "monitoring")


class Heartbeat(BaseModel):
    id: str = Field(pattern=r"^[a-z][a-z0-9-]{0,31}$")
    title: str = Field(min_length=1, max_length=60)
    version: str = Field(pattern=_VERSION)
    needs_hub: str = Field(pattern=_VERSION)
    base_url: str = Field(pattern=r"^https?://[^/?#\s]+$")
    prefixes: list[str] = Field(max_length=40)
    ui_entry: str = Field(pattern=r"^/apps/[a-z][a-z0-9-]{0,31}/[^?#\s]*$")
    started_at: datetime
    # What the app asks of mail and calendar accounts; an older app sends none.
    needs: list[Literal["mail.read", "mail.send", "calendar"]] = Field(default=[], max_length=3)


class AnswerTooLarge(Exception):
    """An app's answer is larger than the caller would read."""


class HeartbeatRefused(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass
class RegisteredApp:
    id: str
    title: str
    version: str
    needs_hub: str
    base_url: str
    prefixes: tuple[str, ...]
    ui_entry: str
    started_at: datetime
    last_answer_at: datetime
    needs: tuple[str, ...] = ()

    def state(self, now: datetime) -> AppState:
        if version_key(self.needs_hub) > version_key(HUB_VERSION):
            return "needs_newer_hub"
        if now - self.last_answer_at < timedelta(seconds=ANSWER_SECONDS):
            return "running"
        return "not_responding"

    def out(self, now: datetime) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "version": self.version,
            "needs_hub": self.needs_hub,
            "state": self.state(now),
            "last_answer_at": self.last_answer_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "ui_entry": self.ui_entry,
        }


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _record(row: AppRecord) -> RegisteredApp:
    return RegisteredApp(
        id=row.id,
        title=row.title,
        version=row.version,
        needs_hub=row.needs_hub,
        base_url=row.base_url,
        prefixes=tuple(json.loads(row.prefixes)),
        ui_entry=row.ui_entry,
        started_at=_aware(row.started_at),
        last_answer_at=_aware(row.last_answer_at),
        needs=tuple(json.loads(row.needs or "[]")),
    )


def _order(app: RegisteredApp | str) -> tuple[int, str]:
    app_id = app if isinstance(app, str) else app.id
    known = list(KNOWN_APPS)
    return (known.index(app_id) if app_id in known else len(known), app_id)


class AppDirectory:
    """Every registered app, kept in the hub's database so an app that is down after a hub
    restart reads as not responding, not as missing."""

    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        audit: AuditLog,
        *,
        join_keys: dict[str, str],
        app_hosts: tuple[str, ...] = (),
        clock: Any = utcnow,
    ) -> None:
        self._app_hosts = app_hosts
        self._sessionmaker = sessionmaker
        self._audit = audit
        self._join_keys = join_keys
        self._clock = clock
        self._apps: dict[str, RegisteredApp] = {}
        self._lock = asyncio.Lock()
        self._write_lock = asyncio.Lock()  # row writes, outside `_lock` (heartbeats)
        self._http: aiohttp.ClientSession | None = None

    async def load(self) -> None:
        async with self._sessionmaker() as session:
            rows = (await session.execute(select(AppRecord))).scalars().all()
        self._apps = {row.id: _record(row) for row in rows}
        # Rights saved before the limits existed are not trusted: the app asks again.
        for app_id in [a.id for a in self._apps.values() if self._saved_too_much(a)]:
            del self._apps[app_id]

    @staticmethod
    def _saved_too_much(app: "RegisteredApp") -> bool:
        if app.id not in KNOWN_APPS:
            return False
        if set(app.needs) - APP_NEEDS[app.id]:
            return True
        return any(not any(p.startswith(o) for o in APP_PREFIXES[app.id]) for p in app.prefixes)

    def now(self) -> datetime:
        return self._clock()

    def apps(self) -> list[RegisteredApp]:
        return sorted(self._apps.values(), key=_order)

    def get(self, app_id: str) -> RegisteredApp | None:
        return self._apps.get(app_id)

    def available(self) -> list[dict[str, str]]:
        return [
            {"id": app_id, "title": title}
            for app_id, title in KNOWN_APPS.items()
            if app_id not in self._apps and app_id not in ADMIN_APPS
        ]

    def owner(self, path: str) -> RegisteredApp | None:
        """The app whose declared prefix is the longest one `path` starts with."""
        best: tuple[int, RegisteredApp] | None = None
        for app in self._apps.values():
            for prefix in (*app.prefixes, f"/apps/{app.id}/"):
                if prefix_matches(prefix, path) and (best is None or len(prefix) > best[0]):
                    best = (len(prefix), app)
        return best[1] if best else None

    def _refuse_own_rights(self, beat: Heartbeat) -> None:
        """A known app asks only for its own needs and paths, and lives at its service name."""
        host = urlsplit(beat.base_url).hostname or ""
        if is_blocked_ip(host):
            raise HeartbeatRefused("An app's address can't be a link-local or metadata address.")
        allowed = {beat.id, "localhost", *self._app_hosts}
        if beat.id in KNOWN_APPS and host not in allowed:
            try:
                local = ipaddress.ip_address(host).is_loopback
            except ValueError:
                local = False
            if not local:
                raise HeartbeatRefused(
                    f"{beat.title} must be reached at {beat.id} (or listed in OMNIKRUX_APP_HOSTS)."
                )
        if beat.id not in KNOWN_APPS:
            return
        if extra := set(beat.needs) - APP_NEEDS[beat.id]:
            raise HeartbeatRefused(
                f"needs_not_allowed: {beat.title} can't ask for {sorted(extra)}."
            )
        for prefix in beat.prefixes:
            # The longest declared entry that fits decides the owner (Kubernetes' /api/actions
            # must not cover Monitoring's /api/actions/monitoring-).
            fits = [
                (len(own), app)
                for app, owns in APP_PREFIXES.items()
                for own in owns
                if prefix.startswith(own)
            ]
            if not fits or max(fits)[1] != beat.id:
                raise HeartbeatRefused(f"prefix_not_allowed: {prefix!r} isn't {beat.title}'s.")

    async def heartbeat(self, beat: Heartbeat) -> RegisteredApp:
        self._refuse_own_rights(beat)
        for prefix in beat.prefixes:
            if not prefix.startswith("/api/") or len(prefix) <= len("/api/"):
                raise HeartbeatRefused(f"The path prefix {prefix!r} must start with /api/.")
            if prefix.startswith(CLUSTER_SCOPED):
                rest = prefix.removeprefix(CLUSTER_SCOPED)
                name = rest.split("/", 1)[0]
                if (
                    name
                    and "*" not in rest
                    and not any(o.startswith(name) for o in HUB_CLUSTER_PATHS)
                ):
                    continue
                raise HeartbeatRefused(f"The path prefix {prefix!r} belongs to the hub.")
            if "*" in prefix:
                raise HeartbeatRefused(
                    f"The path prefix {prefix!r}: only {CLUSTER_SCOPED}<name> may hold a *."
                )
            if any(prefix.startswith(own) or own.startswith(prefix) for own in HUB_PATHS):
                raise HeartbeatRefused(f"The path prefix {prefix!r} belongs to the hub.")
        if not beat.ui_entry.startswith(f"/apps/{beat.id}/"):
            raise HeartbeatRefused(f"The UI entry must be under /apps/{beat.id}/.")
        now = self.now()
        async with self._lock:
            for other in self._apps.values():
                if other.id != beat.id and set(other.prefixes) & set(beat.prefixes):
                    raise HeartbeatRefused(f"{other.title} already serves one of these paths.")
            before = self._apps.get(beat.id)
            app = RegisteredApp(
                id=beat.id,
                title=beat.title,
                version=beat.version,
                needs_hub=beat.needs_hub,
                base_url=beat.base_url,
                prefixes=tuple(beat.prefixes),
                ui_entry=beat.ui_entry,
                started_at=_aware(beat.started_at),
                last_answer_at=now,
                needs=tuple(dict.fromkeys(beat.needs)),
            )
            # Alive now; the row only matters after a hub restart, so a slow disk never
            # makes a healthy app look not responding.
            self._apps[app.id] = app
        await self._save(app)
        if before is None or before.started_at != app.started_at:
            log.info("%s %s registered (needs hub %s)", app.title, app.version, app.needs_hub)
            # What the app's last run left open can't be finished any more.
            count = await self._audit.mark_interrupted(opened_by=app.id, before=app.started_at)
            if count:
                log.warning("%d audit record(s) %s left open were marked unknown", count, app.title)
        return app

    async def _save(self, app: RegisteredApp) -> None:
        try:
            async with self._write_lock, self._sessionmaker() as session:
                await session.merge(
                    AppRecord(
                        id=app.id,
                        title=app.title,
                        version=app.version,
                        needs_hub=app.needs_hub,
                        base_url=app.base_url,
                        prefixes=json.dumps(list(app.prefixes)),
                        ui_entry=app.ui_entry,
                        started_at=app.started_at,
                        last_answer_at=app.last_answer_at,
                        needs=json.dumps(list(app.needs)),
                    )
                )
                await session.commit()
        except Exception as exc:  # noqa: BLE001 (the next heartbeat saves it again)
            log.warning("Could not save %s's heartbeat (%s)", app.id, type(exc).__name__)

    async def remove(self, app_id: str) -> None:
        async with self._lock, self._write_lock:
            async with self._sessionmaker() as session:
                await session.execute(delete(AppRecord).where(AppRecord.id == app_id))
                await session.commit()
            self._apps.pop(app_id, None)

    # --- calls to the apps ----------------------------------------------------------------

    def http(self) -> aiohttp.ClientSession:
        if self._http is None:
            self._http = aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar())
        return self._http

    async def close(self) -> None:
        if self._http is not None:
            await self._http.close()

    def join_key(self, app_id: str) -> str:
        """The key the hub shows `app_id`: that app's own (empty, so refused, for an unknown app)."""
        return self._join_keys.get(app_id, "")

    def headers(self, app_id: str) -> dict[str, str]:
        return {HEADER: self.join_key(app_id)}

    def reachable(self) -> list[RegisteredApp]:
        """The apps the hub may call: every app but those that need a newer hub."""
        now = self.now()
        return [app for app in self.apps() if app.state(now) != "needs_newer_hub"]

    async def call(
        self,
        app: RegisteredApp,
        method: str,
        path: str,
        *,
        body: Any = None,
        timeout: float = CALL_SECONDS,
    ) -> Any:
        """One internal call; raises on any failure (callers say what it means)."""
        async with self.http().request(
            method,
            app.base_url + path,
            json=body,
            headers=self.headers(app.id),
            timeout=aiohttp.ClientTimeout(total=timeout),
            allow_redirects=False,
        ) as response:
            response.raise_for_status()
            if response.status == 204 or response.content_length == 0:
                return None  # a 204 may come without a Content-Length
            return await response.json()

    async def relay(
        self,
        app: RegisteredApp,
        method: str,
        path: str,
        body: Any,
        timeout: float,
        extra: dict[str, str] | None = None,
        limit: int | None = None,
    ) -> tuple[int, Any]:
        """One call for another app: its status and JSON body, whatever they are; with `limit`,
        a body over that many bytes raises AnswerTooLarge before it is all read."""
        async with self.http().request(
            method,
            app.base_url + path,
            json=body,
            headers=self.headers(app.id) | (extra or {}),
            timeout=aiohttp.ClientTimeout(total=timeout),
            allow_redirects=False,
        ) as response:
            if response.status == 204:
                return 204, None
            if limit is None:
                return response.status, await response.json(content_type=None)
            raw = bytearray()
            async for chunk in response.content.iter_chunked(65_536):
                raw += chunk
                if len(raw) > limit:
                    raise AnswerTooLarge
            try:
                return response.status, json.loads(raw) if raw.strip() else None
            except ValueError:
                if response.status < 400:
                    raise
                return response.status, {  # a text 500 is the app's error, not "not responding"
                    "detail": {"code": "app_error", "message": "The app answered with an error."}
                }

    def cluster_apps(self) -> list[RegisteredApp]:
        return [app for app in self.reachable() if app.id in CLUSTER_APPS]

    async def call_all(self, method: str, path: str, *, body: Any = None) -> None:
        """Tell every app that gets cluster credentials something; one that can't be reached is
        logged and skipped."""

        async def one(app: RegisteredApp) -> None:
            try:
                await self.call(app, method, path, body=body)
            except Exception as exc:  # noqa: BLE001 (the app catches up when it is back)
                log.info("%s didn't take %s (%s)", app.title, path, type(exc).__name__)

        await asyncio.gather(*(one(app) for app in self.cluster_apps()))


class RemoteApps:
    """`ClusterApps` answered by the running apps (the Kubernetes app holds the watches)."""

    def __init__(self, directory: AppDirectory) -> None:
        self._directory = directory

    def _kubernetes(self) -> RegisteredApp | None:
        app = self._directory.get("kubernetes")
        now = self._directory.now()
        return app if app is not None and app.state(now) == "running" else None

    async def statuses(self, cluster_ids: list[str]) -> dict[str, ClusterStatus]:
        app = self._kubernetes()
        answer: dict[str, list] = {}
        if app is not None:
            try:
                answer = await self._directory.call(
                    app, "POST", "/internal/clusters/status", body={"ids": cluster_ids}
                )
            except Exception as exc:  # noqa: BLE001 (the clusters still list, state unknown)
                log.info("Kubernetes didn't say how the clusters are (%s)", type(exc).__name__)
        return {
            cid: ClusterStatus(*answer[cid]) if cid in answer else UNKNOWN_STATUS
            for cid in cluster_ids
        }

    async def retry(self, cluster_id: str) -> None:
        if (app := self._kubernetes()) is not None:
            with suppress(Exception):
                await self._directory.call(app, "POST", f"/internal/clusters/{cluster_id}/retry")

    async def forget(self, cluster_id: str) -> None:
        await self._directory.call_all("POST", f"/internal/clusters/{cluster_id}/forget")

    async def clusters_changed(self) -> None:
        await self._directory.call_all("POST", "/internal/clusters/changed")

    @asynccontextmanager
    async def removing(
        self, *, cluster_id: str | None = None, account_id: str | None = None
    ) -> AsyncIterator[None]:
        app = self._kubernetes()
        hold: str | None = None
        if app is not None:
            body = {"cluster_id": cluster_id, "account_id": account_id}
            try:
                answer = await self._directory.call(
                    app, "POST", "/internal/streams/removing", body=body, timeout=REMOVING_SECONDS
                )
                hold = answer["hold"]
            except Exception as exc:  # noqa: BLE001 (removal goes on; its sessions stop after)
                log.warning("Kubernetes didn't stop its sessions first (%s)", type(exc).__name__)
        try:
            yield
        finally:
            if app is not None and hold is not None:
                with suppress(Exception):
                    await self._directory.call(
                        app, "POST", "/internal/streams/removed", body={"hold": hold}
                    )
