"""The drift watcher (L26): every few minutes it reads the write events of the free activity logs
(CloudTrail, the Azure Activity Log, GCP Admin Activity, OCI Audit) since its last read, and
checks for drift only the environments holding a resource they touched, through `drift.check_soon`, so a run always wins.
A change made inside one of OmniKrux's own applies is not drift. A read that fails is a watch
problem on its account, never "no drift". The full check (`drift.py`) stays as the safety net.
What it has read lives in memory: after a restart it looks back one interval and a margin.
The same writes go to the hub's change timeline (`changes.py`)."""

import asyncio
import json
import logging
from datetime import datetime, timedelta

from sqlalchemy import or_, select

from omnikrux.cloud.http import CloudError
from omnikrux.infra import drift
from omnikrux.infra.changes import OFF, SKEW, Changes
from omnikrux.infra.decisions import LATE
from omnikrux.infra.environments import managed_ids
from omnikrux.infra.models import (
    Account,
    Environment,
    History,
    Resource,
    SplitMember,
    SplitState,
    utc,
)
from omnikrux.infra.providers.aws_debug import _rid as short

INTERVAL = timedelta(minutes=5)
UNREADABLE = "OmniKrux couldn't read this activity log."
NO_REGION = "This account scans no region, so its activity log is not read."
NO_PLACE = "No project or compartment of this account has been scanned yet, so its log is not read."

log = logging.getLogger(__name__)


def names_of(name: str) -> list[str]:
    """What an event's resource may be held as: itself, an ARN's short id, and an Azure child
    resource's parents (an extension of a VM changes the VM), never its resource group."""
    name = name.lower()
    found = [name]
    if name.startswith("arn:"):
        found.append(short(name))
    head, sep, tail = name.rpartition("/providers/")
    parts = tail.split("/")
    while sep and len(parts) > 3:  # namespace/type/name, then child type/name pairs
        parts = parts[:-2]
        found.append(head + sep + "/".join(parts))
    if name.startswith("projects/"):  # GCP: a child changes its parent; buckets, SQL: bare names
        found.append(name.replace("/zones/", "/locations/"))  # GKE audit names may say zones
        parts = found[-1].split("/")
        while len(parts) >= 4:
            found += ["/".join(parts), parts[-1]]
            parts = parts[:-2]
    return found


