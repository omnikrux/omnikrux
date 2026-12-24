import asyncio
import contextlib
import heapq
import json
import logging
import ssl
from collections.abc import Awaitable, Callable, Sequence
from typing import Literal

import aiohttp

from omnikrux.kube.client import ClusterUnavailable
from omnikrux.resources.catalog import KindNotServed
from omnikrux.watch.source import Expired, ResourceSource, WatchEvent

logger = logging.getLogger(__name__)

State = Literal["syncing", "ready", "error", "absent"]

SNAPSHOT_PART_SIZE = 500
# Watch restarts from the last resourceVersion before a full relist is tried (a dropped
# connection or a 5xx should not cost a list of the whole kind and a snapshot to every tab).
WATCH_RESTARTS = 3


class Message(dict):
    """A message shared by every subscriber: encoded to JSON once, not once per socket."""

    _text: str | None = None

    def text(self) -> str:
        if self._text is None:
            self._text = json.dumps(self)
        return self._text


# Failures that mean "can't reach the cluster": one line, no traceback.
CONNECTIVITY_ERRORS = (OSError, TimeoutError, ssl.SSLError, aiohttp.ClientError)

# How often to ask again whether a cluster that doesn't serve the kind serves it now.
ABSENT_RECHECK_SECONDS = 300


def default_watch_error(exc: Exception) -> str:
    """The published reason for a failed watch: a `ClusterUnavailable` is already in words."""
    if isinstance(exc, ClusterUnavailable):
        return exc.message
    # a TLS or CA failure is also a ClientConnectorError, but "check it is running" is wrong for it
    if isinstance(exc, aiohttp.ClientConnectorError) and not isinstance(
        exc, aiohttp.ClientSSLError
    ):
        host = f"[{exc.host}]" if ":" in str(exc.host) else exc.host
        where = f"{host}:{exc.port}"
        return f"Can't reach this cluster at {where}. Check that it is running and that the address is right."
    return f"Can't reach this cluster: {str(exc) or type(exc).__name__}"


