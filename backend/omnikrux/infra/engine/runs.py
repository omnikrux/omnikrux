"""One run at a time per environment. A plan runs `tofu plan` in the background; a confirmed plan
is applied at once, or after a 10-minute wait when it deletes or replaces something (Cancel stops
it until then). State, the saved plan and generated secrets are stored encrypted; plain state lives
only in the run folder. Every run finishes the audit record the route began ("no audit, no
change"); a restart fails what was running and waits again for what was waiting."""

import asyncio
import json
import logging
import re
import secrets
import uuid
from datetime import timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm.attributes import set_committed_value

from omnikrux.audit.store import AppAuditEntry, AuditUnavailable
from omnikrux.cloud.http import CloudError
from omnikrux.infra import history, snapshots
from omnikrux.infra.codegen import aws, disks
from omnikrux.infra.engine.changes import changes, destructive, kept_values
from omnikrux.infra.engine.creds import (
    OCI_EXPIRED,
    OCI_SESSION,
    OTHER_ACCOUNT,
    cloud_env,
    login_secrets,
    same_cloud,
)
from omnikrux.infra.engine.tofu import (
    BACKEND,
    Run,
    TofuFailed,
    backend,
    compat_url,
    encryption,
    key_of,
)
from omnikrux.infra.models import (
    Account,
    Detail,
    Environment,
    Plan,
    Properties,
    Resource,
    Secret,
    utc,
)

WAIT = timedelta(minutes=10)
OLD_PLAN = "This plan was made before an update and could move a disk. Plan again."
# Plan.live key of a plan made from an edit of written code: {kind, base, what} (code_edit.py)
EDIT = "_edit"
GOING = ("planning", "waiting", "applying")
STOPPED = "OmniKrux stopped during this run. Plan again to see where things stand."
HETZNER_WRITE = "Changes need a Hetzner API token with Read & Write."
PROXMOX_WRITE = (
    "Changes need an API token whose role has the privileges of what it changes, such as "
    "PVEAdmin, not only PVEAuditor."
)
VSPHERE_WRITE = (
    "Changes need a vCenter user whose role has the privileges of what it changes, not only "
    "Read-only."
)
DO_WRITE = (
    "Changes need a DigitalOcean token with create, update and delete scopes for what they touch."
)
CF_WRITE = (
    "Changes need a Cloudflare API token with Edit permissions for what they touch: Zone, DNS, "
    "SSL and Certificates, or Workers R2 Storage."
)
_DO_SCOPES = {"droplet": "droplet", "volume": "block_storage", "vpc": "vpc", "firewall": "firewall",
              "database": "database", "domain": "domain", "record": "domain",
              "loadbalancer": "load_balancer", "certificate": "certificate",
              "kubernetes": "kubernetes"}  # fmt: skip
_DO_REFUSED = re.compile(r"digitalocean_([a-z]+)")
_FORBIDDEN = re.compile(
    r"forbidden|insufficient permission|not authorized|authentication error", re.IGNORECASE
)
ONE_ACCOUNT = "An environment uses one account per cloud for now."
_VARIABLE = re.compile(r'variable\s+"([A-Za-z0-9_]+)"\s*\{')
_SENSITIVE = re.compile(r"\bsensitive\s*=\s*true\b")
_SCOPE = re.compile(r'\bdescription\s*=\s*"scope:([^"]+)"')
SCOPE_ENV = {
    "azure": "ARM_SUBSCRIPTION_ID",
    "gcp": "GOOGLE_PROJECT",
    "oci": "OMNIKRUX_OCI_TENANCY",
    "cloudflare": "OMNIKRUX_CF_ACCOUNT",
}

log = logging.getLogger(__name__)


def _token_refusal(failed: TofuFailed, needs: str) -> TofuFailed:
    """A read-only token scans and plans, so the first refusal is the apply: say what it needs."""
    if not _FORBIDDEN.search(failed.message):
        return failed
    found = _DO_REFUSED.search(failed.message) if needs == DO_WRITE else None
    if found and (scope := _DO_SCOPES.get(found[1])):
        needs = f"The DigitalOcean token needs the {scope}:create, update and delete scopes."
    return TofuFailed(f"{failed.message}\n{needs}", failed.key, failed.code)


class Busy(Exception):
    """A run is going (or waiting) in this environment."""