class Watcher:
    def __init__(self, state) -> None:
        self.state = state
        self.read: dict[str, datetime] = {}  # account id to the time it was read up to
        self.problems: dict[str, str] = {}  # account id to why its last read failed
        self.pending: dict[str, set[datetime]] = {}  # environment id to write times to check
        self.watched_at: datetime | None = None
        self.tried = 0  # accounts the last round had something to read for
        self.changes = Changes(state)

    async def loop(self) -> None:
        while True:
            started = self.state.clock()
            try:
                await self.tick()
            except CloudError as err:  # the hub not up yet: a line, not a traceback
                log.warning("The drift watcher could not read: %s", err)
            except Exception:
                log.exception("The drift watcher failed; trying again later")
            # the hub shows a gap after 5 minutes without a report, so a round starts before that
            took = self.state.clock() - started
            await asyncio.sleep(max(60.0, (INTERVAL - SKEW - took).total_seconds()))

    async def tick(self) -> None:
        state = self.state
        async with state.sessionmaker() as session:
            watching = (await drift.setting_of(session)).drift_watch
            index = await self.index(session)
            environments = {
                e.id: f"{e.service}/{e.name}" for e in await session.scalars(select(Environment))
            }
            held_by: dict[str, set[str]] = {}  # environment id to the accounts holding it
            for account_id, names in index.items():
                for ids in names.values():
                    for environment_id in ids:
                        held_by.setdefault(environment_id, set()).add(account_id)
            watched = {i: environments[i] for i in held_by}
            if not watching:
                await session.commit()
                self.read, self.problems, self.pending, self.watched_at = {}, {}, {}, None
                self.tried = 0
                why = dict.fromkeys(watched, OFF)
                await self.changes.report(
                    self.state.clock(), watched, why, set(), set(environments)
                )
                return
            regions = {
                a.id: [r["region"] for r in a.regions if r.get("enabled")]
                for a in await session.scalars(select(Account))
            }
            places: dict[str, set] = {}  # GCP projects, OCI (region, compartment) the scan found
            for account_id, provider, scope, region in await session.execute(
                select(Resource.account_id, Resource.provider, Resource.scope, Resource.region)
                .where(Resource.provider.in_(("gcp", "oci", "cloudflare")))
                .distinct()
            ):
                if not scope or (provider == "oci" and not region):
                    continue  # OCI identity resources (compartments, users) have no region
                place = (region, scope) if provider == "oci" else scope
                places.setdefault(account_id, set()).add(place)
            resources: dict[str, tuple[str, str]] = {}  # an event's name to (name, type)
            for native_id, name, kind in await session.execute(
                select(Resource.native_id, Resource.name, Resource.type)
            ):
                native_id = native_id.lower()
                resources[native_id] = (name, kind)
                if native_id.startswith("arn:"):
                    resources.setdefault(short(native_id), (name, kind))
            await session.commit()
        listed = await state.hub_cloud.accounts()
        now, problems, tried, cut_off = state.clock(), {}, 0, set()
        read: set[str] = set()
        for account in listed:
            held = index.get(account["id"])
            reader = getattr(state.debuggers.get(account["provider"]), "writes", None)
            if not held or reader is None:
                continue
            tried += 1
            if account["provider"] == "azure":
                scopes = sorted({n.split("/")[2] for n in held if n.startswith("/subscriptions/")})
            elif account["provider"] in ("gcp", "oci", "cloudflare"):
                scopes = sorted(places.get(account["id"], ()))
                if not scopes:  # a missing read is never "no drift"
                    problems[account["id"]] = NO_PLACE
                    continue
            else:
                # shortcut: CloudTrail keeps global events (IAM, Route 53) in us-east-1, read
                # only when the account scans it; the full check catches the rest
                scopes = regions.get(account["id"], [])
                if not scopes:
                    problems[account["id"]] = NO_REGION
                    continue
            since = self.read.get(account["id"], now - INTERVAL) - LATE  # late events
            try:
                events, cut = await reader(state.syncer.ctx(account), scopes, since, now)
            except CloudError as exc:
                problems[account["id"]] = exc.message
                continue
            except Exception as exc:  # noqa: BLE001 (said in words; logged by type, never the reply)
                log.error("Reading the activity log of %s failed: %s", account["id"], type(exc).__name__)  # fmt: skip
                problems[account["id"]] = UNREADABLE
                continue
            self.read[account["id"]] = now
            read.add(account["id"])
            for at, names in events:
                every = [m for n in names for m in names_of(n)]
                for environment_id in {e for m in every for e in held.get(m, ())}:
                    known = next((resources[m] for m in every if m in resources), None)
                    name, kind = known or (short(names[0]).rsplit("/", 1)[-1], "Resource")
                    self.changes.add(environment_id, utc(at), name or names[0], kind)
            if cut:  # more events than read: every environment there may have changed since
                for environment_id in {e for ids in held.values() for e in ids}:
                    self.pending.setdefault(environment_id, set()).add(since)
                    cut_off.add(environment_id)
                continue
            for at, names in events:
                for environment_id in {e for n in names for m in names_of(n) for e in held.get(m, ())}:  # fmt: skip
                    self.pending.setdefault(environment_id, set()).add(utc(at))
        self.problems, self.watched_at, self.tried = problems, now, tried
        why = {
            environment_id: next((problems.get(a, UNREADABLE) for a in sorted(accounts) if a not in read), None)
            for environment_id, accounts in held_by.items()
        }  # fmt: skip
        await self.changes.report(now, watched, why, cut_off, set(environments))
        await self.check_pending()

    async def index(self, session) -> dict[str, dict[str, set[str]]]:
        """Account id to the lower-case names of the resources each environment holds (its
        state's ids and ARNs, its split members), to those environments' ids."""
        index: dict[str, dict[str, set[str]]] = {}
        environments = {
            e.id: e for e in await session.scalars(select(Environment)) if e.code or e.last_apply_at
        }
        held: dict[str, set[str]] = {i: set() for i in environments}
        for environment_id, environment in environments.items():
            if environment.state:
                try:
                    doc = json.loads(self.state.box.decrypt(environment.state))
                except Exception as exc:  # noqa: BLE001 (one broken state never stops the watch)
                    log.error("The state of %s is unreadable: %s", environment_id, type(exc).__name__)  # fmt: skip
                    continue
                held[environment_id].update(*managed_ids(doc).values())
        members = await session.execute(
            select(SplitState.environment_id, Resource.native_id)
            .join(SplitMember, SplitMember.state_id == SplitState.id)
            .join(Resource, Resource.id == SplitMember.resource_id)
            .where(SplitState.environment_id.in_(environments))
        )
        for environment_id, native_id in members:
            held[environment_id].add(native_id.lower())
        for environment_id, environment in environments.items():
            accounts = set(environment.account_ids) | {
                d["account_id"] for d in environment.definitions + (environment.applied or [])
            }
            names = held[environment_id] | {short(n) for n in held[environment_id] if n.startswith("arn:")}  # fmt: skip
            names |= {n.split("/", 3)[3] for n in names if n.startswith("//") and n.count("/") > 2}  # fmt: skip
            # an OCI bucket is held as n/<namespace>/b/<name>; its Audit events name it
            names |= {n.rsplit("/", 1)[1] for n in names if n.startswith("n/") and "/b/" in n}
            names |= {n.split("/")[2] for n in names if n.startswith("buckets/") and n.count("/") > 2}  # fmt: skip
            for account_id in accounts:
                for name in names:
                    index.setdefault(account_id, {}).setdefault(name, set()).add(environment_id)
        return index

    async def check_pending(self) -> None:
        runs = self.state.runs
        for environment_id, times in list(self.pending.items()):
            async with self.state.sessionmaker() as session:
                needed = await self.needed(session, environment_id, times)
            # no await from here to check_soon's claim: a run starting now still wins
            if runs.stopping:
                return
            if environment_id in runs.busy or environment_id in runs.checks:
                continue  # after the run its history says whether the writes were its own
            del self.pending[environment_id]
            if needed:
                await drift.check_soon(self.state, environment_id)

    async def needed(self, session, environment_id: str, times: set[datetime]) -> bool:
        """A write needs a check unless a check started after it, or one of OmniKrux's own
        applies (finished or failed) was running when it was made."""
        if await session.get(Environment, environment_id) is None:
            return False
        rows = (
            await session.execute(
                select(History.kind, History.started_at, History.finished_at).where(
                    History.environment_id == environment_id,
                    or_(
                        History.kind == "apply",
                        (History.kind == "drift") & (History.result == "done"),
                    ),
                )
            )
        ).all()
        checked = max((utc(s) for k, s, _ in rows if k == "drift"), default=None)
        applies = [(utc(s) - SKEW, utc(f) + SKEW) for k, s, f in rows if k == "apply"]
        return any(
            (checked is None or at > checked) and not any(a <= at <= b for a, b in applies)
            for at in times
        )
