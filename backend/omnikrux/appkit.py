"""What every app process shares: talking to the hub, its clusters and audit through the hub,
the heartbeat, the join key gate and the app's own UI files.

An app never keeps a cluster's credentials anywhere but in memory: the hub lends them
(`HubClusters`), and they are fetched again before they expire."""

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

import aiohttp
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import text
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from omnikrux.audit.store import AppAuditEntry, AuditEntry, AuditUnavailable, Outcome
from omnikrux.backup import CHAINS
from omnikrux.backup_schedule import scheduled_backups
from omnikrux.clusters.registry import SOURCE_CLOUD, ClusterInfo, info_from_json
from omnikrux.config import Settings
from omnikrux.joinkey import HEADER, JoinKeyGuard
from omnikrux.kube.tokens import (
    BearerToken,
    CachedToken,
    CloudClusterUnavailable,
    CloudTokenSource,
    ClusterUnavailable,
    TokenSource,
)
from omnikrux.security.identity import HEADER as IDENTITY_HEADER
from omnikrux.security.identity import Grant, Identity, IdentityFromHub
from omnikrux.validation import validation_error
from omnikrux.web_security import CrossOriginWriteGuard

log = logging.getLogger(__name__)

HEARTBEAT_SECONDS = 10
HUB_CALL_SECONDS = 10
KUBECONFIG_SECONDS = 30  # a kubeconfig the hub lent is used this long before asking again
HUB_DOWN = "OmniKrux's hub can't be reached, so this cluster's connection isn't available."


class HubUnreachable(Exception):
    pass


class HubAnswered(Exception):
    def __init__(self, status: int, detail: Any) -> None:
        super().__init__(f"HTTP {status}")
        self.status = status
        self.detail = detail


class RememberedNames:
    """An id to name list in a file of the app's data, so it survives a restart."""

    def __init__(self, path: Path) -> None:
        self.path = path
        try:
            self.saved = dict(json.loads(path.read_text("utf-8")))
        except (OSError, ValueError, TypeError):  # none yet, or unreadable: start empty
            self.saved = {}

    def save(self, names: dict[str, str]) -> None:
        if names == self.saved:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.path.with_suffix(".tmp")
            temp.write_text(json.dumps(names), "utf-8")
            temp.replace(self.path)
            self.saved = dict(names)
        except OSError as exc:  # tried again with the next report
            log.warning("Could not save %s (%s)", self.path.name, type(exc).__name__)


class HubClient:
    """Calls to the hub's internal port, with the join key."""

    def __init__(self, url: str, join_key: str) -> None:
        self._url = url.rstrip("/")
        self._join_key = join_key
        self._http: aiohttp.ClientSession | None = None

    async def compliance_on(self) -> bool:
        """The hub's compliance switch. 503 when it can't be read: unknown is never off."""
        try:
            return bool((await self.call("GET", "/internal/compliance"))["on"])
        except (HubUnreachable, HubAnswered) as exc:
            message = "OmniKrux couldn't check whether compliance mode is on. Try again."
            detail = {"code": "compliance_unknown", "message": message}
            raise HTTPException(status_code=503, detail=detail) from exc

    async def person_now(self, identity: Identity) -> Identity | None:
        """`identity` with their grants on this app as the hub has them now, or None once their
        account or token is gone. 503 when the hub can't answer: unknown is never allowed."""
        try:
            body = {"refs": [], "ids": [identity.id]}
            grants = (await self.call("POST", "/internal/people/check", body))["by_id"][identity.id]
        except (HubUnreachable, HubAnswered, KeyError, TypeError) as exc:  # a short reply too
            message = "OmniKrux couldn't check the requester's access now. Try again."
            detail = {"code": "access_unknown", "message": message}
            raise HTTPException(status_code=503, detail=detail) from exc
        if grants is None:
            return None
        return replace(identity, grants=tuple(Grant(**g) for g in grants))

    async def call(
        self, method: str, path: str, body: Any = None, *, person: Identity | None = None
    ) -> Any:
        """`person`: the signed-in caller this call is for, so the hub answers only what they may
        use (their accounts); none is the app's own background work."""
        headers = {HEADER: self._join_key}
        if person is not None:
            headers[IDENTITY_HEADER] = person.encode()
        if self._http is None:
            self._http = aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar())
        try:
            async with self._http.request(
                method,
                self._url + path,
                json=body,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=HUB_CALL_SECONDS),
                allow_redirects=False,
            ) as response:
                if response.status >= 400:
                    try:
                        detail = (await response.json()).get("detail")
                    except (aiohttp.ContentTypeError, ValueError):
                        detail = None
                    raise HubAnswered(response.status, detail)
                if response.status == 204:
                    return None
                return await response.json()
        except (aiohttp.ClientConnectionError, TimeoutError) as exc:
            raise HubUnreachable(type(exc).__name__) from None

    async def close(self) -> None:
        if self._http is not None:
            await self._http.close()


