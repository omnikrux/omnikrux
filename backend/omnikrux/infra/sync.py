"""The local copy: each account is read every 15 minutes and on Refresh, never twice at once.
A failed read keeps the account's old resources (marked not current by the overview) and says
how to fix it. What appeared, disappeared or changed state between two syncs is kept."""

import asyncio
import json
import logging
import re
from contextlib import suppress
from dataclasses import asdict
from datetime import datetime, timedelta

from sqlalchemy import delete, func, insert, select

from omnikrux.cloud.http import CloudError
from omnikrux.cloud.messages import no_answer
from omnikrux.cloud.token import TOKEN_CLOUDS
from omnikrux.infra import rules
from omnikrux.infra.models import (
    Account,
    Change,
    Coverage,
    Detail,
    Environment,
    Finding,
    Grade,
    Group,
    Properties,
    Resource,
    Spend,
    SpendLimit,
    SpendSource,
    utc,
)
from omnikrux.infra.providers.base import Collected, Ctx, Found, redact

SYNC_EVERY = timedelta(minutes=15)
PUBLIC_AGE = timedelta(hours=24)  # how long a bucket's read access is trusted
TICK_SECONDS = 60.0
COLLECT_SECONDS = 600.0
KEEP_CHANGES = 500

GRANT = {
    "azure": "Grant Reader on the subscriptions this login should see.",
    "aws": "Grant ReadOnlyAccess (or ViewOnlyAccess) to this AWS login.",
    "gcp": "Grant Viewer on the projects this login should see.",
    "oci": "Allow this user to inspect all-resources in the tenancy.",
    "hetzner": "Use an API token of this project; Read is enough to scan, changes need Read & Write.",
    "digitalocean": "Give the token the scope named above; scanning needs read scopes, changes need create, update and delete too.",
    "cloudflare": "Give the token the permission named above (Zone Read, DNS Read, SSL and Certificates Read, Workers R2 Storage Read); changes need the Edit permissions too.",
    "proxmox": "Give the API token the PVEAuditor role on / to scan; changes need the privileges of what they change.",
    "vsphere": "Give the user the Read-only role on vCenter, with Propagate to children; changes need the privileges of what they change.",
}
SIGN_IN = "Sign in again in Settings, Cloud accounts."
NEW_TOKEN = "Replace the API token in Settings, Cloud accounts."
NEW_PASSWORD = "Replace the password in Settings, Cloud accounts."

log = logging.getLogger(__name__)


def failure(exc: CloudError | None, provider: str) -> dict:
    """The account's error as the UI shows it: {code, message, fix}."""
    if exc is None:
        message = "Reading this cloud took longer than 10 minutes."
        return {"code": "timeout", "message": message, "fix": "Try Refresh later."}
    status, code = exc.status, exc.code
    if code == "hub_down":
        return {"code": code, "message": exc.message, "fix": "Start OmniKrux's hub, then Refresh."}
    if no_answer(exc.message or ""):  # a network outage, not an expired login
        message = exc.message.removesuffix(" Check the network, then try again.")
        return {
            "code": "unreachable",
            "message": message,
            "fix": "Check the network, then Refresh.",
        }
    if code == "certificate":
        fix = "Replace the CA certificate in Settings, Cloud accounts."
        return {"code": code, "message": exc.message, "fix": fix}
    if code == "refused_host":
        fix = "Check OMNIKRUX_ONPREM_HOSTS, restart OmniKrux, then Refresh."
        return {"code": code, "message": exc.message, "fix": fix}
    if status == 401 or code == "cloud_login":
        fix = NEW_TOKEN if provider in (*TOKEN_CLOUDS, "proxmox") else SIGN_IN
        fix = NEW_PASSWORD if provider == "vsphere" else fix
        return {"code": "expired_login", "message": exc.message, "fix": fix}
    if status == 403:
        return {"code": "no_permission", "message": exc.message, "fix": GRANT.get(provider, "")}
    if status in (429, 503):
        fix = "The cloud is limiting requests; OmniKrux tries again at the next sync."
        return {"code": "throttled", "message": exc.message, "fix": fix}
    return {"code": "cloud_error", "message": exc.message, "fix": "Try Refresh in a few minutes."}


