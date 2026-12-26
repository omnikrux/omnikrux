"""IncidentWatch (X196): about every 15 seconds, compare what fires with the open incidents.

It opens one incident per firing target (the database holds the target, so two loops never open
two), writes on the timeline what the target does, closes the ones back to OK for 30 minutes
that nobody took, and tells who is on call, one step at a time: Primary, then Secondary, then a
critical bell notice. Each step is stored before its message goes out, so a restart neither
forgets a step nor starts over (a crash while sending may repeat one message). The engine is
not changed: this reads the stored states, as the alerts overview does."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from itertools import pairwise
from typing import TYPE_CHECKING, Any

from omnikrux.appkit import HubAnswered, HubUnreachable
from omnikrux.monitoring.alerts.api import read_overview, shown_state
from omnikrux.monitoring.alerts.silences import matches
from omnikrux.monitoring.checks.store import CHAIN, GAP, SAID, clean, clock, overdue
from omnikrux.monitoring.checks.store import KEY as CHECK
from omnikrux.monitoring.incidents.instructions import instructions_for, with_instructions
from omnikrux.monitoring.incidents.store import (
    IncidentSettings,
    IncidentStore,
    down_seconds,
    line,
    proof_out,
)
from omnikrux.monitoring.models import CheckRow, IncidentRow, ServerRow, now, utc
from omnikrux.monitoring.servers.store import KEY as SERVER
from omnikrux.monitoring.servers.store import KINDS

if TYPE_CHECKING:
    from omnikrux.monitoring.services import MonitoringServices

log = logging.getLogger(__name__)

EVERY_SECONDS = 15.0
SETTLE = timedelta(minutes=30)  # back to OK (or the rule gone) this long with nobody on it
RETRY = timedelta(seconds=30)  # a failed message is tried once more after this
PRUNE_EVERY = timedelta(hours=1)
TRIES = 2
STOPPED = ("ok", "silenced", "gone")  # the steps wait while the target is in one of these
NOT_TOLD = "Nobody was told: it was opened without telling the person on call"
NO_CHANNEL = "Nobody is told yet: choose a channel in the incident settings"
AUTO_OK = "Closed by itself: back to OK and nobody had taken it"
AUTO_GONE = "Closed by itself: the alert rule was deleted and nobody had taken it"
WAIT = object()  # `_behind`: not decided yet
WAIT_AT_MOST = timedelta(seconds=90)  # then it opens its own: a failure is never hidden longer
ERRORS = 10  # different errors kept on one incident
DOWN, ENDS = "", ":cert"  # a check's incident keys: the site down, its certificate ending
AUTO_GONE_CHECK = "Closed by itself: the check was deleted or paused and nobody had taken it"
ALSO_MOST = 20  # names in the "Also down" line
ROLE = {1: "Primary", 2: "Secondary"}
AUTO_GONE_SERVER = "Closed by itself: the server was deleted or paused, or the limit turned off, and nobody had taken it"
ASK_HUB_EVERY = timedelta(minutes=1)  # servers report through the hub: judged only while it answers
OVER = timedelta(minutes=10)  # a server's number this long over its limit opens, under it closes
FRESH = timedelta(minutes=3)  # a newer sample than this, or the server's numbers are not judged
HOLE = timedelta(seconds=150)  # two samples further apart: a gap (as the history draws it)
SAYS = {
    "memory": "Memory on {name} is {v:.0f}% used (limit {limit}%)",
    "cpu": "Processor on {name} is {v:.0f}% busy (limit {limit}%)",
    "temperature": "Temperature on {name} is {v:.0f} °C (limit {limit} °C)",
}


def over(samples: list, kind: str, limit: float, at: datetime) -> tuple[str | None, float | None]:
    """firing when every sample of the last 10 minutes is at or over the limit, ok when every one
    is under it, else None (no change). A gap, an unknown number or old samples judge nothing."""
    before = [s for s in samples if utc(s.at) <= at - OVER]  # type: ignore[operator]
    if not before or at - utc(samples[-1].at) > FRESH:  # type: ignore[operator]
        return None, None
    run = [before[-1], *samples[len(before) :]]
    values = [getattr(s, kind) for s in run]
    holes = any(utc(b.at) - utc(a.at) > HOLE for a, b in pairwise(run))  # type: ignore[operator]
    if None in values or holes:
        return None, None
    seen = "firing" if min(values) >= limit else "ok" if max(values) < limit else None
    return seen, values[-1]


def server_words(kind: str, row: ServerRow, limit: float, value: float | None, at: datetime):
    """The title and the first line of a server's incident: the server and the number."""
    if kind == "silent":
        last = utc(row.last_at) or at
        minutes = int((at - last).total_seconds() // 60)
        return (
            f"{row.name} has not reported for {minutes} minutes",
            f"No report since {clock(last)}.",
        )
    if kind == "disk":
        disks = json.loads(row.latest).get("disks") or []
        full = max(disks, key=lambda d: (d["used"] or 0) / (d["total"] or 1), default=None)
        where = f" {full['mount']}" if full else ""
        title = f"Disk{where} on {row.name} is {value:.0f}% full (limit {limit}%)"
    else:
        title = SAYS[kind].format(name=row.name, v=value, limit=limit)
    return title, "Over the limit for 10 minutes."


def span(seconds: float) -> str:
    minutes = max(1, int(seconds // 60))
    if minutes < 120:
        return f"{minutes} minute{'' if minutes == 1 else 's'}"
    return f"{minutes // 60} h {minutes % 60} min"


def proof_of(check: CheckRow) -> dict:
    """What a check's incident freezes when it opens. Text is cleaned again here: it may come
    from a site, and an older row was stored before it was cleaned."""
    web = check.kind == "web"
    return {
        "error": clean(check.last_error),
        "status": check.last_status if web else None,
        "last_ok_at": utc(check.last_ok_at),
        "failing_since": utc(check.state_since),
        "tries": check.fails if web else None,
        "ended_at": None,
        "errors": [clean(check.last_error)],
    }


def with_proof(row: IncidentRow, **more) -> str | None:
    """The stored proof with `more` changed; None when it has none (nothing is made up)."""
    if not row.proof:
        return None
    return json.dumps({**json.loads(row.proof), **more}, default=datetime.isoformat)


def first_step(settings: IncidentSettings, at: datetime, tell: bool = True) -> tuple[dict, list]:
    """The telling columns of a new incident, and the line that says why nobody is told."""
    if not tell:
        return {"step": 3}, [line("", at, "not_told", NOT_TOLD)]
    if settings.channel_id is None:
        return {"step": 3}, [line("", at, "not_told", NO_CHANNEL)]
    return {"step": 0, "next_at": at}, []


def hm(moment: datetime, near: datetime | None = None) -> str:
    """A time with its zone (the text is written once for everybody); with the date when `near`
    is on another day."""
    if near is not None and moment.date() != near.date():
        return clock(moment)
    return f"{moment:%H:%M} UTC"


def web_words(ok_at, since, error) -> str:
    fine = f"Last fine {hm(utc(ok_at), utc(since))}." if ok_at else "Never fine yet."
    return f"{fine} Failing since {hm(utc(since))}: {error}."


def proof_words(row: IncidentRow) -> str | None:
    """The proof in a line for a message: what failed, and for a site when it last worked."""
    proof = proof_out(row) if row.proof else None
    if proof is None or not proof.error:
        return None
    if proof.tries is None:  # a job: its error already says when it last called
        return clean(proof.error)
    return web_words(proof.last_ok_at, proof.failing_since, clean(proof.error))


ALSO_BACK = "The others are back"


class IncidentWatch:
    def __init__(
        self,
        services: MonitoringServices,
        store: IncidentStore,
        *,
        enabled: bool = True,
        clock: Callable[[], datetime] = now,
    ):
        self._services = services
        self._store = store
        self.enabled = enabled
        self._clock = clock
        self._task: asyncio.Task | None = None
        self._pruned_at: datetime | None = None
        self._on_call: tuple[dict | None, str | None] | None = None
        self._channels: dict[str, dict] | None = None
        self._paused: set[str] = (
            set()
        )  # checks and servers paused now (other gone ones are deleted)
        self._asked_at: datetime | None = None
        self._told_at: datetime | None = None  # the change timeline, once a minute
        self._waiting: dict[str, datetime] = {}  # check id: when its wait began (this round)
        self._waited: dict[str, datetime] = {}  # the same, from the round before
        self._heard_at: datetime | None = None  # the hub's last answer, None after it gave none
        self._listening_since: datetime | None = None
        self._servers_firing: list[tuple[str, str, ServerRow, float, float | None]] = []

    def start(self) -> None:
        if self._task is None or self._task.done():
            loop = self._loop() if self.enabled else self._housekeeping()
            self._task = asyncio.create_task(loop, name="omnikrux-incident-watch")

    async def _housekeeping(self) -> None:
        while True:  # the engine is off: nothing is judged, but nothing may grow for ever
            try:
                await self.housekeep(self._clock())
            except Exception:
                log.exception("The clean-up failed this round; it tries again")
            await asyncio.sleep(PRUNE_EVERY.total_seconds())

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def _loop(self) -> None:
        while True:
            try:
                await self.tick(self._clock())
            except Exception:
                log.exception("The incident watch failed this round; it tries again")
            await asyncio.sleep(EVERY_SECONDS)

    async def tick(self, at: datetime) -> None:
        self._on_call = self._channels = None  # read at most once a round, when needed
        settings = await self._store.settings()
        await self._hear(at)
        states, overview, rules = await self._look(at)
        watched = await self._store.watched()
        held = {r.holds for r in watched}
        await self._open_new(at, settings, states, overview, rules, held)
        await self._open_checks(at, settings, held)
        await self._open_servers(at, settings, held)
        await self._note_errors(watched, at)
        for row in watched:
            await self._follow(row, at, states)
        for row in await self._store.watched():
            await self._tell(row, at, settings)
        await self.housekeep(at)
        await self._tell_timeline(at)

    async def _tell_timeline(self, at: datetime) -> None:
        """The servers' changes and watched times, to the hub's change timeline."""
        hub = self._services.hub
        if hub is None or (self._told_at is not None and at - self._told_at < ASK_HUB_EVERY):
            return
        self._told_at = at
        servers = self._services.servers
        await servers.changes.send(hub, await servers.list(), at)

    async def housekeep(self, at: datetime) -> None:
        """Old closed incidents and server samples go once an hour (also with the engine off)."""
        if self._pruned_at is None or at - self._pruned_at >= PRUNE_EVERY:
            self._pruned_at = at
            await self._store.prune(at)
            await self._services.servers.thin(at)

    # What the targets do

    async def _hear(self, at: datetime) -> None:
        """The rule of job checks (M23): servers are judged silent only right after the hub
        answered, and after a gap only once every program has had the time to try again."""
        hub = self._services.hub
        if hub is None or (self._asked_at is not None and at - self._asked_at < ASK_HUB_EVERY):
            return
        if not await self._services.servers.list():
            return  # nothing to judge: no call at all
        self._asked_at = at
        try:
            await hub.call("GET", "/internal/public-address")
        except HubUnreachable:
            self._heard_at = None
            return
        except HubAnswered:  # the hub answered, with an error: it is listening
            pass
        if self._heard_at is None or at - self._heard_at >= GAP:
            self._listening_since = at
        self._heard_at = at
        await self._services.servers.judge(at, self._listening_since)  # type: ignore[arg-type]

    async def _look_servers(self, at: datetime, states: dict) -> None:
        """Five keys per server. While it is silent only `silent` changes: the others stay."""
        self._servers_firing = []
        recent = await self._services.servers.recent(at - OVER - FRESH)
        for row in await self._services.servers.list():
            keys = [f"{SERVER}{row.id}:{k}" for k in KINDS]
            if row.paused:
                self._paused.update(keys)
                states.update(dict.fromkeys(keys, "gone"))
                continue
            limits = json.loads(row.limits)
            quiet = await self._services.quiet.for_check(at, row.name) is not None
            for key, kind in zip(keys, KINDS, strict=True):
                limit = limits.get("silent_minutes" if kind == "silent" else kind)
                value = None
                if limit is None:
                    seen = "gone"
                elif kind == "silent":
                    seen = {"silent": "firing", "ok": "ok"}.get(row.state)
                elif row.state == "silent":
                    seen = None
                else:
                    seen, value = over(recent.get(row.id, []), kind, limit, at)
                if seen == "firing" and quiet:  # a quiet window: nobody is told, nothing opens
                    seen = "silenced"
                states[key] = seen
                if seen == "firing":
                    self._servers_firing.append((key, kind, row, limit, value))

    async def _look(self, at):
        """Each target's state for incidents: firing, silenced (every firing series muted), ok,
        cant_check, gone (its rule deleted or leaving), or None (pending: no change)."""
        alerts = self._services.alerts
        overview = await read_overview(self._services, at)
        firing = {f.target_id: f for f in overview.firing}
        rules = {r.id: r for r in await alerts.list_rules()}
        states: dict[str, str | None] = {}
        self._paused = set()
        for key, check in (await self._services.checks.states()).items():
            quiet = await self._services.quiet.for_check(at, check.name)
            # two keys: a site that is down and a certificate that ends soon are two incidents
            main, cert = f"{key}{DOWN}", f"{key}{ENDS}"
            if check.paused:
                self._paused.update((main, cert))
            if check.paused or overdue(check, at):  # nobody looked lately: not fine, not known
                gone = "gone" if check.paused else "cant_check"
                states[main] = states[cert] = gone
                continue
            states[main] = (
                "firing" if check.state == "failing" else "ok" if check.state != "new" else None
            )
            states[cert] = (
                "firing" if check.state == "cert_soon" else "ok" if check.state == "ok" else None
            )
            if quiet is not None:  # a quiet window: still failing, but nobody is told
                for k in (main, cert):
                    if states[k] == "firing":
                        states[k] = "silenced"
        await self._look_servers(at, states)
        for target in await alerts.targets():
            rule = rules.get(target.rule_id)
            if rule is None or target.leaving:
                states[target.id] = "gone"
                continue
            shown = shown_state(target, rule)
            if shown == "firing":
                f = firing.get(target.id)
                muted = f is not None and f.instances and f.silenced >= f.instances
                states[target.id] = "silenced" if muted else "firing"
            elif shown in ("ok", "pending"):
                states[target.id] = "ok" if shown == "ok" else None
            else:  # paused, unreachable, error, no data, waiting, not applied: never read as OK
                states[target.id] = "cant_check"
        return states, overview, rules

    async def _open_new(self, at, settings, states, overview, rules, held) -> None:
        if settings.open_for == "none":
            return
        allowed = ("critical",) if settings.open_for == "critical" else ("critical", "warning")
        for f in overview.firing:
            rule = rules.get(f.rule_id)
            if (
                f.severity not in allowed
                or states.get(f.target_id) != "firing"
                or rule is None
                or rule.paused
                or f.target_id in held
            ):
                continue
            fired = f"The alert fired: {f.summary}" if f.summary else "The alert fired"
            await self._start(
                at, settings, f.rule_name, f.severity, f.target_id, fired, f.rule_id, f.project_name
            )

    async def _open_checks(self, at, settings, held) -> None:
        """An incident for each check that fails or whose certificate ends soon. A check reached
        through another that is down is written on that one's incident instead (parents first)."""
        if settings.open_for == "none":
            return
        checks = await self._services.checks.states()
        inside: dict[str, list[CheckRow]] = {}  # an incident's id: the checks written on it
        self._waited, self._waiting = self._waiting, {}
        for key, check in sorted(checks.items(), key=lambda kv: self._depth(checks, kv[1])):
            if check.paused or check.state not in ("failing", "cert_soon") or overdue(check, at):
                continue  # overdue: nobody has looked lately, a stored answer is old
            if await self._services.quiet.for_check(at, check.name) is not None:
                continue  # a quiet window names it: no incident
            if key + (DOWN if check.state == "failing" else ENDS) in held:
                continue
            if check.state == "failing":
                title, severity, key = check.name, check.severity, key + DOWN
                first = self._first_words(check)
            else:
                ends = utc(check.cert_ends_at) or now()
                key += ENDS
                title = f"{check.name}: the certificate ends on {ends:%Y-%m-%d}"  # type: ignore[str-format]
                severity, first = "warning", f"The certificate ends on {clock(ends)}."  # type: ignore[arg-type]
            if severity == "warning" and settings.open_for == "critical":
                continue
            if check.state == "failing" and check.through_id:
                where = await self._behind(check, checks, at)
                if where is WAIT:
                    continue
                if where is not None:
                    inside.setdefault(where.id, []).append(check)
                    continue
            proof = proof_of(check) if check.state == "failing" else None
            await self._start(
                at,
                settings,
                title,
                severity,
                key,
                first,
                proof=proof and json.dumps(proof, default=datetime.isoformat),
            )
        for id, found in inside.items():
            await self._also_down(id, found, at)
        stood = any(c.state == "failing" and c.through_id for c in checks.values())
        for row in (
            () if stood else await self._store.watched()
        ):  # the children came back: the last line is old
            if (
                row.closed_at is None
                and (row.target_id or "").startswith(CHECK)
                and row.id not in inside
            ):
                last = [e for e in await self._store.events(row.id) if e.kind == "also_down"]
                if last and last[-1].text != ALSO_BACK:
                    await self._store.add(line(row.id, at, "also_down", ALSO_BACK))

    @staticmethod
    def _first_words(check: CheckRow) -> str:
        since = hm(utc(check.state_since))  # type: ignore[arg-type]
        if check.kind == "job":
            if check.last_error == SAID:
                return "The job said that it failed."
            return (
                f"Last call {hm(utc(check.last_at), utc(check.state_since))}. Expected by {since}."  # type: ignore[arg-type]
            )
        return web_words(check.last_ok_at, check.state_since, clean(check.last_error))

    @staticmethod
    def _depth(checks: dict[str, CheckRow], check: CheckRow) -> int:
        depth, cur = 0, check.through_id
        while cur and depth < CHAIN and (above := checks.get(CHECK + cur)) is not None:
            depth, cur = depth + 1, above.through_id
        return depth

    async def _behind(self, check: CheckRow, checks: dict[str, CheckRow], at: datetime):
        """The open incident this failing check is written on, WAIT while what it is reached
        through may still turn out to be down (or just came back and this one has not looked
        since), or None: not certain, so it opens its own."""
        cur = check.through_id
        for _ in range(CHAIN):
            above = checks.get(CHECK + cur) if cur else None
            if (
                above is None
                or above.paused
                or overdue(above, at)
                or await self._services.quiet.for_check(at, above.name) is not None
            ):
                return None
            if above.state != "failing":
                since, looked = utc(check.state_since), utc(above.last_at)
                back = utc(above.state_since) if above.state in ("ok", "cert_soon") else None
                unlooked = looked is None or looked < since or above.fails > 0  # type: ignore[operator]
                after = (  # a job is not looked at: it calls in, so it never waits for a look
                    check.kind == "web"
                    and back is not None
                    and (utc(check.last_at) or since) < back  # type: ignore[operator]
                )
                if not (unlooked or after):
                    return None
                began = self._waiting[check.id] = self._waited.get(check.id, at)
                return WAIT if at - began < WAIT_AT_MOST else None
            held = await self._store.holding(CHECK + above.id + DOWN)
            if held is not None:
                return held
            cur = above.through_id
        return None

    async def _also_down(self, id: str, found: list[CheckRow], at: datetime) -> None:
        """One line on the incident: who else is down behind it. A new line only on a change."""
        found = sorted(found, key=lambda c: (c.name, c.id))
        names = "; ".join(f"{c.name}, since {hm(utc(c.state_since))}" for c in found[:ALSO_MOST])  # type: ignore[str-format]
        more = f" and {len(found) - ALSO_MOST} more" if len(found) > ALSO_MOST else ""
        text = f"Also down: {names}{more}"
        last = [e for e in await self._store.events(id) if e.kind == "also_down"]
        if not last or last[-1].text != text[:2000]:
            await self._store.add(line(id, at, "also_down", text))

    async def _note_errors(self, watched: list[IncidentRow], at: datetime) -> None:
        """A different error later on the same failure is a line on the timeline: the proof
        keeps the first one."""
        checks = None
        for row in watched:
            if not row.proof or row.closed_at is not None:
                continue
            checks = checks or await self._services.checks.states()
            check = checks.get(row.target_id or "")
            proof = json.loads(row.proof)
            error = clean(check.last_error) if check is not None else None
            seen = proof.get("errors") or [
                proof.get("latest")
            ]  # `latest`: rows of an earlier build
            if (
                check is None
                or check.state != "failing"
                or not error
                or error in seen
                or len(seen) >= ERRORS
            ):
                continue
            new = with_proof(row, errors=[*seen, error])
            if await self._store.change(
                row.id,
                {"proof": new},
                line(row.id, at, "note", f"Now: {error}"),
                proof=row.proof,
            ):
                row.proof = new

    async def _open_servers(self, at, settings, held) -> None:
        """Silent is critical, a number over its limit a warning."""
        if settings.open_for == "none":
            return
        for key, kind, row, limit, value in self._servers_firing:
            severity = "critical" if kind == "silent" else "warning"
            if key in held or (severity == "warning" and settings.open_for == "critical"):
                continue
            title, first = server_words(kind, row, limit, value, at)
            await self._start(at, settings, title, severity, key, first)

    async def _start(
        self,
        at,
        settings,
        title,
        severity,
        target_id,
        first,
        rule_id=None,
        project_name=None,
        proof=None,
    ) -> None:
        telling, lines = first_step(settings, at)
        row = IncidentRow(
            id="",
            title=title[:200],
            severity=severity,
            opened_at=at,
            rule_id=rule_id,
            target_id=target_id,
            project_name=project_name,
            by_hand=False,
            holds=target_id,
            proof=proof,
            seen="firing",
            seen_since=at,
            tries=0,
            **telling,
        )
        await self._store.open(row, [line("", at, "fired", first), *lines])

    async def _follow(self, row: IncidentRow, at: datetime, states: dict) -> None:
        if row.target_id is None:
            return
        seen = states.get(row.target_id, "gone")
        if seen is None:
            return
        if row.closed_at is not None:
            if seen in ("ok", "gone"):  # OK once (or gone): a new incident may open for it
                await self._store.change(row.id, {"holds": None}, holds=row.holds)
            return
        if seen != row.seen:
            kind, text = await self._words(row, seen, at)
            changes = {"seen": seen, "seen_since": at}
            if (
                seen in ("ok", "firing", "silenced") and row.proof
            ):  # when it stopped being down, or again
                ended = proof_out(row).ended_at  # type: ignore[union-attr]
                changes["proof"] = with_proof(row, ended_at=(ended or at) if seen == "ok" else None)
            if await self._store.change(
                row.id,
                changes,
                line(row.id, at, kind, text),
                seen=row.seen,
                closed_at=None,
            ):
                row.seen, row.seen_since = seen, at
                row.proof = changes.get("proof", row.proof)
        server = row.target_id.startswith(SERVER)  # its own 10 minutes are already waited
        # except a silent one: a link that drops out now and then must not page each time
        settle = timedelta(0) if server and not row.target_id.endswith(":silent") else SETTLE
        if row.seen in ("ok", "gone") and not row.taken_by and at - utc(row.seen_since) >= settle:  # type: ignore[operator]
            text = AUTO_OK if row.seen == "ok" else AUTO_GONE
            if row.seen == "gone" and row.target_id.startswith(CHECK):
                text = AUTO_GONE_CHECK
            if row.seen == "gone" and server:
                text = AUTO_GONE_SERVER
            if (proof := proof_out(row)) and proof.failing_since and proof.ended_at:
                text += f". From the first failure to the end: {span(down_seconds(proof, at))}."
            await self._store.change(
                row.id,
                {"closed_at": at, "holds": None, "next_at": None},
                line(row.id, at, "closed", text),
                taken_by=None,
                closed_at=None,
                seen=row.seen,
            )

    async def _words(self, row: IncidentRow, seen: str, at: datetime) -> tuple[str, str]:
        if seen == "ok":
            return "ok", "Back to OK"
        if seen == "cant_check":
            if (row.target_id or "").startswith(CHECK):
                return (
                    "cant_check",
                    "Nobody has looked at the website lately, so it may still be failing",
                )
            return "cant_check", "Can't check the alert now, so it may still be firing"
        if seen == "gone":
            if (row.target_id or "").startswith(SERVER):
                if row.target_id in self._paused:
                    return "rule_deleted", "The server was paused"
                return "rule_deleted", "The server was deleted, or its limit turned off"
            if (row.target_id or "").startswith(CHECK):
                paused = row.target_id in self._paused
                return "rule_deleted", "The check was paused" if paused else "The check was deleted"
            return "rule_deleted", "The alert rule was deleted, or no longer checks here"
        if seen == "firing":
            if row.seen == "silenced":
                return "silence_ended", "The silence ended and it still fires"
            return "firing_again", "Firing again"
        names = await self._silenced_by(row.target_id or "", at)
        return "silenced", f"Silenced by {', '.join(names)}" if names else "Silenced"

    async def _silenced_by(self, target_id: str, at: datetime) -> list[str]:
        """Who made the silences that mute its firing series (names, never an address)."""
        if target_id.startswith(CHECK):  # a check: the quiet window that names it
            check = (await self._services.checks.states()).get(target_id.removesuffix(ENDS))
            w = check and await self._services.quiet.for_check(at, check.name)
            return [f"quiet window {w.title}"] if w else []
        if target_id.startswith(SERVER):
            server = await self._services.servers.get(target_id[len(SERVER) :].split(":")[0])
            w = server and await self._services.quiet.for_check(at, server.name)
            return [f"quiet window {w.title}"] if w else []
        active = await self._services.silences.active(at)
        series = [
            i for i in await self._services.alerts.instances(target_id) if i.state == "firing"
        ]
        return sorted(
            {s.created_by.split("@")[0] for s in active for i in series if matches(s, i.labels)}
            - {""}
        )

    # Telling who is on call

    async def _tell(self, row: IncidentRow, at: datetime, settings: IncidentSettings) -> None:
        while (
            row.step < 3
            and row.closed_at is None
            and not row.taken_by
            and row.seen not in STOPPED
            and row.next_at is not None
            and utc(row.next_at) <= at  # type: ignore[operator]
        ):
            if not await self._step(row, at, settings):
                return

    async def _step(self, row: IncidentRow, at: datetime, settings: IncidentSettings) -> bool:
        """Do the next step; True when the one after it is due at once."""
        step = row.step + 1
        was = {"step": row.step, "sending": row.sending, "tries": row.tries}
        if step == 3:
            return await self._bell(row, at, was)
        person, problem = await self._who_is_on_call()
        if problem is not None:  # straight to the bell notice
            return await self._done(row, at, was, 2, line(row.id, at, "not_told", problem))
        who = (person or {}).get(ROLE[step].lower())
        if not isinstance(who, dict) or not who.get("id") or not isinstance(who.get("name"), str):
            text = f"Nobody is {ROLE[step]} on call now, so the next step goes on"
            return await self._done(row, at, was, step, line(row.id, at, "not_told", text))
        name = who["name"][:200]
        if step == 2 and who["id"] == row.first_id:
            text = f"Secondary is {name}, who was already told, so the next step goes on"
            return await self._done(row, at, was, step, line(row.id, at, "not_told", text))
        claim = {"sending": step, "tries": row.tries + 1, "next_at": at + RETRY}  # a lease
        if step == 1:
            claim |= {"first_id": who["id"], "first_name": name}
        # taken or closed since this round read it (each send may take 10 s): nobody is told
        if not await self._store.change(row.id, claim, **was, taken_by=None, closed_at=None):
            return False  # another loop has it, or it changed
        for key, value in claim.items():
            setattr(row, key, value)
        was = {"step": row.step, "sending": step, "tries": row.tries}
        told, why = await self._send(row, settings, step, who["id"], name)
        if told is not None:
            extra = {"first_at": at} if step == 1 else {}
            return await self._done(
                row,
                at,
                was,
                step,
                line(row.id, at, "told", await self._told_words(told, name, settings)),
                wait=settings.wait_minutes,
                extra=extra,
            )
        if row.tries < TRIES:
            await self._store.change(row.id, {"next_at": at + RETRY}, **was)
            row.next_at = at + RETRY
            return False
        text = f"Could not tell {name}: {why}"
        return await self._done(row, at, was, step, line(row.id, at, "not_told", text))

    async def _bell(self, row: IncidentRow, at: datetime, was: dict) -> bool:
        hub = self._services.hub
        if hub is None:
            text = "No notice in the bell: this Monitoring runs without the hub"
            return await self._done(row, at, was, 3, line(row.id, at, "not_told", text))
        lease = {"sending": 3, "tries": row.tries + 1, "next_at": at + RETRY}
        if not await self._store.change(row.id, lease, **was, taken_by=None, closed_at=None):
            return False
        row.sending, row.tries, row.next_at = 3, row.tries + 1, at + RETRY
        was = {"step": row.step, "sending": 3, "tries": row.tries}
        body = {
            "app": "monitoring",
            "title": with_instructions(
                f"Nobody has answered: {row.title}",
                await instructions_for(self._services, row),
                proof_words(row),
            ),
            "when": at.isoformat(),
            "link": self._link(row),
            "level": "critical",
            "bell_only": True,
        }
        try:
            await hub.call("POST", "/internal/notify", body)
        except (HubUnreachable, HubAnswered) as exc:
            if row.tries < TRIES:
                await self._store.change(row.id, {"next_at": at + RETRY}, **was)
                row.next_at = at + RETRY
                return False
            text = f"Could not post the notice in the bell: {_reason(exc)}"
            return await self._done(row, at, was, 3, line(row.id, at, "not_told", text))
        text = "Nobody has answered: a notice is in the bell"
        return await self._done(row, at, was, 3, line(row.id, at, "told", text))

    async def _done(
        self,
        row: IncidentRow,
        at: datetime,
        was: dict,
        step: int,
        written,
        *,
        wait: int | None = None,
        extra: dict | None = None,
    ) -> bool:
        """The step is finished: the next is due after `wait` minutes, or at once."""
        due = None if step >= 3 else at + timedelta(minutes=wait or 0)
        values = {"step": step, "sending": None, "tries": 0, "next_at": due, **(extra or {})}
        if not await self._store.change(row.id, values, written, **was):
            return False
        for key, value in values.items():
            setattr(row, key, value)
        return wait is None

    def _link(self, row: IncidentRow) -> str:
        return f"/#/monitoring/incidents/{row.id}"

    async def _send(
        self, row: IncidentRow, settings: IncidentSettings, step: int, person_id: str, name: str
    ) -> tuple[str | None, str]:
        """Tell the person through the chosen channel: ("person" | "channel" | "unsure", "")
        when it went (or may have), (None, why) when not. The hub finds the address; Monitoring
        never sees one."""
        hub = self._services.hub
        if hub is None:
            return None, "this Monitoring runs without the hub"
        if settings.channel_id is None:
            return None, "no channel is chosen in the incident settings"
        title = f"Incident: {row.title}"
        if step == 2:
            if row.first_at is not None and row.first_name:
                told_at = f"{utc(row.first_at):%H:%M} UTC"  # type: ignore[str-format]
                first = f"{row.first_name.split()[0]} was told at {told_at} and has not answered"
            else:
                first = "Primary could not be told"
            title = f"You are Secondary. {first}. {title}"
        title = f"For {name}: {title}"  # a channel message names who it is for
        body = {
            "app": "monitoring",
            "title": with_instructions(
                title, await instructions_for(self._services, row), proof_words(row)
            ),
            "link": self._link(row),
            "level": row.severity,
            "channels": [settings.channel_id],
            "on_call_person": person_id,
        }
        try:
            answer = await hub.call("POST", "/internal/notify", body)
        except HubUnreachable as exc:
            if str(exc) == "TimeoutError":  # the hub may still be sending: never send twice
                return "unsure", ""
            return None, _reason(exc)
        except HubAnswered as exc:
            return None, _reason(exc)
        results = answer.get("results") if isinstance(answer, dict) else None
        if not isinstance(results, list) or not any(
            isinstance(r, dict) and r.get("ok") for r in results
        ):
            said = [r.get("message") for r in results or [] if isinstance(r, dict)]
            why = next((m for m in said if isinstance(m, str) and m), "the channel did not take it")
            return None, why[:300]
        # an older hub says nothing: it posted to the channel
        return ("person" if answer.get("told") == "person" else "channel"), ""

    async def _told_words(self, told: str, name: str, settings: IncidentSettings) -> str:
        if told == "person":
            return f"Mailed {name}"
        if told == "unsure":
            return f"Sent for {name}, but the hub did not confirm it in time"
        channel = (await self._channel_list()).get(settings.channel_id or "", {})
        where = channel.get("name") or "the channel"
        text = f"Posted in {where} for {name}"
        return f"{text}: Calendar gave no mail address" if channel.get("kind") == "email" else text

    async def _channel_list(self) -> dict[str, dict]:
        if self._channels is None:
            self._channels = {}
            try:
                body = await self._services.hub.call("GET", "/internal/channels")
                for c in body.get("channels") or []:
                    if isinstance(c, dict) and isinstance(c.get("id"), str):
                        self._channels[c["id"]] = c
            except (HubUnreachable, HubAnswered, AttributeError):
                pass
        return self._channels

    async def _who_is_on_call(self) -> tuple[dict | None, str | None]:
        """Calendar's Primary and Secondary now, or why they could not be read."""
        if self._on_call is None:
            self._on_call = await self._read_on_call()
        return self._on_call

    async def _read_on_call(self) -> tuple[dict | None, str | None]:
        hub = self._services.hub
        why = "this Monitoring runs without the hub"
        if hub is not None:
            try:
                body: Any = await hub.call("GET", "/internal/relay/calendar/oncall")
                if isinstance(body, dict):
                    return body, None
                why = "Calendar's answer could not be read"
            except HubUnreachable:
                why = "the hub is not answering"
            except HubAnswered as exc:
                code = exc.detail.get("code") if isinstance(exc.detail, dict) else None
                if code == "app_not_installed":
                    why = "Calendar is not installed"
                elif exc.status == 503:
                    why = "Calendar is not answering"
                else:  # the relay refuses the path, or Calendar has no such route
                    why = "the hub or Calendar is too old to say who is on call"
        return None, f"Nobody on call could be told: {why}"


def _reason(exc: Exception) -> str:
    if isinstance(exc, HubUnreachable):
        return "the hub is not answering"
    detail = getattr(exc, "detail", None)
    message = detail.get("message") if isinstance(detail, dict) else None
    return (message if isinstance(message, str) and message else str(exc))[:300]
