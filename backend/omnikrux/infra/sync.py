"""The local copy: each account is read every 15 minutes and on Refresh, never twice at once.
A failed read keeps the account's old resources (marked not current by the overview) and says
how to fix it. What appeared, disappeared or changed state between two syncs is kept."""

import asyncio
import logging
from dataclasses import asdict
from datetime import datetime, timedelta

from sqlalchemy import delete, func, insert, select

from omnikrux.cloud.http import CloudError
from omnikrux.infra import rules
from omnikrux.infra.models import Account, Change, Detail, Group, Resource, utc
from omnikrux.infra.providers.base import Collected, Ctx

SYNC_EVERY = timedelta(minutes=15)
TICK_SECONDS = 60.0
COLLECT_SECONDS = 600.0
KEEP_CHANGES = 500

GRANT = {
    "azure": "Grant Reader on the subscriptions this login should see.",
    "aws": "Grant ReadOnlyAccess (or ViewOnlyAccess) to this AWS login.",
    "gcp": "Grant Viewer on the projects this login should see.",
    "oci": "Allow this user to inspect all-resources in the tenancy.",
}
SIGN_IN = "Sign in again in Settings, Accounts."

log = logging.getLogger(__name__)


def failure(exc: CloudError | None, provider: str) -> dict:
    """The account's error as the UI shows it: {code, message, fix}."""
    if exc is None:
        message = "Reading this cloud took longer than 10 minutes."
        return {"code": "timeout", "message": message, "fix": "Try Refresh later."}
    status, code = exc.status, exc.code
    if code == "hub_down":
        return {"code": code, "message": exc.message, "fix": "Start OmniKrux's hub, then Refresh."}
    if status == 401 or code == "cloud_login":
        return {"code": "expired_login", "message": exc.message, "fix": SIGN_IN}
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
            task = asyncio.create_task(self.sync(account))
            self.running[account_id] = task
            task.add_done_callback(lambda _t, i=account_id: self._done(i))
            started.append(account_id)
        return started, running

    def _done(self, account_id: str) -> None:
        self.running.pop(account_id, None)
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
        try:
            reader = self.state.readers[account["provider"]]
            collected = await asyncio.wait_for(reader.collect(self.ctx(account)), COLLECT_SECONDS)
        except CloudError as exc:
            if exc.status == 401:
                self.state.hub_cloud.drop(account["id"])
            if exc.code == "unknown_account":
                await self.forget_unlisted(None, gone={account["id"]})
                return
            await self._failed(account["id"], failure(exc, account["provider"]))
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
        await self._store(account, collected, now)

    async def _touch(self, account: dict, now: datetime) -> None:
        async with self.state.sessionmaker() as session:
            row = await session.get(Account, account["id"])
            if row is None:
                row = Account(id=account["id"], scopes=0, resources=0, notices=[], problems=[])
                session.add(row)
            row.provider, row.name, row.tried_at = account["provider"], account["name"], now
            await session.commit()

    async def _failed(self, account_id: str, error: dict) -> None:
        async with self.state.sessionmaker() as session:
            row = await session.get(Account, account_id)
            if row is not None:
                row.error = error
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
            rows, changes, seen = [], [], set()
            for found in collected.resources:
                if found.native_id in seen:
                    continue
                seen.add(found.native_id)
                before = old.get(found.native_id)
                facts = {**(before.facts if before else {}), **found.facts}
                rid = rules.resource_id(account_id, found.native_id)
                rows.append({
                    "id": rid, "account_id": account_id, "provider": provider,
                    "native_id": found.native_id, "name": found.name or found.native_id,
                    "type": found.type, "kind": found.kind, "scope": found.scope,
                    "region": found.region, "state": found.state, "tags": found.tags,
                    "ips": found.ips, "facts": facts, "created_at": found.created_at,
                    "first_seen": before.first_seen if before else now, "last_seen": now,
                    "service": rules.tag(found.tags, rules.SERVICE_TAGS),
                    "environment": rules.tag(found.tags, rules.ENV_TAGS),
                    "team": rules.tag(found.tags, rules.TEAM_TAGS),
                    "looks": rules.looks(found.kind, found.state, found.tags, facts, now, found.type),
                    "search_text": rules.search_text(
                        [found.name, found.native_id, found.type, found.kind, found.region,
                         found.scope, found.state, provider, account["name"]],
                        found.tags, found.ips),
                    "tags_text": rules.tags_text(found.tags),
                })  # fmt: skip
                if first:
                    continue
                if before is None:
                    changes.append(_change(now, "appeared", rows[-1], None, found.state))
                elif before.state != found.state:
                    changes.append(_change(now, "state", rows[-1], before.state, found.state))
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
            if changes:
                await session.execute(insert(Change), changes)
                await _prune_changes(session)
            row.updated_at, row.error = now, None
            row.scopes, row.resources = collected.scopes, len(rows)
            row.notices = [asdict(n) for n in collected.notices]
            row.problems = list(collected.problems)
            await _regroup(session, now)
            await session.commit()

    async def forget_unlisted(self, listed: set[str] | None, gone: set[str] | None = None) -> None:
        """Drops the copy of logins the hub removed (it is only a copy)."""
        async with self.state.sessionmaker() as session:
            known = set(await session.scalars(select(Account.id)))
            drop = (gone or set()) | (known - listed if listed is not None else set())
            if not drop:
                return
            ids = select(Resource.id).where(Resource.account_id.in_(drop))
            await session.execute(delete(Detail).where(Detail.resource_id.in_(ids)))
            for table in (Resource, Change):
                await session.execute(delete(table).where(table.account_id.in_(drop)))
            await session.execute(delete(Account).where(Account.id.in_(drop)))
            await _regroup(session, self.state.clock())
            await session.commit()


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