class Syncer:
    def __init__(self, state) -> None:
        self.state = state
        self.running: dict[str, asyncio.Task] = {}
        self.phases: dict[str, str] = {}
        # the live progress of each account's scan, kept after it ends until the next one
        self.scans: dict[str, dict] = {}

    def ctx(self, account: dict) -> Ctx:
        hub, account_id = self.state.hub_cloud, account["id"]
        return Ctx(
            account=account,
            creds=lambda: hub.creds(account_id),
            http=self.state.http,
            endpoints=self.state.endpoints,
            sign=lambda method, url, body: hub.sign(account_id, method, url, body),
            aws_call=self.state.aws_call,
            phase=lambda text: self.phases.__setitem__(account_id, text),
            sleep=self.state.sleep,
            step=lambda service, region, status, count: self.scans[account_id]["steps"].__setitem__(
                (service, region),
                {"service": service, "region": region, "status": status, "count": count},
            ),
        )

    def refresh(self, accounts: list[dict]) -> tuple[list[str], list[str]]:
        """Starts a sync for each account not already syncing."""
        started, running = [], []
        for account in accounts:
            account_id = account["id"]
            if account_id in self.running:
                running.append(account_id)
                continue
            self.phases[account_id] = "Starting"
            self.scans[account_id] = {"running": True, "started_at": self.state.clock(),
                                      "finished_at": None, "steps": {}}  # fmt: skip
            task = asyncio.create_task(self.sync(account))
            self.running[account_id] = task
            task.add_done_callback(lambda _t, i=account_id: self._done(i))
            started.append(account_id)
        return started, running

    def _done(self, account_id: str) -> None:
        self.running.pop(account_id, None)
        if scan := self.scans.get(account_id):
            scan["running"], scan["finished_at"] = False, self.state.clock()
        self.phases.pop(account_id, None)

    async def loop(self) -> None:
        """Every minute: sync the accounts not tried for 15 minutes (so a restart does not read
        every cloud again), and drop the copy of logins the hub no longer has."""
        while True:
            try:
                accounts = await self.state.hub_cloud.accounts(fresh=True)
                await self.forget_unlisted({a["id"] for a in accounts})
                self.refresh(await self._due(accounts))
            except CloudError:
                pass  # the hub is away; the overview says so
            except Exception:
                log.exception("The Cloud sync loop failed; trying again in a minute")
            await asyncio.sleep(TICK_SECONDS)

    async def _due(self, accounts: list[dict]) -> list[dict]:
        cutoff = self.state.clock() - SYNC_EVERY
        async with self.state.sessionmaker() as session:
            tried = dict((await session.execute(select(Account.id, Account.tried_at))).all())
        return [a for a in accounts if tried.get(a["id"]) is None or utc(tried[a["id"]]) < cutoff]

    async def sync(self, account: dict) -> None:
        now = self.state.clock()
        await self._touch(account, now)
        self.state.hub_cloud.drop(account["id"])  # a scan asks the hub who is logged in now
        try:
            reader = self.state.readers[account["provider"]]
            collected = await asyncio.wait_for(reader.collect(self.ctx(account)), COLLECT_SECONDS)
        except CloudError as exc:
            if exc.status == 401:
                self.state.hub_cloud.drop(account["id"])
            if exc.code == "unknown_account":
                await self.forget_unlisted(None, gone={account["id"]})
                return
            coverage = getattr(exc, "coverage", None)  # a reader that can say what was refused
            await self._failed(account["id"], failure(exc, account["provider"]), coverage, now)
            return
        except TimeoutError:
            await self._failed(account["id"], failure(None, account["provider"]))
            return
        except Exception as exc:  # noqa: BLE001 (a reader bug must not stop the loop; logged by type)
            log.error("Reading %s account %s failed: %s", account["provider"], account["id"],
                      type(exc).__name__)  # fmt: skip
            message = "OmniKrux couldn't read this cloud's answer."
            await self._failed(account["id"], {"code": "unreadable", "message": message,
                                               "fix": "Try Refresh in a few minutes."})  # fmt: skip
            return
        try:
            await self._store(account, collected, now)
        except Exception:
            log.exception("Saving Cloud account %s failed", account["id"])
            error = {"code": "not_saved",
                     "message": "OmniKrux read this cloud but could not save the result.",
                     "fix": "Check the free disk space of OmniKrux, then Refresh."}  # fmt: skip
            # shortcut: on a disk too full for one row this is only logged; keep it in memory
            # and show it from there if that happens in use
            with suppress(Exception):
                await self._failed(account["id"], error)
            return
        await self._grade(account["id"], now)

    async def _grade(self, account_id: str, now: datetime) -> None:
        """The grade never fails the scan: what was stored stays, the error is logged."""
        from omnikrux.infra import grade  # it imports the routes

        self.phases[account_id] = "Grading"
        try:
            await grade.run(self.state, account_id, now)
        except Exception:
            log.exception("Grading Cloud account %s failed; its scan is kept", account_id)

    async def _touch(self, account: dict, now: datetime) -> None:
        async with self.state.sessionmaker() as session:
            row = await session.get(Account, account["id"])
            if row is None:
                row = Account(id=account["id"], scopes=0, resources=0, notices=[], problems=[])
                session.add(row)
            row.provider, row.name, row.tried_at = account["provider"], account["name"], now
            await session.commit()

    async def _failed(
        self, account_id: str, error: dict, coverage: list | None = None, now=None
    ) -> None:
        async with self.state.sessionmaker() as session:
            row = await session.get(Account, account_id)
            if row is not None:
                row.error = error
                if coverage:
                    await session.execute(delete(Coverage).where(Coverage.account_id == account_id))
                    await session.execute(
                        insert(Coverage),
                        [c | {"account_id": account_id, "read_at": now} for c in coverage],
                    )
                await session.commit()

    async def _store(self, account: dict, collected: Collected, now: datetime) -> None:
        account_id, provider = account["id"], account["provider"]
        async with self.state.sessionmaker() as session:
            row = await session.get(Account, account_id)
            if row is None:  # the login was removed while it was being read
                return
            first = row.updated_at is None
            old = {
                r.native_id: r
                for r in await session.scalars(
                    select(Resource).where(Resource.account_id == account_id)
                )
            }
            rows, changes, seen, docs, unchanged = [], [], set(), [], []
            by_id = {f.native_id: f for f in collected.resources}
            ours = await _managed(session, self.state.box, account_id)
            opened = dict(  # when each bucket was last opened: only that reads its access
                (await session.execute(
                    select(Detail.resource_id, Detail.fetched_at)
                    .join(Resource, Resource.id == Detail.resource_id)
                    .where(Resource.account_id == account_id, Resource.type == "s3:bucket")
                )).all()
            )  # fmt: skip
            for found in collected.resources:
                if found.native_id in seen:
                    continue
                seen.add(found.native_id)
                before = old.get(found.native_id)
                facts = {**(before.facts if before else {}), **found.facts}
                rid = rules.resource_id(account_id, found.native_id)
                if found.type == "s3:bucket" and "public" not in found.facts:
                    read = opened.get(rid)
                    if (
                        read is None or now - read.replace(tzinfo=now.tzinfo) > PUBLIC_AGE
                    ):  # it may have changed since
                        facts.pop("public", None)
                tags = _inherited(found, by_id)
                parent = by_id.get(found.parent) if found.parent else None
                owner = rules.tag(tags, rules.OWNER_TAGS)
                env_id = (
                    ours.get(rid)
                    or ours.get(found.native_id.lower())
                    or ours.get(found.native_id.rsplit("/", 1)[-1].lower())
                )
                status, reason = (
                    ("omnikrux", "Made and kept by an OmniKrux environment.") if env_id
                    else (found.ownership or "codable", found.reason or CODABLE)
                )  # fmt: skip
                ips, cells = found.ips, found.cells
                if found.partial and before:
                    ips, cells = before.ips, before.cells | found.cells
                    unchanged.append(rid)  # its stored properties stay
                elif found.props is not None:
                    docs.append({"resource_id": rid, "account_id": account_id,
                                 "doc": redact(found.props), "read_at": now})  # fmt: skip
                rows.append({
                    "id": rid, "account_id": account_id, "provider": provider,
                    "native_id": found.native_id, "name": found.name or found.native_id,
                    "type": found.type, "kind": found.kind, "scope": found.scope,
                    "region": found.region, "state": found.state, "tags": found.tags,
                    "ips": ips, "facts": facts, "created_at": found.created_at,
                    "first_seen": before.first_seen if before else now, "last_seen": now,
                    "service": rules.tag(tags, rules.SERVICE_TAGS),
                    "environment": rules.tag(tags, rules.ENV_TAGS),
                    "team": rules.tag(tags, rules.TEAM_TAGS),
                    "looks": rules.looks(found.kind, found.state, tags, facts, now, found.type,
                                         made=status == "cloud_made"),
                    "search_text": rules.search_text(
                        [found.name, found.native_id, found.type, found.kind, found.region,
                         found.scope, found.state, provider, account["name"]],
                        found.tags, ips),
                    "tags_text": rules.tags_text(found.tags),
                    "ownership": status, "ownership_reason": reason, "environment_id": env_id,
                    "parent_id": rules.resource_id(account_id, parent.native_id) if parent else None,
                    "cells": cells | ({"owner": owner} if owner else {}),
                })  # fmt: skip
                if first:
                    continue
                if before is None:
                    changes.append(_change(now, "appeared", rows[-1], None, found.state))
                elif before.state != found.state:
                    changes.append(_change(now, "state", rows[-1], before.state, found.state))
            listed = {rules.resource_id(account_id, native) for native in seen}
            regions_read = {None, *(x["region"] for x in collected.regions)}
            kept = [r.id for r in old.values() if r.native_id not in seen
                    # every guest is listed, so what belongs to one that is not listed is gone
                    and (r.type not in ("vsphere:disk", "pve:disk", "pve:vm_firewall")
                         or r.parent_id in listed)
                    and ((r.type.split(":")[0], r.region) in collected.unread
                         or (r.type, r.region) in collected.unread
                         # buckets carry a region but are listed by one global read
                         or (r.type == "s3:bucket" and ("s3", None) in collected.unread)
                         or (r.type == "spaces:bucket" and ("spaces", None) in collected.unread)
                         or (r.type == "r2:bucket"
                             and ("r2", r.native_id.rsplit("/", 1)[-1]) in collected.unread)
                         or r.region in collected.unread_regions
                         # global rows (compartments, policies) may have come from that region
                         or (r.region is None and bool(collected.unread_regions))
                         or (collected.only_read is not None
                             and (r.type not in collected.only_read
                                  or r.region not in regions_read))
                         or r.scope in collected.unread_scopes)]  # fmt: skip
            for r in old.values():  # a read that failed this time keeps what it saw before
                if r.id in kept:
                    seen.add(r.native_id)
                    rows.append({c.key: getattr(r, c.key) for c in Resource.__table__.columns})
            if not first:
                for gone in old.values():
                    if gone.native_id not in seen:
                        changes.append(
                            _change(now, "disappeared", _as_dict(gone), gone.state, None)
                        )
            gone_ids = [r.id for r in old.values() if r.native_id not in seen]
            await session.execute(delete(Resource).where(Resource.account_id == account_id))
            if gone_ids:
                await session.execute(delete(Detail).where(Detail.resource_id.in_(gone_ids)))
            if rows:
                await session.execute(insert(Resource), rows)
            await session.execute(delete(Coverage).where(Coverage.account_id == account_id))
            await session.execute(
                delete(Properties).where(
                    Properties.account_id == account_id,
                    Properties.resource_id.notin_(kept + unchanged),
                )
            )
            for start in range(0, len(docs), 500):
                await session.execute(insert(Properties), docs[start : start + 500])
            if collected.coverage:
                await session.execute(
                    insert(Coverage),
                    [c | {"account_id": account_id, "read_at": now} for c in collected.coverage],
                )
            if changes:
                await session.execute(insert(Change), changes)
                await _prune_changes(session)
            row.updated_at, row.error = now, None
            row.scopes, row.resources = collected.scopes, len(rows)
            row.notices = [asdict(n) for n in collected.notices]
            row.problems = list(collected.problems)
            row.regions = list(collected.regions)
            await _regroup(session, now)
            await session.commit()

    async def forget_unlisted(self, listed: set[str] | None, gone: set[str] | None = None) -> None:
        """Drops the copy of logins the hub removed (it is only a copy)."""
        async with self.state.sessionmaker() as session:
            known = set(await session.scalars(select(Account.id)))
            drop = (gone or set()) | (known - listed if listed is not None else set())
            if not drop:
                return
            from omnikrux.infra.split_routes import forget_accounts  # it imports the routes

            ids = select(Resource.id).where(Resource.account_id.in_(drop))
            await session.execute(delete(Detail).where(Detail.resource_id.in_(ids)))
            for table in (
                Resource,
                Change,
                Properties,
                Coverage,
                Finding,
                Grade,
                Spend,
                SpendSource,
                SpendLimit,
            ):
                await session.execute(delete(table).where(table.account_id.in_(drop)))
            await session.execute(delete(Account).where(Account.id.in_(drop)))
            await forget_accounts(session, drop)
            await _regroup(session, self.state.clock())
            await session.commit()