def _variables(files: dict[str, str]):
    """Each `variable` block's name and the text up to the next one."""
    for text in files.values():
        heads = list(_VARIABLE.finditer(text))
        for index, head in enumerate(heads):
            end = heads[index + 1].start() if index + 1 < len(heads) else len(text)
            yield head.group(1), text[head.end() : end]


def sensitive_variables(files: dict[str, str]) -> list[str]:
    """Names of the `variable` blocks marked `sensitive = true`, which get a generated value."""
    return [name for name, body in _variables(files) if _SENSITIVE.search(body)]


def scope_variables(files: dict[str, str]) -> dict[str, str]:
    """Variable name to account id, for blocks described `scope:<account id>` (the account's
    Azure subscription, Google project or Oracle tenancy, passed from the lent credentials)."""
    found = {}
    for name, body in _variables(files):
        described = _SCOPE.search(body)
        if described:
            found[name] = described.group(1)
    return found


def new_secret() -> str:
    """36 characters any cloud's password rules accept: lower, upper, digit and `_` always."""
    return secrets.token_urlsafe(24) + "aA9_"


def accounts_of(*definition_lists: list[dict] | None) -> dict[str, str]:
    """Account id to provider for every definition planned or applied; one account per cloud."""
    found = {d["account_id"]: d["provider"] for lst in definition_lists for d in lst or []}
    if len(set(found.values())) < len(found):
        raise TofuFailed(ONE_ACCOUNT, code="accounts")
    return found