@dataclass
class Lent:
    kubeconfig: dict = field(repr=False)
    token: BearerToken | None
    cloud: bool


class HubClusters:
    """The hub's clusters, as the registry's readers expect them (`get`, `list`, `is_cloud`,
    `get_kubeconfig`), and `tokens_for` for `ClusterConnections`."""

    def __init__(self, hub: HubClient, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._hub = hub
        self._clock = clock
        self._lent: dict[str, tuple[Lent, float]] = {}
        self._tokens: dict[str, TokenSource] = {}

    async def list(self) -> list[ClusterInfo]:
        try:
            return [
                info_from_json(item) for item in await self._hub.call("GET", "/internal/clusters")
            ]
        except HubUnreachable:
            raise ClusterUnavailable(HUB_DOWN) from None

    async def get(self, cluster_id: str) -> ClusterInfo:
        try:
            return info_from_json(
                await self._hub.call("GET", f"/internal/clusters/{_seg(cluster_id)}")
            )
        except HubAnswered as exc:
            if exc.status == 404:
                raise KeyError(cluster_id) from None
            raise
        except HubUnreachable:
            raise ClusterUnavailable(HUB_DOWN) from None

    async def unlocked(self, cluster_id: str, ref: str) -> bool:
        """The person behind `ref` (`Identity.ref`) holds an unlock of this read-only cluster."""
        path = f"/internal/clusters/{_seg(cluster_id)}/unlocked"
        try:
            return (await self._hub.call("POST", path, {"ref": ref}))["unlocked"]
        except HubUnreachable:
            raise ClusterUnavailable(HUB_DOWN) from None

    async def is_cloud(self, cluster_id: str) -> bool:
        try:
            return (await self.get(cluster_id)).source == SOURCE_CLOUD
        except KeyError:
            return False

    async def lend(self, cluster_id: str, reject: str | None = None) -> Lent:
        try:
            body = await self._hub.call(
                "POST", f"/internal/clusters/{_seg(cluster_id)}/credentials", {"reject": reject}
            )
        except HubUnreachable:
            raise ClusterUnavailable(HUB_DOWN) from None
        except HubAnswered as exc:
            if exc.status == 404:
                raise KeyError(cluster_id) from None
            detail = exc.detail if isinstance(exc.detail, dict) else {}
            if exc.status == 409 and detail.get("code") == "cluster_unavailable":
                kind = CloudClusterUnavailable if detail.get("cloud") else ClusterUnavailable
                raise kind(str(detail.get("message"))) from None
            raise
        expires = body.get("expires_at")
        token = (
            BearerToken(body["token"], datetime.fromisoformat(expires) if expires else None)
            if body.get("token")
            else None
        )
        lent = Lent(body["kubeconfig"], token, bool(body.get("cloud")))
        self._lent[cluster_id] = (lent, self._clock())
        return lent

    async def _current(self, cluster_id: str) -> Lent:
        cached = self._lent.get(cluster_id)
        if cached is not None and self._clock() - cached[1] < KUBECONFIG_SECONDS:
            return cached[0]
        return await self.lend(cluster_id)

    async def get_kubeconfig(self, cluster_id: str) -> dict:
        return (await self._current(cluster_id)).kubeconfig

    async def tokens_for(self, cluster_id: str) -> TokenSource | None:
        lent = await self._current(cluster_id)
        if lent.token is None:
            return None
        source = self._tokens.get(cluster_id)
        if source is None:
            token = _LentToken(self, cluster_id)
            source = self._tokens[cluster_id] = CloudTokenSource(token) if lent.cloud else token
        return source

    def forget(self, cluster_id: str) -> None:
        self._lent.pop(cluster_id, None)
        self._tokens.pop(cluster_id, None)

    def clear(self) -> None:
        """Clusters changed at the hub: ask again before using any kubeconfig."""
        self._lent.clear()


class _LentToken:
    """A token the hub lends, cached until it is due for a refresh (`CachedToken`'s rule)."""

    def __init__(self, clusters: HubClusters, cluster_id: str) -> None:
        self._clusters = clusters
        self._cluster_id = cluster_id
        self._rejected: str | None = None
        self._cached = CachedToken(self._fetch)

    async def _fetch(self) -> BearerToken:
        rejected, self._rejected = self._rejected, None
        lent = await self._clusters.lend(self._cluster_id, rejected)
        if lent.token is None:
            raise ClusterUnavailable("The cluster's login changed. Try again.")
        return lent.token

    async def __call__(self) -> BearerToken:
        return await self._cached()

    def reject(self, value: str) -> None:
        self._rejected = value  # the hub drops it too, so its next token is a new one
        self._cached.reject(value)


def _seg(value: str) -> str:
    return quote(value, safe="")


FINISH_RETRY_SECONDS = (0.5, 2.0)  # waits between the tries to finish an audit record


class RemoteAudit:
    """`AuditLog`'s writing half, through the hub: "no audit, no change" still holds, so a hub
    that can't be reached refuses the change (`AuditUnavailable`)."""

    def __init__(self, hub: HubClient, app_id: str) -> None:
        self._hub = hub
        self._app_id = app_id

    async def _begin(self, body: dict) -> int:
        try:
            return int((await self._hub.call("POST", "/internal/audit", body))["id"])
        except HubUnreachable:
            reason = "the hub can't be reached"
        except HubAnswered as exc:
            detail = exc.detail if isinstance(exc.detail, dict) else {}
            reason = str(detail.get("reason") or f"the hub answered HTTP {exc.status}")
        log.warning("Could not write the audit record for %s (%s)", body.get("action"), reason)
        raise AuditUnavailable(reason)

    async def begin(self, entry: AuditEntry) -> int:
        return await self._begin({"by": self._app_id, "scope": "cluster", **asdict(entry)})

    async def begin_app(self, entry: AppAuditEntry) -> int:
        return await self._begin({"by": self._app_id, "scope": "app", **asdict(entry)})

    async def finish(self, record_id: int, outcome: Outcome, message: str | None = None) -> bool:
        """A hub that restarts for a few seconds must not leave a change recorded as `started`
        for ever, so a failed call is tried again after a short wait."""
        for attempt, wait in enumerate((*FINISH_RETRY_SECONDS, None)):
            try:
                answer = await self._hub.call(
                    "POST",
                    f"/internal/audit/{record_id}/finish",
                    {"outcome": outcome, "message": message},
                )
                return bool(answer["finished"])
            except Exception as exc:  # noqa: BLE001 (the change already happened; say so in the log)
                log.warning(
                    "Could not finish audit record %s as %s (%s, attempt %d)",
                    record_id,
                    outcome,
                    type(exc).__name__,
                    attempt + 1,
                )
                if wait is None:
                    return False
                await asyncio.sleep(wait)
        return False

    async def finish_open(self, **fields: Any) -> bool:
        try:
            return bool(
                (await self._hub.call("POST", "/internal/audit/finish-open", fields))["found"]
            )
        except Exception as exc:  # noqa: BLE001 (logged; the caller's work is already done)
            log.warning(
                "Could not find the open %s audit record (%s)",
                fields.get("action"),
                type(exc).__name__,
            )
            return False


@dataclass
class AppIdentity:
    id: str
    title: str
    version: str
    needs_hub: str
    prefixes: list[str]
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    needs: list[str] = field(default_factory=list)  # of mail and calendar accounts

    @property
    def ui_entry(self) -> str:
        return f"/apps/{self.id}/entry.js"


def _plan_reader(hub: HubClient) -> Callable[[], Any]:
    async def read() -> dict[str, Any]:
        return await hub.call("GET", "/internal/backup-plan")

    return read


@asynccontextmanager
async def heartbeat(
    hub: HubClient, me: AppIdentity, base_url: str, settings: Settings | None = None
) -> AsyncIterator[None]:
    """Tell the hub this app is here, now and every 10 s, for as long as it runs."""
    body = {
        "id": me.id,
        "title": me.title,
        "version": me.version,
        "needs_hub": me.needs_hub,
        "base_url": base_url,
        "prefixes": me.prefixes,
        "ui_entry": me.ui_entry,
        "started_at": me.started_at.isoformat(),
        "needs": me.needs,
    }

    async def beat() -> None:
        reached: bool | None = None
        while True:
            try:
                answer = await hub.call("POST", "/internal/apps/heartbeat", body)
            except Exception as exc:  # noqa: BLE001 (said once per change; it keeps trying)
                if reached is not False:
                    log.warning("Can't register with the hub yet (%s); trying every 10 s", exc)
                reached = False
            else:
                if reached is not True:
                    log.info("Registered with the hub (%s)", answer.get("state"))
                reached = True
            await asyncio.sleep(HEARTBEAT_SECONDS)

    tasks = [asyncio.create_task(beat())]
    if settings is not None and me.id in CHAINS:  # the app's own backups, as the hub's plan says
        tasks.append(asyncio.create_task(scheduled_backups(settings, _plan_reader(hub))))
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
        for task in tasks:
            with suppress(asyncio.CancelledError):
                await task


MB = 1024 * 1024
TOO_BIG = "The request is too large."
BODY_LIMIT = 5 * MB
# Routes that take more, by path prefix: Email drafts hold attachments (25 MB and the form), a
# Monitoring import is a file of up to 10 MB as JSON text, a Compliance evidence file is 25 MB.
BODY_LIMITS = (
    ("/api/email/drafts", 30 * MB),
    ("/api/monitoring/import/", 80 * MB),
    ("/api/compliance/evidence", 27 * MB),
    ("/api/assistant/turns", 16 * MB),  # files and pictures go with the question (X201)
)


async def limited_body(request: Request, limit: int) -> bytes | None:
    """The body, or None when it is longer than `limit` bytes (by its Content-Length when it
    has one, otherwise as the chunks arrive)."""
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        return None
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > limit:
            return None
    return bytes(body)


class BodyLimitGuard:
    """413 for a body over its limit, before a route holds it in memory or on disk: by
    Content-Length at once, and by counting the chunks of one that has none."""

    def __init__(self, app: ASGIApp, *, limits: tuple[tuple[str, int], ...] = BODY_LIMITS) -> None:
        self.app = app
        self.limits = limits

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] in ("GET", "HEAD", "OPTIONS"):
            await self.app(scope, receive, send)
            return
        path: str = scope.get("path", "")
        limit = next((size for prefix, size in self.limits if path.startswith(prefix)), BODY_LIMIT)
        refusal = JSONResponse(
            {"detail": {"code": "too_large", "message": TOO_BIG}}, status_code=413
        )
        for name, value in scope["headers"]:
            if name == b"content-length" and value.isdigit() and int(value) > limit:
                await refusal(scope, receive, send)
                return
        seen = 0
        over = started = False

        async def counted() -> Message:
            nonlocal seen, over
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > limit:
                    over = True
                    return {"type": "http.disconnect"}
            return message

        async def guarded(message: Message) -> None:
            nonlocal started
            if over:
                if not started:
                    started = True
                    await refusal(scope, receive, send)
                return
            await send(message)

        await self.app(scope, counted, guarded)