class WatchCache:
    """List+watch one kind on one cluster and fan snapshots and deltas out to subscribers.

    When the factory raises `KindNotServed`, the cache is `absent` (with that message and no
    rows) and asks again every `ABSENT_RECHECK_SECONDS`, or at once on `retry_now`.
    """

    def __init__(
        self,
        cluster_id: str,
        source_factory: Callable[[], Awaitable[ResourceSource]],
        *,
        backoff: Sequence[float] = (1, 2, 4, 8, 16, 32, 64, 128, 300),
        stable_seconds: float = 30,
        min_watch_interval: float = 1,
        describe_error: Callable[[Exception], Awaitable[str]] | None = None,
        max_rows: int | None = None,
        label: Callable[[], Awaitable[str]] | None = None,
        down: set[str] | None = None,
    ):
        """`backoff` steps reset only once a watch proved stable: it delivered an event or stayed
        up for `stable_seconds`. Watches restart at most once per `min_watch_interval` seconds."""
        self.cluster_id = cluster_id
        self._source_factory = source_factory
        self._describe_error = describe_error
        self._label = label
        # Cluster ids already reported down, shared by every kind of a cluster: one line per change.
        self._down = down if down is not None else set()
        self._backoff = tuple(backoff)
        self._stable_seconds = stable_seconds
        self._min_watch_interval = min_watch_interval
        self._stable = False  # the current attempt's watch has proved stable
        self._rv = ""  # the newest resourceVersion the current watch delivered
        self.max_rows = max_rows  # keep only the newest rows of a kind that can be huge (events)
        self.capped = False  # rows older than the newest `max_rows` were left out
        self.state: State = "syncing"
        self.message: str | None = None
        self.rows: dict[str, dict] = {}  # uid -> JSON-ready row
        self._subscribers: list[asyncio.Queue[dict]] = []
        self._retry = asyncio.Event()
        self._task: asyncio.Task | None = None
        self._source: ResourceSource | None = None

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run(), name=f"watch-cache:{self.cluster_id}")

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await self._discard_source()

    def subscribe(self) -> asyncio.Queue[dict]:
        q: asyncio.Queue[dict] = asyncio.Queue()
        q.put_nowait(self._status_message())
        if self.state == "ready":
            for msg in self._snapshot_messages():
                q.put_nowait(msg)
        self._subscribers.append(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[dict]) -> None:
        with contextlib.suppress(ValueError):
            self._subscribers.remove(q)

    async def retry_now(self) -> None:
        self._retry.set()

    # --- loop -----------------------------------------------------------------

    async def _run(self) -> None:
        loop = asyncio.get_running_loop()
        step = 0
        last_error: str | None = None
        while True:
            self._stable = False
            try:
                # While retrying, keep the last failure's reason visible (with Retry in the UI).
                # An absent kind stays absent while it is asked again.
                syncing = None if last_error is None else f"Retrying — {last_error}"
                if self.state != "absent":
                    self._set_state("syncing", syncing)
                try:
                    source = self._source = await self._source_factory()
                except KindNotServed as exc:
                    self._retry.clear()
                    had_rows, self.rows = bool(self.rows), {}
                    self._set_state("absent", exc.message)
                    if had_rows:  # subscribers drop the rows they hold: never stale data
                        for msg in self._snapshot_messages():
                            self._broadcast(msg)
                    step, last_error = 0, None
                    await self._wait_backoff(ABSENT_RECHECK_SECONDS)
                    continue
                if self.state == "absent":
                    self._set_state("syncing", None)
                rv = await self._relist(source)
                last_start: float | None = None
                restarts = 0
                while True:
                    if (
                        last_start is not None
                        and (wait := last_start + self._min_watch_interval - loop.time()) > 0
                    ):
                        await asyncio.sleep(wait)
                    last_start = loop.time()
                    before = rv
                    try:
                        rv = await self._watch(source, rv)
                        restarts = 0  # a watch that ran its course is healthy
                    except Expired:
                        rv = await self._relist(source)
                    except Exception as exc:
                        if isinstance(exc, ClusterUnavailable):
                            raise
                        # A dropped connection or a 5xx: watch again from the last version.
                        rv = self._rv or rv
                        restarts = 0 if rv != before else restarts + 1
                        if restarts > WATCH_RESTARTS:
                            raise
                        logger.info(
                            "watch of cluster %s restarts from %s: %s",
                            self.cluster_id,
                            rv,
                            exc,
                        )
                        await self._wait_backoff(
                            self._backoff[min(max(restarts, 1), len(self._backoff)) - 1]
                        )
            except Exception as exc:  # noqa: BLE001 - _log_down logs it, once per change
                await self._discard_source()
                if self._stable:
                    step = 0
                message = await self._error_message(exc)
                await self._log_down(exc, message)
                self._retry.clear()
                self._set_state("error", message)
                last_error = message
                delay = self._backoff[min(step, len(self._backoff) - 1)]
                step += 1
                await self._wait_backoff(delay)

    async def _cluster_name(self) -> str:
        if self._label is not None:
            with contextlib.suppress(Exception):
                return await self._label()
        return self.cluster_id

    async def _log_down(self, exc: Exception, message: str) -> None:
        """One line when a cluster goes down (the reason, no traceback for a known connectivity
        failure); retries stay quiet."""
        if not isinstance(exc, (ClusterUnavailable, *CONNECTIVITY_ERRORS)):
            # One kind failing on its own (a 403, a bug) is not the cluster going down.
            logger.warning("watch failed for cluster %s", await self._cluster_name(), exc_info=exc)
            return
        if self.cluster_id in self._down:
            return
        self._down.add(self.cluster_id)
        logger.warning("cluster %s is unreachable: %s", await self._cluster_name(), message)

    async def _error_message(self, exc: Exception) -> str:
        if self._describe_error is not None:
            try:
                return await self._describe_error(exc)
            except Exception:  # noqa: BLE001 - a status must still be published
                logger.warning("could not word the watch error for %s", self.cluster_id)
                return "Can't reach this cluster. Check the cluster, then try again."
        return default_watch_error(exc)

    async def _relist(self, source: ResourceSource) -> str:
        # The source converts each page as it arrives, so raw objects are not all held at once.
        built, rv = await source.list(on_item=lambda obj: self._row(source, obj))
        self.rows = {row["uid"]: row for row in built if row is not None}
        was_capped, self.capped = self.capped, False
        self._cap()
        self._set_state("ready", None)
        if self.capped != was_capped:  # a relist while already ready changes no state
            self._broadcast(self._status_message())
        if self.cluster_id in self._down:
            self._down.discard(self.cluster_id)
            logger.info("cluster %s is reachable again", await self._cluster_name())
        for msg in self._snapshot_messages():
            self._broadcast(msg)
        return rv

    async def _watch(self, source: ResourceSource, rv: str) -> str:
        """Apply events until the watch ends normally; return the latest resourceVersion.

        Marks the attempt stable once the watch delivers an event or stays up `stable_seconds`.
        """
        started = asyncio.get_running_loop().time()
        self._rv = rv
        events = source.watch(rv)
        try:
            async for event in events:
                self._stable = True
                rv = self._rv = ((event.object.get("metadata") or {}).get("resourceVersion")) or rv
                self._apply(source, event)
        finally:
            if asyncio.get_running_loop().time() - started >= self._stable_seconds:
                self._stable = True
            aclose = getattr(events, "aclose", None)
            if aclose is not None:
                await aclose()
        return rv

    def _apply(self, source: ResourceSource, event: WatchEvent) -> None:
        if event.type == "DELETED":
            uid = (event.object.get("metadata") or {}).get("uid", "")
            self.rows.pop(uid, None)
            self._broadcast({"type": "delete", "cluster_id": self.cluster_id, "uid": uid})
            return
        if (row := self._row(source, event.object)) is not None:
            self.rows[row["uid"]] = row
            self._broadcast({"type": "upsert", "cluster_id": self.cluster_id, "row": row})
            was_capped = self.capped
            for uid in self._cap():
                self._broadcast({"type": "delete", "cluster_id": self.cluster_id, "uid": uid})
            if self.capped and not was_capped:
                self._broadcast(self._status_message())
        elif (uid := (event.object.get("metadata") or {}).get("uid", "")) in self.rows:
            # The new state can't be read: never keep showing the old row as if it were current.
            del self.rows[uid]
            self._broadcast({"type": "delete", "cluster_id": self.cluster_id, "uid": uid})

    def _cap(self) -> list[str]:
        """Drop the oldest rows beyond `max_rows`; return the uids dropped."""
        if self.max_rows is None or len(self.rows) <= self.max_rows:
            return []
        # shortcut: still O(n) per event at the cap (no sort); upgrade to a heap if that shows up
        excess = len(self.rows) - self.max_rows
        gone = [r["uid"] for r in heapq.nsmallest(excess, self.rows.values(), key=_age_key)]
        for uid in gone:
            del self.rows[uid]
        self.capped = True
        return gone

    async def _discard_source(self) -> None:
        """Release the current source's resources (its API client), if it has any."""
        source, self._source = self._source, None
        aclose = getattr(source, "aclose", None)
        if aclose is None:
            return
        try:
            await aclose()
        except Exception:
            logger.debug("closing the source for cluster %s failed", self.cluster_id, exc_info=True)

    async def _wait_backoff(self, delay: float) -> None:
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(delay):
                await self._retry.wait()

    # --- helpers --------------------------------------------------------------

    def _row(self, source: ResourceSource, obj: dict) -> dict | None:
        try:
            return source.to_row(obj, self.cluster_id).model_dump(mode="json")
        except Exception:
            md = (obj.get("metadata") or {}) if isinstance(obj, dict) else {}
            logger.warning(
                "skipping object %s/%s on cluster %s: could not build its row",
                md.get("namespace"),
                md.get("name"),
                self.cluster_id,
                exc_info=True,
            )
            return None

    def _set_state(self, state: State, message: str | None) -> None:
        if (state, message) == (self.state, self.message):
            return
        self.state, self.message = state, message
        self._broadcast(self._status_message())

    def _status_message(self) -> dict:
        msg = {
            "type": "cluster_status",
            "cluster_id": self.cluster_id,
            "state": self.state,
            "message": self.message,
        }
        if self.capped:
            msg["capped"] = self.max_rows
        return msg

    def _snapshot_messages(self) -> list[dict]:
        rows = list(self.rows.values())
        parts = [
            rows[i : i + SNAPSHOT_PART_SIZE] for i in range(0, len(rows), SNAPSHOT_PART_SIZE)
        ] or [[]]
        return [
            {
                "type": "snapshot",
                "cluster_id": self.cluster_id,
                "rows": part,
                "part": n,
                "last": n == len(parts) - 1,
            }
            for n, part in enumerate(parts)
        ]

    def _broadcast(self, msg: dict) -> None:
        msg = Message(msg)
        for q in self._subscribers:
            q.put_nowait(msg)


def _age_key(row: dict) -> str:
    return str((row.get("columns") or {}).get("last_seen") or row.get("created_at") or "")