_SHORT_ID = re.compile(r"[a-z]+-[0-9a-f]{8,17}")
CODABLE = "Made by hand or by a tool OmniKrux can't see: it can be written as code."
_INHERIT = rules.SERVICE_TAGS + rules.ENV_TAGS + rules.OWNER_TAGS + rules.TEAM_TAGS


def _inherited(found: Found, by_id: dict[str, Found]) -> dict:
    """Its tags, with the service, environment and owner of its parents where it has none."""
    tags, parent, depth = dict(found.tags), found.parent, 0
    while parent in by_id and depth < 5:
        above = by_id[parent]
        have = {str(k).lower() for k in tags}
        tags |= {k: v for k, v in above.tags.items()
                 if str(k).lower() in _INHERIT and str(k).lower() not in have}  # fmt: skip
        parent, depth = above.parent, depth + 1
    return tags


async def _managed(session, box, account_id: str) -> dict[str, str]:
    """Each id an OmniKrux environment keeps (our resource ids, and the lower-case cloud ids and
    ARNs in its state) to the environment's id."""
    from omnikrux.infra.environments import managed_ids  # environments imports this module's app

    ours: dict[str, str] = {}
    for env in await session.scalars(select(Environment)):
        if account_id not in (env.account_ids or []):
            continue
        for definition in env.definitions or []:
            if definition.get("adopted_from"):
                ours[definition["adopted_from"]] = env.id
        if env.state is None or box is None:
            continue
        try:
            state = json.loads(box.decrypt(env.state))
        except Exception:  # noqa: BLE001 (a state this key cannot open leaves ownership to the scan)
            log.warning("The state of environment %s could not be read", env.id)
            continue
        for ids in managed_ids(state).values():
            for cloud_id in ids:
                ours[cloud_id] = env.id
                short = cloud_id.rsplit("/", 1)[-1]
                if _SHORT_ID.fullmatch(short):  # i-0abc..., vol-...: unique on their own
                    ours[short] = env.id
    return ours


