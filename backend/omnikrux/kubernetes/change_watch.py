"""Watches every registered cluster and tells the hub what changed in it, for the change timeline
(X244), also when nobody has OmniKrux open.

In memory only: the `facts` of each object, never the object. What is claimed to be covered is only
what a cluster answered for: a minute without an answer ends the watch, and the hub shows the gap."""

import asyncio
import contextlib
import logging
import random
import secrets
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from itertools import islice
from uuid import uuid4

from kubernetes_asyncio.client import ApiClient

from omnikrux.appkit import HubAnswered, HubUnreachable
from omnikrux.clusters.registry import SOURCE_CLOUD, ClusterInfo
from omnikrux.kube.client import CloudApiClient
from omnikrux.kube.discovery import ApiResource
from omnikrux.kube.http import call_json
from omnikrux.kube.source import KubeResourceSource
from omnikrux.kube.tokens import CloudClusterUnavailable
from omnikrux.kubernetes.changes import MAX_WHAT, Fact, action_of, author, compare, facts
from omnikrux.kubernetes.security import words
from omnikrux.resources.kinds import KindSpec, generic_spec
from omnikrux.watch.source import Expired, WatchEvent

log = logging.getLogger(__name__)

LOOK_SECONDS = 60  # between two looks at the hub's list of clusters
REPORT_SECONDS = 60
PROBE_SECONDS = 60
PROBE_TIMEOUT = 15
ASLEEP = timedelta(minutes=3)  # this long between two probes: nothing here was running
# A watch that ended by itself had sent everything until then. This short, a quiet one is not cut
# by a proxy first, and it does not depend on bookmarks, which not every cluster sends in time.
WATCH_SECONDS = 45
# shortcut: a kind listed again after less than this is not named as unread, so what was made and
# deleted in that time stays unknown; lower it if a minute ever matters.
HOLE = timedelta(minutes=1)
GATHER_SECONDS = 1  # changes made together go out in one report
BASELINES = 2  # clusters read in full at once
BASELINE_SECONDS = 600  # a cluster this slow lets the next one go first
MAX_OBJECTS = 5000  # of one kind
BIG = {"configmaps", "applications", "helmreleases"}  # up to 1 MB or more each
BIG_PAGE = 25  # so that a page of them fits in the app's memory
REFUSED_SECONDS = 600  # until a kind that is forbidden or not installed is tried again
TOO_MANY_SECONDS = 3600
MAX_WAIT = 300
STEADY_SECONDS = 30  # a watch that lived this long was a working one
SETTLE_SECONDS = 5  # a resumed watch first sends what it missed
FLOOD_SECONDS = 600
QUIET_SECONDS = 60  # doubled each time it was sent in the same ten minutes
MAX_SLOTS = 2  # sets of fields of one object that are held apart, the rest together
MAX_WAITING = 5000  # changes kept while the hub does not answer
BATCH = 40  # the longest ones stay under the hub's 5 MB
CLOSE_SECONDS = 1.5
# Tokens and Helm's own records are rewritten all the time, by machines.
SECRETS = "type!=helm.sh/release.v1,type!=kubernetes.io/service-account-token"

WATCHED = [
    ("", "nodes", "Node"),
    ("", "services", "Service"),
    ("", "configmaps", "ConfigMap"),
    ("", "secrets", "Secret"),
    ("apps", "deployments", "Deployment"),
    ("apps", "statefulsets", "StatefulSet"),
    ("apps", "daemonsets", "DaemonSet"),
    ("batch", "cronjobs", "CronJob"),
    ("networking.k8s.io", "ingresses", "Ingress"),
    ("autoscaling", "horizontalpodautoscalers", "HorizontalPodAutoscaler"),
    ("argoproj.io", "applications", "Application"),
    ("kustomize.toolkit.fluxcd.io", "kustomizations", "Kustomization"),
    ("helm.toolkit.fluxcd.io", "helmreleases", "HelmRelease"),
]

NOTHING = "None of the resources in this cluster could be read with its login."

Ident = tuple[str | None, str]  # namespace, name
Change = dict
Report = Callable[[dict], Awaitable[object]]


class _Refused(Exception):
    def __init__(self, status: int) -> None:
        super().__init__(f"HTTP {status}")
        self.status = status


class _TooMany(Exception):
    pass


def _now() -> datetime:
    return datetime.now(UTC)


def _wait(tries: int) -> float:
    return min(MAX_WAIT, 2**tries) * random.uniform(0.5, 1)