def secure_app(app: FastAPI, settings: Settings) -> None:
    """The gates every app has: the join key (only the hub calls an app), same-origin writes
    (the hub passes on the browser's Origin and Host) and the caller the hub signed in."""
    assert settings.join_key, "an app needs the join key"
    app.add_exception_handler(RequestValidationError, validation_error)
    app.add_middleware(IdentityFromHub)  # innermost: only after the join key matched
    app.add_middleware(CrossOriginWriteGuard)
    app.add_middleware(JoinKeyGuard, key=settings.join_key)
    app.add_middleware(BodyLimitGuard)

    @app.get("/api/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/ready")
    async def ready(request: Request) -> dict[str, str]:
        """The Helm readiness probe: the app's database answers (liveness stays on /api/health)."""
        sessionmaker = getattr(request.app.state, "sessionmaker", None)
        if sessionmaker is not None:
            try:
                async with sessionmaker() as session:
                    await session.execute(text("SELECT 1"))
            except Exception:  # noqa: BLE001 (any failure means not ready)
                raise HTTPException(
                    status_code=503, detail="The database does not answer."
                ) from None
        return {"status": "ok"}


IMMUTABLE = "public, max-age=31536000, immutable"


def mount_ui(app: FastAPI, app_id: str, ui_dir: Path | None) -> None:
    """The app's own UI files at /apps/<id>/: hashed files cached for good, entry.js never."""
    if ui_dir is None or not ui_dir.is_dir():
        return
    root = ui_dir.resolve()

    @app.get(f"/apps/{app_id}/{{path:path}}", include_in_schema=False)
    async def ui(path: str) -> FileResponse:
        if "\0" in path:  # resolve() raises on a NUL byte
            raise HTTPException(status_code=404, detail="Not Found")
        candidate = (root / path).resolve()
        if not path or not candidate.is_relative_to(root) or not candidate.is_file():
            raise HTTPException(status_code=404, detail="Not Found")
        cache = "no-cache" if path == "entry.js" else IMMUTABLE
        return FileResponse(candidate, headers={"Cache-Control": cache})


def own_url(settings: Settings, port: int) -> str:
    """How the hub reaches this app (`OMNIKRUX_APP_URL`, default this host on `port`)."""
    return (settings.app_url or f"http://127.0.0.1:{port}").rstrip("/")