def _as_dict(row: Resource) -> dict:
    return {"id": row.id, "account_id": row.account_id, "name": row.name, "kind": row.kind,
            "provider": row.provider}  # fmt: skip


def _change(now, change, resource, before, after) -> dict:
    return {
        "at": now,
        "change": change,
        "resource_id": None if change == "disappeared" else resource["id"],
        "account_id": resource["account_id"],
        "name": resource["name"],
        "kind": resource["kind"],
        "provider": resource["provider"],
        "before": before,
        "after": after,
    }


async def _prune_changes(session) -> None:
    keep = select(Change.id).order_by(Change.id.desc()).limit(KEEP_CHANGES)
    await session.execute(delete(Change).where(Change.id.not_in(keep)))


async def _regroup(session, now: datetime) -> None:
    """The suggested services and environments, kept for L3 to adopt; adopted ones stay."""
    counts = (
        await session.execute(
            select(Resource.service, func.coalesce(Resource.environment, ""), func.count())
            .where(Resource.service.is_not(None))
            .group_by(Resource.service, Resource.environment)
        )
    ).all()
    adopted = set(
        (await session.execute(
            select(Group.service, Group.environment).where(Group.status != "suggested")
        )).all()
    )  # fmt: skip
    await session.execute(delete(Group).where(Group.status == "suggested"))
    rows = [
        {"service": s, "environment": e, "status": "suggested", "resources": n, "updated_at": now}
        for s, e, n in counts
        if (s, e) not in adopted
    ]
    if rows:
        await session.execute(insert(Group), rows)