class _Kind:
    def __init__(self, group: str, plural: str, kind: str) -> None:
        self.spec: KindSpec = generic_spec(
            ApiResource(group, "v1", plural, kind, True, frozenset(), ()), None
        )
        self.label = kind + ("es" if kind.endswith("s") else "s")
        self.known: dict[Ident, dict[str, Fact] | None] | None = None  # None: never read
        self.heard = _now()  # the last moment everything up to then had arrived
        self.listed = self.heard
        self.absent = False  # not installed
        self.failed = False  # it could not be listed the last time
        self.source: _Source | None = None
        self.odd = False  # some of its objects could not be understood
        self.tries = 0
        self.wait = 0.0  # before the next list

    @property
    def blind(self) -> bool:
        return self.failed or self.odd


class _Source(KubeResourceSource):
    """One kind over the cluster's shared client: never `aclose()` it."""

    def __init__(self, api: ApiClient, kind: _Kind, version: str) -> None:
        super().__init__(api, replace(kind.spec, version=version))
        self._kind = kind
        self._probed = True  # the cluster was asked just before
        self._handed_out_rv = ""  # never the watch cache: it can be behind what is known

    def follow(self):
        return self.watch(self._handed_out_rv)

    async def _get(self, params, timeout, accept="application/json"):
        if self._spec.plural == "secrets":  # without their data, which then never gets here
            shape = "PartialObjectMetadata" + ("" if ("watch", "true") in params else "List")
            accept = f"application/json;as={shape};g=meta.k8s.io;v=v1"
            params = [*params, ("fieldSelector", SECRETS)]
        elif self._spec.plural in BIG:
            params = [(name, BIG_PAGE if name == "limit" else value) for name, value in params]
        if ("watch", "true") in params:
            timeout = (timeout[0], WATCH_SECONDS + 15)  # silent for longer: a dead connection
            params = [(n, WATCH_SECONDS if n == "timeoutSeconds" else v) for n, v in params]
        return await super()._get(params, timeout, accept)

    async def _raise_for_status(self, resp, action: str) -> None:
        if resp.status in (403, 404):
            resp.release()
            raise _Refused(resp.status)
        await super()._raise_for_status(resp, action)

    def _event(self, line: bytes) -> WatchEvent | None:
        event = super()._event(line)
        self._kind.heard = _now()  # bookmarks too, and the end of a watch that timed out
        return event


@dataclass
class _Slot:
    """The last change of one object's same fields: a loop becomes one change now and then."""

    ends: float
    last: float
    pending: Change | None = None
    sent: int = 0  # how often it went quiet since `ends` was set


