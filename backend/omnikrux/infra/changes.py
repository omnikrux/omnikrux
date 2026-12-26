"""What Cloud tells the hub's change timeline: the writes the drift watcher matched to an
environment, without OmniKrux's own applies, and since when each environment has been watched.
It lives in memory: after a restart the watch starts a new stretch. Only the names of the
environments it told the hub about are kept, so one removed meanwhile is still told."""

import logging
from datetime import datetime, timedelta

from sqlalchemy import select

from omnikrux.appkit import HubAnswered, HubUnreachable, RememberedNames
from omnikrux.infra.models import History, utc

SKEW = timedelta(seconds=30)  # between the cloud's clock and the app's, around an apply
OFF = "The drift watch is off in Cloud's settings."
REMOVED = "It was removed from OmniKrux."
BATCH, WAITING = 500, 5000  # one call's changes; unsent ones kept per environment
KEPT = timedelta(days=1)  # how long a sent change's key is remembered: reads overlap

log = logging.getLogger(__name__)


class Changes:
    def __init__(self, state) -> None:
        self.state = state
        self.found: dict[str, dict[str, dict]] = {}  # environment id to its unsent changes
        self.sent: dict[tuple[str, str], datetime] = {}
        self.told = RememberedNames(state.settings.data_dir / "timeline-environments.json")
        self.stretch: dict[str, tuple] = {  # environment id to (name, why, since)
            i: (name, "", None) for i, name in self.told.saved.items()
        }

    def add(self, environment_id: str, at: datetime, name: str, kind: str) -> None:
        key = f"{at.isoformat()} {name}"[:200]
        if (environment_id, key) in self.sent:
            return
        waiting = self.found.setdefault(environment_id, {})
        waiting[key] = {"key": key, "at": at, "after": None, "action": "changed",
                        "kind": kind[:100], "namespace": "", "name": name[:253], "by": None,
                        "what": []}  # fmt: skip
        if len(waiting) > WAITING:  # the hub was away too long: the gap says so
            del waiting[next(iter(waiting))]
            self.stretch.pop(environment_id, None)

    async def report(
        self,
        now: datetime,
        names: dict[str, str],
        why: dict[str, str | None],
        cut: set[str],
        existing: set[str],
    ) -> None:
        """One call per watched environment (`names`), with `why` it is not watched if it is
        not. `cut` ones start a new stretch. A removed one is told once."""
        self.sent = {k: at for k, at in self.sent.items() if now - at < KEPT}
        removed = [i for i in self.stretch if i not in existing]
        for environment_id, (name, _, _) in list(self.stretch.items()):
            if environment_id in existing and environment_id not in names:  # it holds nothing now
                self.stretch[environment_id] = (name, "", None)  # the next stretch starts anew
        for environment_id in [*removed, *names]:
            gone = environment_id not in names
            old = self.stretch.get(environment_id)
            name = old[0] if gone else names[environment_id]
            reason = REMOVED if gone else why.get(environment_id)
            since = old[2] if old and old[1] == reason and environment_id not in cut else now
            self.stretch[environment_id] = (name, reason, since)
            self._remember()
            # an apply that is running has no history yet: its writes wait for it
            busy = environment_id in self.state.runs.busy
            changes = [] if busy else await self.outside(environment_id)
            body = {
                "place": {"kind": "environment", "id": environment_id, "name": name},
                "watch": {
                    "state": "not_watching" if reason else "watching",
                    "since": since.isoformat(),
                    "at": now.isoformat(),
                    "why": reason[:300] if reason else None,
                    "blind": [],
                },
            }
            try:
                for start in range(0, len(changes) or 1, BATCH):
                    batch = changes[start : start + BATCH]
                    await self.state.hub_cloud.changes(
                        body | {"changes": [c | {"at": c["at"].isoformat()} for c in batch]}
                    )
                    for change in batch:
                        del self.found[environment_id][change["key"]]
                        self.sent[environment_id, change["key"]] = change["at"]
            except (HubUnreachable, HubAnswered) as err:
                if isinstance(err, HubAnswered) and err.status == 422:  # never accepted later
                    self.found.pop(environment_id, None)
                    self.stretch.pop(environment_id, None)
                    self._remember()
                log.warning("The hub did not take the changes of an environment: %s", err)
                if isinstance(err, HubAnswered) and err.status != 404:
                    continue  # only this one failed: it waits, the others go
                return  # no hub, or one without the route: all wait for the next round
            if gone:
                del self.stretch[environment_id]
                self.found.pop(environment_id, None)
                self._remember()

    def _remember(self) -> None:
        self.told.save({i: name for i, (name, _, _) in self.stretch.items()})

    async def outside(self, environment_id: str) -> list[dict]:
        """The environment's unsent changes, without those made by one of OmniKrux's own applies."""
        waiting = self.found.get(environment_id)
        if not waiting:
            return []
        async with self.state.sessionmaker() as session:
            rows = await session.execute(
                select(History.started_at, History.finished_at).where(
                    History.environment_id == environment_id, History.kind == "apply"
                )
            )
            applies = [(utc(s) - SKEW, utc(f) + SKEW) for s, f in rows]
        for key, change in list(waiting.items()):
            if any(a <= change["at"] <= b for a, b in applies):
                del waiting[key]
        return list(waiting.values())