class Runs:
    def __init__(self, state, tofu: str, cache) -> None:
        self.state = state  # app.state: sessionmaker, clock, hub_cloud, audit, box, sleep
        self.tofu = tofu
        self.cache = cache
        self.extra_env: dict[str, str] = {}  # tests point proxies nowhere
        self.busy: set[str] = set()
        self.tasks: dict[str, asyncio.Task] = {}
        self.phase: dict[str, str] = {}
        self.lines: dict[str, list[str]] = {}
        self.secrets: dict[str, set[str]] = {}  # plan id to what its run's words must not show
        self.checks: dict[str, asyncio.Task] = {}  # environment id to its drift check
        self.stopping = False
        self.init_lock = asyncio.Lock()  # the provider cache takes one writer at a time

    # Claiming happens before any await, so two requests can never both start a run. A drift
    # check gives way: it only reads, and is checked again next time.
    def claim(self, environment_id: str) -> None:
        if environment_id in self.busy:
            raise Busy
        check = self.checks.pop(environment_id, None)
        if check is not None:
            check.cancel()
        self.busy.add(environment_id)

    def release(self, environment_id: str) -> None:
        self.busy.discard(environment_id)

    def start_plan(self, plan: Plan, actor: str) -> None:
        self._start(plan, "planning", self._plan(plan.id, actor))

    def start_apply(self, plan: Plan) -> None:
        if plan.status == "waiting":
            self._start(plan, "waiting", self._wait_then_apply(plan.id))
        else:
            self._start(plan, "applying", self._apply(plan.id))

    def cancel(self, plan_id: str) -> str | None:
        """Stops a plan being made or a wait; answers what was stopped. An apply is never cut."""
        phase = self.phase.get(plan_id)
        if phase in ("planning", "waiting"):
            self.phase[plan_id] = "cancelled"
            self.tasks[plan_id].cancel()
        return phase

    def output(self, plan: Plan, after: int) -> dict:
        lines = self.lines.get(plan.id, plan.output)
        return {
            "lines": lines[after:],
            "next": len(lines),
            "done": plan.id not in self.tasks,
        }

    async def recover(self) -> None:
        """After a restart: what was running failed, what was waiting waits again."""
        async with self.state.sessionmaker() as session:
            plans = (await session.scalars(select(Plan).where(Plan.status.in_(GOING)))).all()
            for plan in plans:
                if plan.status == "waiting":
                    continue
                await history.record(
                    self.state, session, environment_id=plan.environment_id,
                    kind="plan" if plan.status == "planning" else "apply", actor=plan.actor,
                    started=plan.created_at, result="failed", changes=plan.changes,
                    output=plan.output, message=STOPPED, plan_id=plan.id,
                )  # fmt: skip
                plan.status = "failed"
                plan.error = {"code": "stopped", "message": STOPPED}
                plan.planfile = None
                await self._finish_audit(plan.audit_id, "failed", STOPPED)
            await session.commit()
        for plan in plans:
            if plan.status == "waiting":
                self.start_apply(plan)

    async def close(self) -> None:
        self.stopping = True
        tasks = [*self.tasks.values(), *self.checks.values()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def _start(self, plan: Plan, phase: str, work) -> None:
        self.busy.add(plan.environment_id)
        self.phase[plan.id] = phase
        self.lines[plan.id] = list(plan.output or [])
        task = asyncio.create_task(work)
        self.tasks[plan.id] = task

        def done(
            _task: asyncio.Task, plan_id: str = plan.id, env: str = plan.environment_id
        ) -> None:
            if self.tasks.get(plan_id) is _task:
                self.tasks.pop(plan_id, None)
                self.phase.pop(plan_id, None)
                self.lines.pop(plan_id, None)
                self.secrets.pop(plan_id, None)
                self.busy.discard(env)

        task.add_done_callback(done)

    def _run(self, plan: Plan, environment: Environment) -> Run:
        box = self.state.box
        lines = self.lines.setdefault(plan.id, [])

        def keep(line: str) -> None:  # a cloud may quote the value it refused
            lines.append(history.redact(line, self.secrets.get(plan.id, set())))

        return Run(
            tofu=self.tofu,
            cache=self.cache,
            files=dict(plan.code),
            # in a bucket the backend holds the state; `environment.state` is only a read copy
            state=box.decrypt(environment.state)
            if environment.state and not environment.place
            else None,
            lock_file=environment.lock_file,
            on_line=keep,
        )

    async def _env(
        self, run: Run, plan: Plan, environment: Environment, *, write: bool = False
    ) -> None:
        accounts = accounts_of(plan.definitions, environment.applied)
        if environment.code and not accounts:  # code written from the cloud: no definitions
            async with self.state.sessionmaker() as session:
                rows = await session.execute(
                    select(Account.id, Account.provider).where(
                        Account.id.in_(environment.account_ids)
                    )
                )
            accounts = dict(rows.all())
            if set(environment.account_ids) - set(accounts):  # never a run with no login
                raise TofuFailed("This cloud login was removed.", code="cloud_login")
        logins = await self.writers(accounts) if write else accounts
        run.env |= await cloud_env(self.state.hub_cloud, logins, run.folder, environment.place)
        if environment.place:
            self.place_env(run, environment.place, environment.state_key)
        for name, account_id in scope_variables(plan.code).items():
            value = run.env.get(SCOPE_ENV.get(accounts.get(account_id, ""), ""))
            if value:
                run.env[f"TF_VAR_{name}"] = value
        if "aws" in accounts.values():
            try:
                run.env |= aws.local_env(self.state.endpoints)
                if aws.stale(self.state.endpoints, plan.code):
                    message = "The AWS endpoints changed since this plan was made. Plan again."
                    raise TofuFailed(message, code="invalid")
            except ValueError as exc:
                raise TofuFailed(str(exc), code="invalid") from None
        run.env |= self.extra_env
        async with self.state.sessionmaker() as session:
            stored = await history.hidden(self.state, session, environment.id)
        self.secrets[plan.id] = stored | login_secrets(run.env, run.folder)

    def _error(self, plan_id: str, exc: TofuFailed) -> dict:
        """`key` names the definition it failed on, when OpenTofu's message said."""
        message = history.redact(exc.message, self.secrets.get(plan_id, set()))
        return {"code": exc.code, "message": message, "key": exc.key}

    async def writers(self, accounts: dict[str, str]) -> dict[str, str]:
        """Changes go through each account's write login when it has one; scans never do."""
        async with self.state.sessionmaker() as session:
            rows = await session.execute(
                select(Account.id, Account.write_login_id).where(Account.id.in_(list(accounts)))
            )
            chosen = {account_id: login for account_id, login in rows.all() if login}
        if chosen:
            try:
                listed = {a["id"]: a for a in await self.state.hub_cloud.accounts(fresh=True)}
            except CloudError as exc:
                raise TofuFailed(exc.message, code="hub_unavailable") from None
            for account_id, login in chosen.items():
                if not same_cloud(listed.get(account_id), listed.get(login)):
                    raise TofuFailed(OTHER_ACCOUNT, code="other_account")
        return {chosen.get(account_id, account_id): p for account_id, p in accounts.items()}

    def place_env(self, run: Run, place: dict, key: bytes | None, *, migrate: bool = False) -> None:
        """The backend block and the state encryption of a state in a bucket."""
        if place["kind"] == "oci":
            endpoint = compat_url(self.state.endpoints, place)
        else:
            s3 = aws.local(self.state.endpoints, place.get("region") or "us-east-1")
            endpoint = s3.get("endpoints", [{}])[0].get("s3")
        run.write(BACKEND, backend(place, endpoint).encode())
        passphrase = self.state.box.decrypt(key).decode() if key else ""
        run.env["TF_ENCRYPTION"] = encryption(passphrase, migrate=migrate)

    async def _plan(self, plan_id: str, actor: str) -> None:
        async with self.state.sessionmaker() as session:
            plan = await session.get(Plan, plan_id)
            environment = await session.get(Environment, plan.environment_id)
            outcome, message = "succeeded", None
            try:
                values = await self._secrets(session, environment.id, plan.code)
                with self._run(plan, environment) as run:
                    await self._env(run, plan, environment)
                    run.env |= {f"TF_VAR_{name}": value for name, value in values.items()}
                    async with self.init_lock:
                        await run.init()
                    # the read login may not write the bucket's lock file; a plan saves nothing
                    shown, planfile = await run.plan(*_no_lock(environment))
                types = {
                    d["key"]: d["type"] for d in [*(environment.applied or []), *plan.definitions]
                }
                # shortcut: the date counts from the plan, a day early when applied days later
                plan.changes = changes(shown, types, snapshots.removes_on(self.state.clock()))
                plan.finals = snapshots.finals(shown)
                plan.destructive = destructive(shown)
                if plan.adopt:
                    plan.live = kept_values(shown)
                plan.planfile = self.state.box.encrypt(planfile)
                plan.status = "ready"
                environment.lock_file = run.lock_file
            except TofuFailed as exc:
                plan.status, plan.error = "failed", self._error(plan_id, exc)
                outcome, message = "failed", plan.error["message"]
            except asyncio.CancelledError:
                outcome, message = ("failed", STOPPED) if self.stopping else ("ended", "Cancelled.")
                plan.status = "failed" if self.stopping else "cancelled"
                plan.error = {"code": "stopped", "message": STOPPED} if self.stopping else None
            except Exception:
                log.exception("Planning %s failed", plan_id)
                outcome, message = "failed", "The plan could not be made. The output says why."
                plan.status, plan.error = "failed", {"code": "run_failed", "message": message}
            plan.output = self.lines.get(plan_id, [])
            record, plan.audit_id = plan.audit_id, None
            row = await history.record(
                self.state, session, environment_id=plan.environment_id, kind="plan",
                actor=plan.actor or actor, started=plan.created_at,
                result=history.RESULTS[plan.status], changes=plan.changes, output=plan.output,
                message=message if outcome == "failed" else None, plan_id=plan.id,
            )  # fmt: skip
            found = row.added or row.changed or row.removed
            if row.result == "done" and (
                # a plan of the checked code that finds nothing to change settles the drift like a check would
                (
                    (environment.drift or {}).get("status") == "drifted"
                    and not found
                    and disks.without(plan.definitions)
                    == disks.without(environment.applied)  # not an edit
                    and EDIT not in (plan.live or {})
                )
                # code written from the cloud has nothing to apply: a change found is drift, seen
                # by the user who asked, so no bell
                or (environment.code and plan.code == environment.code and found)
            ):
                from omnikrux.infra import decisions  # they import the environments
                from omnikrux.infra.drift import advance

                shown = await decisions.record(session, environment, row.changes, self.state.clock())  # fmt: skip
                environment.drift, _ = advance(
                    environment.drift, row, self.state.clock().isoformat(), history.counts(shown)
                )
                if found and environment.drift["status"] == "drifted":  # expected only: no bell
                    environment.drift["noticed"] = True
            await session.commit()
            await self._finish_audit(record, outcome, message)
            if plan.status == "ready" and plan.adopt and _clean(plan.changes):
                await self._adopt_apply(session, plan, actor)

    async def _adopt_apply(self, session, plan: Plan, actor: str) -> None:
        """An adopt whose import plan changes nothing finishes on its own, audited as an apply."""
        try:
            plan.audit_id = await self.state.audit.begin_app(
                AppAuditEntry(
                    actor,
                    "infra",
                    "infra_apply",
                    "environment",
                    plan.environment_id,
                    {"plan": plan.id},
                )
            )
        except AuditUnavailable:
            return  # the plan stays ready; the user applies it
        await session.commit()
        self.phase[plan.id] = "applying"
        await self._apply(plan.id)

    async def _wait_then_apply(self, plan_id: str) -> None:
        async with self.state.sessionmaker() as session:
            plan = await session.get(Plan, plan_id)
            left = (utc(plan.apply_at) - self.state.clock()).total_seconds()
        await self.state.sleep(max(0.0, left))
        self.phase[plan_id] = "applying"  # from here Cancel no longer stops it
        await self._apply(plan_id)

    async def _apply(self, plan_id: str) -> None:
        async with self.state.sessionmaker() as session:
            plan = await session.get(Plan, plan_id)
            environment = await session.get(Environment, plan.environment_id)
            plan.status = "applying"
            await session.commit()
            outcome, message = "succeeded", None
            edit = (plan.live or {}).get(EDIT)
            began = self.state.clock()
            owners = {
                d["key"]: (d["account_id"], d["provider"])
                for d in [
                    *plan.definitions,
                    *(environment.applied or []),
                ]  # a deleted one lives where applied
            }

            held = self.state.box.decrypt(environment.state) if environment.state else None
            oci = False
            needs = ""  # what a token cloud asks of the token, said when a change is refused

            async def keep(state: bytes) -> None:
                sealed = self.state.box.encrypt(state)
                async with self.state.sessionmaker() as own:  # a failure leaves `session` usable
                    this = Environment.id == plan.environment_id
                    await own.execute(update(Environment).where(this).values(state=sealed))
                    await own.commit()
                set_committed_value(environment, "state", sealed)

            try:
                if disks.unplaced(plan.definitions):
                    raise TofuFailed(OLD_PLAN, code="old_plan")
                with self._run(plan, environment) as run:
                    run.on_state = keep
                    await self._env(run, plan, environment, write=True)
                    oci = "OCI_AUTH" in run.env
                    needs = HETZNER_WRITE if "HCLOUD_TOKEN" in run.env else ""
                    if "DIGITALOCEAN_TOKEN" in run.env:
                        needs = DO_WRITE
                    if "CLOUDFLARE_API_TOKEN" in run.env:
                        needs = CF_WRITE
                    if "PROXMOX_VE_API_TOKEN" in run.env:
                        needs = PROXMOX_WRITE
                    if "VSPHERE_PASSWORD" in run.env:
                        needs = VSPHERE_WRITE
                    async with self.init_lock:
                        await run.init()
                    for final in plan.finals or []:
                        if final["type"] == "azure_disk" and final["key"] in owners:
                            owner = owners[final["key"]]
                            await snapshots.take_azure(
                                self.state, session, final, environment.id, owner
                            )
                    try:
                        await run.apply(self.state.box.decrypt(plan.planfile))
                    finally:
                        if environment.place:  # refresh OmniKrux's read copy, done or not
                            try:
                                await keep(await run.pull())
                            except TofuFailed:
                                log.warning("Reading back the state of %s failed", environment.id)
                plan.status = "applied"
                environment.applied = plan.definitions
                if edit:  # an edit of the written code: its files become the code
                    environment.code = plan.code
                environment.last_apply_at = self.state.clock()
                environment.drift = None  # what was checked is gone: the next check says
                try:  # bookkeeping: the next scan does it too, so it never fails the apply
                    async with session.begin_nested():
                        await _forget_destroyed(session, held, environment, owners, self.state.box)
                except Exception:
                    log.exception("Forgetting what plan %s destroyed failed", plan_id)
                await session.execute(
                    delete(Secret).where(
                        Secret.environment_id == environment.id,
                        Secret.variable.not_in(sensitive_variables(plan.code)),
                    )
                )
            except TofuFailed as exc:
                failed = exc
                if oci and self.state.clock() - began >= OCI_SESSION:  # the output keeps the cause
                    failed = TofuFailed(OCI_EXPIRED, code="session_expired")
                elif needs:
                    failed = _token_refusal(failed, needs)
                plan.status, plan.error = "failed", self._error(plan_id, failed)
                outcome, message = "failed", plan.error["message"]
            except asyncio.CancelledError:
                outcome, message = "failed", STOPPED
                plan.status, plan.error = "failed", {"code": "stopped", "message": STOPPED}
            except Exception:
                log.exception("Applying %s failed", plan_id)
                outcome, message = "failed", "The apply could not finish. The output says why."
                plan.status, plan.error = "failed", {"code": "run_failed", "message": message}
            state = self.state.box.decrypt(environment.state) if environment.state else None
            session.add_all(snapshots.record(plan, state, owners, began, self.state.clock()))
            plan.output = self.lines.get(plan_id, [])
            if (
                plan.status == "failed" and plan.error
            ):  # a half-done apply says which parts did land
                plan.error = {**plan.error, "done": _done(plan.output)}
            plan.planfile = None  # applied or not, the state moved on: plan again
            record, plan.audit_id = plan.audit_id, None
            await history.record(
                self.state, session, environment_id=plan.environment_id, kind="apply",
                actor=plan.actor, started=began, result=history.RESULTS[plan.status],
                changes=plan.changes, output=plan.output, plan_id=plan.id,
                message=message or (edit["what"] if edit else None),
            )  # fmt: skip
            await session.commit()
            await self._finish_audit(record, outcome, message)
            if plan.status == "applied":
                from omnikrux.infra import places  # it imports the environments

                await places.applied(self.state, session, environment, plan)

    async def check(
        self, session, environment: Environment, code: dict, lines: list[str]
    ) -> list[dict]:
        """A plan of the code last applied or written, only to read: what the cloud changed
        since. Its plan file and refreshed state are thrown away with the run folder."""
        probe = Plan(id=uuid.uuid4().hex, code=code, definitions=environment.applied or [])
        self.lines[probe.id] = lines
        try:
            values = await self._secrets(session, environment.id, code)
            with self._run(probe, environment) as run:
                await self._env(run, probe, environment)
                run.env |= {f"TF_VAR_{name}": value for name, value in values.items()}
                async with self.init_lock:
                    await run.init()
                shown, _ = await run.plan(*_no_lock(environment))
        except TofuFailed as exc:  # the drift check keeps and shows the message
            exc.message = history.redact(exc.message, self.secrets.get(probe.id, set()))
            raise
        finally:
            self.lines.pop(probe.id, None)
            self.secrets.pop(probe.id, None)
        types = {d["key"]: d["type"] for d in environment.applied or []}
        return changes(shown, types, snapshots.removes_on(self.state.clock()))

    async def _secrets(self, session, environment_id: str, code: dict) -> dict[str, str]:
        """The value of every sensitive variable, made and stored encrypted on first use."""
        wanted = sensitive_variables(code)
        rows = {
            row.variable: row
            for row in await session.scalars(
                select(Secret).where(Secret.environment_id == environment_id)
            )
        }
        for name in wanted:
            if name not in rows:
                rows[name] = Secret(
                    id=uuid.uuid4().hex,
                    environment_id=environment_id,
                    variable=name,
                    value=self.state.box.encrypt(new_secret().encode()),
                    created_at=self.state.clock(),
                )
                session.add(rows[name])
        await session.commit()
        return {name: self.state.box.decrypt(rows[name].value).decode() for name in wanted}

    async def _finish_audit(self, record: int | None, outcome: str, message: str | None) -> None:
        if record is not None:
            await self.state.audit.finish(record, outcome, message)


async def _forget_destroyed(session, held: bytes | None, environment, owners, box) -> None:
    """What the apply destroyed leaves the inventory now, not at the next scan, so Build never
    offers to adopt it."""
    from omnikrux.infra.environments import managed_ids  # environments imports the runs
    from omnikrux.infra.sync import _regroup

    if held is None:
        return
    after = managed_ids(json.loads(box.decrypt(environment.state))) if environment.state else {}
    gone_rows = []
    for key, ids in managed_ids(json.loads(held)).items():
        if key not in owners:
            continue
        gone = ids - after.get(key, set())
        exact = any(i.startswith("arn:") for i in gone)  # a bare name ends many other ARNs
        for native in gone:
            match = func.lower(Resource.native_id) == native
            if not exact:
                match |= func.lower(Resource.native_id).endswith("/" + native, autoescape=True)
            gone_rows += await session.scalars(
                select(Resource.id).where(Resource.account_id == owners[key][0], match)
            )
    if gone_rows:
        for table in (Resource, Detail, Properties):
            column = table.id if table is Resource else table.resource_id
            await session.execute(delete(table).where(column.in_(gone_rows)))
        await _regroup(session, environment.last_apply_at)


def _no_lock(environment: Environment) -> list[str]:
    return ["-lock=false"] if environment.place else []


def _done(lines: list[str]) -> list[str]:
    """The definitions OpenTofu reported created, changed or destroyed, in order."""
    keys: list[str] = []
    for line in lines:
        match = re.match(r"(\S+): (?:Creation|Modifications|Destruction) complete", line)
        if match and (key := key_of(match[1])) and key not in keys:
            keys.append(key)
    return keys


def _clean(listed: list[dict]) -> bool:
    return all(c["action"] in ("import", "none") and not c["fields"] for c in listed)