class _Place:
    """One cluster: its watch, and what the hub still has to hear about it."""

    def __init__(
        self, info: ClusterInfo, connections, report: Report, key: bytes, turns: asyncio.Semaphore
    ) -> None:
        self.info = info
        self._connections = connections
        self._report = report
        self._key = key
        self._turns = turns
        self._kinds = [_Kind(*w) for w in WATCHED]
        self._cloud = info.source == SOURCE_CLOUD
        self._state: str | None = None  # None: not known yet, nothing to report
        self._why: str | None = None
        self._since = self._sure = _now()  # `sure`: the last moment known to be covered
        self._told: set[str] = set()  # kinds that could not be read in some of the current span
        self._holes: set[str] = set()  # readable again, but what happened meanwhile is not known
        self._past: deque[dict] = deque(maxlen=50)  # finished spans the hub has not heard of
        self._outbox: dict[str, Change] = {}
        # By object and action, then by the changed fields (None: all that did not fit).
        self._slots: dict[tuple, dict[frozenset | None, _Slot]] = {}
        self._wake = asyncio.Event()
        self.task = asyncio.create_task(self._work(), name=f"changes-{info.id}")

    async def stop(self) -> None:
        self.task.cancel()
        await asyncio.wait({self.task})

    async def _work(self) -> None:
        async with asyncio.TaskGroup() as group:
            group.create_task(self._watch())
            group.create_task(self._send())

    # The watch

    async def _watch(self) -> None:
        tries = 0
        while True:
            try:
                await self._session()
            except Exception as exc:  # noqa: BLE001 (whatever ended it, the cluster is tried again)
                while isinstance(exc, ExceptionGroup):
                    exc = exc.exceptions[0]
                worked = self._state == "watching" and self._sure > self._since
                tries = 1 if worked else tries + 1
                self._lost(exc)
            await asyncio.sleep(_wait(tries))

    async def _session(self) -> None:
        """One unbroken watch; it ends by raising."""
        api = await self._connections.open_api(self.info.id)
        try:
            self._cloud = self._cloud or isinstance(api, CloudApiClient)
            await self._probe(api)
            async with self._turns, asyncio.timeout(BASELINE_SECONDS):
                for kind in self._kinds:
                    await self._read(api, kind)
            if not any(kind.source for kind in self._kinds):
                await self._probe(api)  # a cluster that went away meanwhile says so itself
                raise CloudClusterUnavailable(NOTHING)
            self._holes.clear()
            self._begin("watching", _now())
            async with asyncio.TaskGroup() as group:
                group.create_task(self._stay_sure(api))
                for kind in self._kinds:
                    group.create_task(self._follow(api, kind))
        finally:
            await api.close()

    async def _probe(self, api: ApiClient) -> None:
        await call_json(api, "GET", "/api", timeout=PROBE_TIMEOUT)

    async def _stay_sure(self, api: ApiClient) -> None:
        """A dead connection is silent, like a quiet cluster: so the cluster is asked."""
        last = _now()
        while True:
            await asyncio.sleep(PROBE_SECONDS)
            began = _now()
            if began - last > ASLEEP:
                raise CloudClusterUnavailable("OmniKrux was asleep, or too busy to watch.")
            last = began
            await self._probe(api)
            self._covered(began)

    def _covered(self, until: datetime) -> None:
        """The cluster answered. Only now are the unreadable kinds settled: in an outage they all
        are, and that says nothing about the time before it. The others are covered until each of
        their watches was last heard: a dead one is silent too."""
        told, blind = self._told, self._blind()
        new = (blind | self._holes) - told
        self._holes.clear()
        heard = [k.heard for k in self._kinds if not (k.absent or k.blind)]
        if not heard:
            raise CloudClusterUnavailable(NOTHING)
        until = max(self._sure, min(until, *heard))
        if new:
            heard = (kind.heard for kind in self._kinds if kind.label in new)
            self._begin("watching", max(self._since, min(self._sure, *heard)))
            self._told |= told | new
        self._sure = until
        back = told - blind
        if back and not new and all(k.listed <= until for k in self._kinds if k.label in back):
            self._begin("watching", until)

    def _blind(self) -> set[str]:
        return {kind.label for kind in self._kinds if kind.blind}

    def _begin(self, state: str, since: datetime, why: str | None = None) -> None:
        if self._state is not None:
            self._past.append(self._span() | {"at": since.isoformat()})
        self._state, self._why = state, why
        self._since = self._sure = since
        self._told = self._blind()
        self._wake.set()

    def _lost(self, exc: Exception) -> None:
        why = words(exc, "watch the cluster", cloud=self._cloud)[:300]
        if self._state == "not_watching":
            self._why = why
        else:
            self._begin("not_watching", self._sure, why)

    async def _read(self, api: ApiClient, kind: _Kind) -> None:
        """List the kind and tell what differs from what is in memory. When it can't be read,
        `kind.source` is None and `kind.wait` says when to try again."""
        kind.source, kind.odd = None, False
        began = _now()
        seen: set[Ident] = set()

        def look(obj: dict):
            seen.add(_ident(obj))
            if len(seen) > MAX_OBJECTS:
                raise _TooMany
            return self._look(kind, obj)

        try:
            version = "v1"
            if group := kind.spec.group:
                served = await call_json(api, "GET", f"/apis/{group}", timeout=PROBE_TIMEOUT)
                version = served["preferredVersion"]["version"]
            source = _Source(api, kind, version)
            found, _ = await source.list(look)
        except Exception as exc:  # noqa: BLE001 (one kind never stops the others)
            status = getattr(exc, "status", None)
            log.debug("%s can't be listed (%s)", kind.spec.plural, type(exc).__name__)
            kind.absent, kind.failed = status == 404, status != 404
            if kind.absent:  # whatever is there later is new
                kind.known, kind.heard = kind.known or {}, began
            if isinstance(exc, _TooMany):
                kind.wait = TOO_MANY_SECONDS
            elif status in (403, 404):
                kind.wait = REFUSED_SECONDS
            else:
                kind.tries += 1
                kind.wait = _wait(kind.tries)
            return
        known, after = kind.known, kind.heard
        kind.known = {ident: fact for ident, fact, _ in found}
        if known is not None and not kind.absent and began - after > HOLE:
            self._holes.add(kind.label)
        kind.heard = kind.listed = began
        kind.source, kind.absent, kind.failed = source, False, False
        for ident, _, change in found:
            self._notice(kind, ident, change, after)
        for ident in (known or {}).keys() - kind.known.keys():
            self._notice(kind, ident, ("deleted", None, []), after)

    async def _follow(self, api: ApiClient, kind: _Kind) -> None:
        while True:
            if kind.source is None:
                await asyncio.sleep(kind.wait)
                await self._read(api, kind)
                continue
            opened, failed = time.monotonic(), None
            # Set while the watch catches up: when is then not known exactly.
            late = _now() - kind.heard > timedelta(seconds=SETTLE_SECONDS)
            after = kind.heard if late else None
            try:
                async with contextlib.aclosing(kind.source.follow()) as events:
                    async for event in events:
                        if time.monotonic() - opened > SETTLE_SECONDS:
                            after = None
                        self._apply(kind, event, after)
            except Exception as exc:  # noqa: BLE001 (the probe decides whether the cluster is lost)
                log.debug("a watch of %s ended (%s)", kind.spec.plural, type(exc).__name__)
                failed = exc
            lived = time.monotonic() - opened
            kind.tries = 0 if lived > STEADY_SECONDS else kind.tries + 1
            kind.wait = _wait(kind.tries) if kind.tries else 0
            steady = lived > STEADY_SECONDS and not isinstance(
                failed, Expired | _Refused | _TooMany
            )
            if failed is None or steady:
                await asyncio.sleep(kind.wait)
            else:
                kind.source = None  # list again

    def _look(self, kind: _Kind, obj: dict):
        """(ident, facts, change): `change` is (action, by, what), or None."""
        ident = _ident(obj)
        new = facts(kind.spec.kind, obj, self._key)
        if new is None:  # what changes in it is not seen, until the kind is listed again
            kind.odd = True
        if kind.known is None:
            return ident, new, None
        if ident not in kind.known:
            return ident, new, ("created", author(obj, []), [])
        old = kind.known[ident]
        what = compare(old, new)
        change = (action_of(what), author(obj, what), what) if what else None
        return ident, old if new is None else new, change

    def _apply(self, kind: _Kind, event: WatchEvent, after: datetime | None) -> None:
        if event.type == "DELETED":
            ident = _ident(event.object)
            if ident in kind.known:
                del kind.known[ident]
                self._notice(kind, ident, ("deleted", None, []), after)
            return
        ident, fact, change = self._look(kind, event.object)
        kind.known[ident] = fact
        self._notice(kind, ident, change, after)
        if len(kind.known) > MAX_OBJECTS:
            raise _TooMany

    # What the hub hears

    def _notice(self, kind: _Kind, ident: Ident, change, after: datetime | None) -> None:
        if change is None:
            return
        action, by, what = change
        at = _now()
        row = {
            "key": uuid4().hex,
            "at": at.isoformat(),
            "after": min(after, at).isoformat() if after else None,
            "action": action,
            "kind": kind.spec.kind,
            "namespace": ident[0],
            "name": ident[1],
            "by": by,
            "what": what,
        }
        slots = self._slots.setdefault((kind.label, ident, action), {})
        fields = frozenset(w["field"] for w in what)
        if fields not in slots and len(slots) >= MAX_SLOTS:
            fields = None
        clock = time.monotonic()
        slot = slots.get(fields)
        if slot is None or (slot.pending is None and clock >= slot.ends):
            slots[fields] = _Slot(clock + FLOOD_SECONDS, clock)
            self._queue(row)
            return
        slot.last = clock
        slot.pending = _merged(slot.pending, row) if slot.pending else row

    def _release(self, *, every: bool = False) -> None:
        """Queue the held changes whose object went quiet or that waited long enough.
        shortcut: a held one is lost when the app is killed, and its time still counts as watched;
        keep them on disk if a repeat within ten minutes ever matters that much."""
        clock = time.monotonic()
        for same, slots in list(self._slots.items()):
            for fields, slot in list(slots.items()):
                over = clock >= slot.ends
                if slot.pending is None:
                    if over:
                        del slots[fields]
                    continue
                quiet = clock - slot.last >= QUIET_SECONDS * 2**slot.sent
                if not (over or quiet or every):
                    continue
                row, slot.pending = slot.pending, None
                slot.sent += 1
                if over:
                    slot.ends, slot.sent = clock + FLOOD_SECONDS, 0
                self._queue(row)
            if not slots:
                del self._slots[same]

    def _queue(self, row: Change) -> None:
        self._outbox[row["key"]] = row
        if len(self._outbox) > MAX_WAITING:
            lost = self._outbox.pop(next(iter(self._outbox)))
            self._uncover(datetime.fromisoformat(lost["at"]))
        self._wake.set()

    def _uncover(self, until: datetime) -> None:
        """Changes up to `until` are lost, so nothing not yet reported may claim that time."""
        self._past.clear()
        if self._state == "watching":
            self._since = max(self._since, until)
            self._sure = max(self._sure, self._since)

    def _span(self) -> dict:
        watching = self._state == "watching"
        return {
            "state": self._state,
            "since": self._since.isoformat(),
            "at": (self._sure if watching else _now()).isoformat(),
            "why": self._why,
            "blind": sorted(self._told) if watching else [],
        }

    async def _send(self) -> None:
        while True:
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(REPORT_SECONDS):
                    await self._wake.wait()
                    await asyncio.sleep(GATHER_SECONDS)
            self._wake.clear()
            self._release()
            if not await self.flush():
                await asyncio.sleep(REPORT_SECONDS)

    async def flush(self, *, last: bool = False) -> bool:
        """Send all there is; False when the hub does not take it now, and it is kept."""
        if last:
            self._release(every=True)
        if self._state is None:
            return True
        while batch := dict(islice(self._outbox.items(), BATCH)):
            # No time counts as watched before every change in it is at the hub.
            span = self._span()
            if not await self._post(span | {"at": span["since"]}, list(batch.values())):
                return False
            for key in batch:
                self._outbox.pop(key, None)
        for span in [*self._past, self._span()]:
            if not await self._post(span, []):
                return False
            if self._past and self._past[0] is span:
                self._past.popleft()
        return True

    async def _post(self, watch: dict, changes: list[Change]) -> bool:
        place = {"kind": "cluster", "id": self.info.id, "name": self.info.name[:300]}
        try:
            await self._report({"place": place, "watch": watch, "changes": changes})
        except HubUnreachable:
            return False
        except HubAnswered as exc:
            if exc.status in (401, 403, 404, 408, 429) or exc.status >= 500:
                # 404: a hub from before the timeline.
                log.debug("the hub does not take change reports now (HTTP %s)", exc.status)
                return False
            log.warning("the hub refused %d changes (HTTP %s)", len(changes), exc.status)
            if changes:
                self._uncover(_now())
        except Exception as exc:  # noqa: BLE001 (a report never stops the watch)
            log.warning("a change report failed (%s)", type(exc).__name__)
            return False
        return True


