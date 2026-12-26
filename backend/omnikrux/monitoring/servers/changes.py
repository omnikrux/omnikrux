"""What servers tell the hub's change timeline: a restart and changed facts, taken from the
reports they already send, and since when each one has been reporting. It lives in memory; only
the names the hub was told about are kept, so a server removed meanwhile is still told."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from datetime import datetime, timedelta
from pathlib import Path

from omnikrux.appkit import HubAnswered, HubUnreachable, RememberedNames
from omnikrux.monitoring.models import ServerRow, utc

QUIET = timedelta(minutes=5)  # no report for longer: a gap
# boot_at is worked out from the uptime, so it moves a little with every report
RESTART = timedelta(minutes=5)
FIELDS = {
    "host": "host name",
    "os": "operating system",
    "kernel": "kernel",
    "cores": "processor cores",
    "program": "reporting program",
}
WAITING = 500  # unsent changes kept per server
SILENT = "The server does not report."
REMOVED = "It was removed from OmniKrux."

log = logging.getLogger(__name__)


def compare(old: dict, new: dict, last: datetime, at: datetime) -> list[dict]:
    """The changes between two reports' facts; a fact either of them lacks is not a change."""
    found = []

    def change(action: str, moment: datetime, after: datetime | None, what: list) -> None:
        found.append(
            {
                "key": f"{action} {at.isoformat()}",
                "at": moment.isoformat(),
                "after": after.isoformat() if after else None,
                "action": action,
                "kind": "Server",
                "namespace": "",
                "by": None,
                "what": what,
            }
        )

    if old.get("boot_at") and new.get("boot_at"):
        booted = datetime.fromisoformat(new["boot_at"])
        if booted - datetime.fromisoformat(old["boot_at"]) > RESTART:
            change("restarted", booted, None, [])
    what = [
        {"field": field, "before": str(old[key])[:300], "after": str(new[key])[:300]}
        for key, field in FIELDS.items()
        if old.get(key) is not None and new.get(key) is not None and old[key] != new[key]
    ]
    if what:  # after a silence only the range is known
        change("changed", at, last if at - last > QUIET else None, what)
    return found


class ServerChanges:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.told = RememberedNames(path)
        self.waiting: dict[str, list[dict]] = {}  # server id to its unsent changes
        self.watching: dict[str, datetime] = {}  # since when it reports without a gap
        self.quiet: dict[str, datetime] = {}  # since when it does not
        self.names: dict[str, str] = dict(self.told.saved)  # the ones the hub was told about

    def reported(self, id: str, old: dict, new: dict, last: datetime | None, at: datetime) -> None:
        if last is None:  # the first report is the baseline
            self.watching[id] = at
            return
        if at - last > QUIET:
            self.watching[id] = at
        else:
            self.watching.setdefault(id, last)
        if found := compare(old, new, last, at):
            waiting = self.waiting.setdefault(id, [])
            waiting += found
            if len(waiting) > WAITING:  # the hub was away too long: the gap says so
                del waiting[:-WAITING]
                self.watching[id] = at

    async def send(self, hub, rows: Sequence[ServerRow], now: datetime) -> None:
        """One call per server that ever reported, and one for a removed one."""
        by_id = {r.id: r for r in rows if r.last_at is not None}
        for id in [*(set(self.names) - set(by_id)), *by_id]:
            row = by_id.get(id)
            last = utc(row.last_at) if row else None
            if row and not row.paused and now - last <= QUIET:
                why, since, at = None, self.watching.setdefault(id, last), last
                self.quiet.pop(id, None)
            else:
                why, since, at = SILENT if row else REMOVED, self.quiet.setdefault(id, now), now
                self.watching.pop(id, None)
            name = row.name if row else self.names[id]
            changes = list(self.waiting.get(id, ()))
            body = {
                "place": {"kind": "server", "id": id, "name": name},
                "watch": {
                    "state": "not_watching" if why else "watching",
                    "since": since.isoformat(),
                    "at": at.isoformat(),
                    "why": why,
                    "blind": [],
                },
                "changes": [c | {"name": name} for c in changes] if row else [],
            }
            try:
                await hub.call("POST", "/internal/changes", body)
            except (HubUnreachable, HubAnswered) as err:
                if isinstance(err, HubAnswered) and err.status == 422:  # never accepted later
                    self.waiting.pop(id, None)
                log.warning("The hub did not take the changes of a server: %s", err)
                if isinstance(err, HubAnswered) and err.status != 404:
                    continue  # only this one failed: it waits, the others go
                return  # no hub, or one without the route: all wait for the next round
            if row is None:
                for kept in (self.names, self.quiet, self.waiting):
                    kept.pop(id, None)
            else:
                self.names[id] = name
                del self.waiting.get(id, [])[: len(changes)]
            self.told.save(self.names)