def _ident(obj: dict) -> Ident:
    meta = obj["metadata"]
    return meta.get("namespace"), meta["name"]


def _merged(first: Change, last: Change) -> Change:
    both = {w["field"]: w for w in first["what"]}
    for w in last["what"]:
        w = w | {"before": both.get(w["field"], w)["before"]}
        if w["before"] == w["after"]:  # it went back and forth
            w["before"] = w["after"] = None
        both[w["field"]] = w
    what = list(both.values())
    if len(what) > MAX_WHAT:
        what[MAX_WHAT - 1 :] = [{"field": "more settings", "before": None, "after": None}]
    by = last["by"] if last["by"] == first["by"] else None
    return last | {"after": first["after"], "by": by, "what": what}


class ChangeWatch:
    def __init__(self, connections, clusters, report: Report) -> None:
        """`report(body)`: sends one report to the hub's `/internal/changes`."""
        self._connections = connections
        self._clusters = clusters
        self._report = report
        self._key = secrets.token_bytes(32)  # of the digests; it never leaves this process
        self._turns = asyncio.Semaphore(BASELINES)
        self._places: dict[str, _Place] = {}
        self._wake = asyncio.Event()
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self._loop(), name="change-watch")

    def clusters_changed(self) -> None:
        self._wake.set()

    async def forget(self, cluster_id: str) -> None:
        if place := self._places.pop(cluster_id, None):
            await place.stop()

    async def close(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        places = list(self._places.values())
        self._places.clear()
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(CLOSE_SECONDS):
                await asyncio.gather(*(p.stop() for p in places))
                await asyncio.gather(*(p.flush(last=True) for p in places))

    async def _loop(self) -> None:
        while True:
            try:
                await self._look()
            except Exception as exc:  # noqa: BLE001 (the hub is away: keep watching what is known)
                log.info("the cluster list couldn't be read (%s)", type(exc).__name__)
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(LOOK_SECONDS):
                    await self._wake.wait()
            self._wake.clear()

    async def _look(self) -> None:
        infos = {info.id: info for info in await self._clusters.list()}
        for cluster_id in self._places.keys() - infos.keys():
            await self.forget(cluster_id)
        for cluster_id, info in infos.items():
            place = self._places.get(cluster_id)
            if place is not None and not place.task.done():
                place.info = info
                continue
            self._places[cluster_id] = _Place(
                info, self._connections, self._report, self._key, self._turns
            )
