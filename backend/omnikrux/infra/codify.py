"""Write the code (spec 5.4 and 5.5): for each accepted state, OpenTofu reads every resource
through an import block and writes its configuration; `imported` cuts that to readable code, a
plan says what to put back, and the code is saved only once its plan imports and changes nothing.
The import itself is an apply of that plan with the scan's read login, audited as an import.

A resource OmniKrux can't settle (a value the cloud never gives back, a secret, a provider error,
a change that won't go away) is "Needs you" with a guided question; it never blocks the rest of
its state. Foundation states go first, the others two at a time. Each state's progress is kept,
so a restart starts the unfinished states again; every step can run twice."""

import asyncio
import logging
import re
import uuid
from collections import deque

from sqlalchemy import delete, select

from omnikrux.audit.store import AppAuditEntry, AuditUnavailable
from omnikrux.infra.codegen import (
    aws,
    azure,
    cloudflare,
    digitalocean,
    gcp,
    hetzner,
    oci,
    proxmox,
    vsphere,
)
from omnikrux.infra.codegen import imported as m
from omnikrux.infra.engine.creds import cloud_env
from omnikrux.infra.engine.runs import Busy, new_secret
from omnikrux.infra.engine.tofu import Run, TofuFailed
from omnikrux.infra.history import SHORTEST_SECRET, redact
from omnikrux.infra.models import (
    CodifyRun,
    Environment,
    Question,
    Resource,
    Secret,
    SplitMember,
    SplitState,
)
from omnikrux.infra.routes import iso
from omnikrux.infra.split_routes import gone_by_environment

LIMIT = 2  # states written at once; each runs its own OpenTofu and provider
SAID = 8  # lines of OpenTofu output kept for a failure that gives no reason
PLANS = 6  # plans per state: one to read, three to put back, one without what failed, spare
ENDED = ("done", "needs_you", "failed", "cancelled")
STOPPED = "Writing the code was cancelled. What was done is kept."
NOT_STARTED = "Not started."
UNCHANGED = "Already written, not planned again. Use Check against the cloud in Build."
IN_BUCKET = "The state lives in a bucket. Move it back into OmniKrux to write its code again."
BUILD_BUSY = "A run is going in Build for this state, so its code was not written again."
UNSETTLED = "OmniKrux could not write code for this resource that leaves it unchanged."
REFUSED = re.compile(r"(?i)AccessDenied|not authorized|UnauthorizedOperation|Forbidden")
CHOICES = {
    "generate": "Make a new one in OmniKrux, used from the next change on",
    "keep": "Keep the cloud's value as an OmniKrux secret",
    "secret": "Use an OmniKrux secret",
    "ignore": "Leave it out of the code, with a reason",
    "retry": "Try again",
    "leave_out": "Leave this resource out of the code",
}
NEVER = "The cloud never gives this value back, so the code can't hold the one in use."
RETURNED = "This value looks like a secret. Secrets never go into the code."
TANGLED = "This value looks like a secret and sits inside a longer value."
GENERATED = "The cloud keeps its own value; OmniKrux's is used once you change it."
log = logging.getLogger(__name__)


class Cancelled(Exception):
    pass


def gate(shown: dict) -> str | None:
    """Why this plan may not be applied, or None: only imports, and updates of what lives in
    OpenTofu's state alone, pass."""
    for entry in shown.get("resource_changes") or []:
        if entry.get("mode") == "data":
            continue
        change = entry.get("change") or {}
        actions = change.get("actions") or []
        if actions in (["no-op"], ["read"]):
            continue
        if actions == ["update"] and not m.differs(change) - m.STATE_ONLY.get(entry["type"], set()):
            continue
        verb = "replace" if "delete" in actions and "create" in actions else "/".join(actions)
        return f"The plan would {verb} {entry['address']}, so nothing was imported."
    return None


def leaked(files: dict[str, str], values: set[str]) -> bool:
    text = "\n".join(files.values())
    return any(len(v) >= SHORTEST_SECRET and v in text for v in values)


def _need_you(count: int) -> str:
    return "1 resource needs you." if count == 1 else f"{count} resources need you."


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def _variable(name: str) -> str:
    return f'variable "{name}" {{\n  type      = string\n  sensitive = true\n}}\n'


def _ask(piece: m.Piece, kind: str, label: str, message: str, choices: list[str],
         path: str | None = None) -> dict:  # fmt: skip
    return {"resource_id": piece.resource_id, "kind": kind, "path": path, "label": label,
            "message": message, "choices": choices, "suggested": choices[0]}  # fmt: skip


class Work:
    """One state on its way into code; lives for one run of `Codify._write`."""

    def __init__(
        self, provider, region, endpoints, schema: dict, answers: dict, secret_values: dict
    ):
        self.provider = provider
        self.region = region
        self.endpoints = endpoints
        self.schema = schema
        self.answers = answers  # (resource id, path) to answer
        self.secret_values = secret_values  # secret id to value, for "use an OmniKrux secret"
        self.refs: dict[str, str] = {}
        self.pieces: list[m.Piece] = []
        self.asks: list[dict] = []
        self.failed: dict[str, str] = {}  # resource id to the provider's words
        self.found: set[str] = set()  # every secret value seen: never in the saved code
        self.variables: dict[str, str] = {}  # new sensitive variable to its value

    @property
    def live(self) -> list[m.Piece]:
        out = {a["resource_id"] for a in self.asks} | set(self.failed)
        return [p for p in self.pieces if p.resource_id not in out]

    def fail(self, piece: m.Piece, message: str) -> None:
        self.failed.setdefault(piece.resource_id, message)

    def polish(self, piece: m.Piece) -> None:
        piece.items = m.least(piece.tf, piece.generated, self.schema[piece.tf], self.region)
        piece.extra, piece.ignore, piece.reasons = [], [], []
        m.fix(piece)
        never = m.NEVER.get(piece.tf)
        managed = {i.name: i for i in piece.generated}.get(m.MANAGED.get(piece.tf, ""))
        if never and not (managed and managed.value == "true"):
            answer = self.answers.get((piece.resource_id, never))
            if answer is None:
                self.asks.append(_ask(piece, "never_returned", never, NEVER,
                                      ["generate", "secret", "ignore"], never))  # fmt: skip
            else:
                self._never(piece, never, answer)
        self.settle(piece)

    def settle(self, piece: m.Piece) -> None:
        """References for raw ids, then every secret out of the code or asked about."""
        piece.items = m.references(piece.items, self.refs)
        for found in m.secrets(piece.items, piece.tf):
            self.found.add(found.value)
            answer = self.answers.get((piece.resource_id, found.path))
            if answer is None:
                choices = ["keep", "secret", "ignore"] if found.line else ["ignore", "leave_out"]
                message = RETURNED if found.line else TANGLED
                self.asks.append(_ask(piece, "returned_secret", found.label, message, choices,
                                      found.path))  # fmt: skip
            elif answer["choice"] in ("keep", "secret") and found.line:
                variable = f"{piece.name}__{_slug(found.label)}"
                value = (
                    self.secret_values[answer["secret_id"]]
                    if answer["choice"] == "secret"
                    else m.unquote(found.value)
                )  # the value, not as the code writes it
                m.to_variable(found, variable)
                self.variables[variable] = value
            else:
                self._ignore(piece, found, answer.get("reason"))

    def _never(self, piece: m.Piece, name: str, answer: dict) -> None:
        if answer["choice"] == "ignore":
            piece.reasons.append(f"{name}: {answer.get('reason') or 'left out'}")
            return
        variable = f"{piece.name}__{name}"
        value = new_secret()
        if answer["choice"] == "secret":
            value = self.secret_values[answer["secret_id"]]
        piece.extra.append(f"  {name} = var.{variable}")
        piece.ignore.append(name)
        piece.reasons.append(f"{name}: {GENERATED}")
        self.variables[variable] = value

    def _ignore(self, piece: m.Piece, found: m.Found, reason: str | None) -> None:
        if found.line:
            m.drop_line(found)
            piece.ignore.append(found.path)
        else:  # the secret sits inside a longer value: that whole argument stays out
            top = found.path.split(".")[0].split("[")[0]
            piece.items = [i for i in piece.items if i.name != top]
            piece.ignore.append(top)
        piece.reasons.append(f"{found.label}: {reason or 'left out of the code'}")

    def files(self, code: dict, lookups: dict, with_imports: bool, pieces: bool = True) -> dict:
        """The state's files: what was written before, then what this run adds."""
        files = dict(code)
        files["main.tf"] = m.providers(self.provider, self.region, self.endpoints)
        live = self.live
        text = "\n".join(p.text() for p in live) if pieces else ""
        data = [t for expr, t in lookups.items() if expr in text]
        variables = [_variable(v) for v in sorted(self.variables) if f"var.{v}" in text]
        for name, added in (("lookups.tf", data), ("variables.tf", variables)):
            new = [t for t in added if t not in files.get(name, "")]
            if new:
                files[name] = files.get(name, "") + "".join(new)
        for piece in live if pieces else []:
            name = m.file_of(piece.type)
            files[name] = files.get(name, "") + piece.text()
        if with_imports and live:
            files["imports.tf"] = "".join(m.import_block(p, self.region) for p in live)
        return files


def _blame(files: dict[str, str], error: dict) -> str | None:
    """The address an error is about: its own, or the resource block around the line it names."""
    if error.get("address"):
        return error["address"].split("[")[0]
    lines = files.get(error.get("file") or "", "").splitlines()[: error.get("line") or 0]
    for line in reversed(lines):  # a resource block, or an import block's `to`
        head = re.match(r'resource "([\w-]+)" "([\w-]+)"|\s*to\s*=\s*([\w.-]+)$', line)
        if head:
            return head.group(3) or f"{head.group(1)}.{head.group(2)}"
    return None


class Codify:
    def __init__(self, state) -> None:
        self.state = state  # app.state: sessionmaker, runs, hub_cloud, endpoints, box, audit
        self.make_run = Run  # tests script OpenTofu here
        self.tasks: dict[str, asyncio.Task] = {}
        self.progress: dict[str, list[dict]] = {}
        self.cancelled: set[str] = set()
        self.lock = asyncio.Lock()  # one writer of a run's progress at a time
        self.schema: dict | None = None  # the provider's schema, cut to the types we write
        self.accepting: set[str] = set()  # runs that still take states into their queue
        # shortcut: the queue is in memory, a restart drops it and Write the code does it again
        self.again: set[str] = set()  # states to write again before the run ends
        self.hidden: dict[str, set[str]] = {}  # state id to the secrets its run has seen
        self.said: dict[str, deque[str]] = {}  # state id to the last lines OpenTofu printed

    @property
    def runs(self):
        return self.state.runs

    @property
    def active(self) -> str | None:
        """The run going now. There is never a second one: new work joins its queue."""
        return next(iter(self.accepting - self.cancelled), None)

    def queue(self, state: SplitState) -> str:
        """Has the active run write this state once more, shown as waiting at once (one still
        waiting reads it anyway). Returns the run's id; `save_progress` it after."""
        run_id = self.active
        entries = self.progress[run_id]
        one = next((e for e in entries if e["state_id"] == state.id), None)
        if one is not None and one["step"] == "waiting":
            return run_id
        self.again.add(state.id)
        if one is None:
            one = {"state_id": state.id, "name": state.name, "kind": state.kind}
            entries.append(one)
        if one.get("step") in (None, *ENDED):  # one in a step now says so until it ends
            one.update(environment_id=state.environment_id, step="waiting", changes_left=None,
                       message=None)  # fmt: skip
        return run_id

    async def begin(self, states: list[SplitState], actor: str) -> CodifyRun:
        """A new run for these accepted states; Busy (and no run) if a run is going already or
        one of these has a run in Build."""
        if self.active:
            raise Busy
        row = CodifyRun(
            id=uuid.uuid4().hex, status="running", actor=actor, cancel=False,
            states=[{"state_id": s.id, "environment_id": s.environment_id, "name": s.name,
                     "kind": s.kind, "step": "waiting", "changes_left": None, "message": None}
                    for s in states],
            created_at=self.state.clock(),
        )  # fmt: skip
        claimed = self._claim(row)  # before any await: Busy leaves nothing behind
        self.accepting.add(row.id)
        try:
            async with self.state.sessionmaker() as session:
                session.add(row)
                await session.commit()
        except BaseException:
            self.accepting.discard(row.id)
            for environment_id in claimed:
                self.runs.release(environment_id)
            raise
        self._launch(row)
        return row

    def start(self, run: CodifyRun) -> None:
        """Claims every state's environment first: Busy if one has a run going."""
        self._claim(run)
        self._launch(run)

    def _claim(self, run: CodifyRun) -> list[str]:
        claimed = []
        try:
            for one in run.states:
                if one["step"] not in ENDED:
                    self.runs.claim(one["environment_id"])
                    claimed.append(one["environment_id"])
        except Exception:
            for environment_id in claimed:
                self.runs.release(environment_id)
            raise
        return claimed

    def _launch(self, run: CodifyRun) -> None:
        self.progress[run.id] = [dict(one) for one in run.states]
        self.accepting.add(run.id)
        task = asyncio.create_task(self._run(run.id))
        self.tasks[run.id] = task
        task.add_done_callback(lambda _t, run_id=run.id: self.tasks.pop(run_id, None))

    def cancel(self, run_id: str) -> None:
        self.cancelled.add(run_id)
        self.again.clear()

    async def recover(self) -> None:
        """After a restart: a run that was going starts its unfinished states again."""
        async with self.state.sessionmaker() as session:
            rows = await session.scalars(select(CodifyRun).where(CodifyRun.status == "running"))
            for row in rows.all():
                row.states = [
                    one if one["step"] in ENDED else one | {"step": "waiting", "message": None}
                    for one in row.states
                ]
                if row.cancel:
                    self.cancelled.add(row.id)
                await session.commit()
                self.start(row)

    async def close(self) -> None:
        tasks = list(self.tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def save_progress(self, run_id: str, **row) -> None:
        async with self.lock, self.state.sessionmaker() as session:
            if run_id not in self.progress:  # the run ended meanwhile and saved itself
                return
            run = await session.get(CodifyRun, run_id)
            run.states = [dict(one) for one in self.progress[run_id]]
            for name, value in row.items():
                setattr(run, name, value)
            await session.commit()

    async def _step(self, run_id: str, state_id: str, **fields) -> None:
        if fields.get("step") not in ENDED and run_id in self.cancelled:
            raise Cancelled
        for one in self.progress[run_id]:
            if one["state_id"] == state_id:
                one.update(fields)
        await self.save_progress(run_id)

    async def _run(self, run_id: str) -> None:
        limit = asyncio.Semaphore(LIMIT)
        states = self.progress[run_id]
        # the claimed ones, read now: a state queued meanwhile shows waiting but goes via `again`
        first = [one for one in states if one["step"] not in ENDED]
        try:
            for kind in ("foundation", "service"):
                await asyncio.gather(*(
                    self._one(run_id, one, limit) for one in first
                    if (one.get("kind") == "foundation") == (kind == "foundation")
                ))  # fmt: skip
            while self.again and run_id not in self.cancelled:
                await self._once_more(run_id, self.again.pop(), limit)
        finally:  # no await since the queue was seen empty: nothing is added and then lost
            self.accepting.discard(run_id)
        for one in states:  # queued, then cancelled or no longer accepted
            if one["step"] == "waiting":
                one.update(step="cancelled", message=NOT_STARTED)
        status = "cancelled" if run_id in self.cancelled else "done"
        await self.save_progress(run_id, status=status, finished_at=self.state.clock())
        self.cancelled.discard(run_id)
        self.progress.pop(run_id, None)

    async def _once_more(self, run_id: str, state_id: str, limit: asyncio.Semaphore) -> None:
        async with self.state.sessionmaker() as session:
            state = await session.get(SplitState, state_id)
        if state is None or state.environment_id is None:
            return
        states = self.progress[run_id]
        one = next((e for e in states if e["state_id"] == state_id), None)
        if one is None:
            one = {"state_id": state.id, "name": state.name, "kind": state.kind}
            states.append(one)
        one.update(environment_id=state.environment_id, step="waiting", changes_left=None,
                   message=None)  # fmt: skip
        try:
            self.runs.claim(state.environment_id)
        except Busy:
            await self._step(run_id, state_id, step="failed", message=BUILD_BUSY)
            return
        await self._one(run_id, one, limit)

    async def _one(self, run_id: str, one: dict, limit: asyncio.Semaphore) -> None:
        state_id, environment_id = one["state_id"], one["environment_id"]
        try:
            async with limit:
                await self._write(run_id, state_id, environment_id)
        except Cancelled:
            message = NOT_STARTED if one["step"] == "waiting" else STOPPED
            await self._step(run_id, state_id, step="cancelled", message=message)
        except TofuFailed as exc:
            step = "needs_you" if REFUSED.search(exc.message) else "failed"
            hidden = self.hidden.get(state_id, set())
            said = redact("\n".join(self.said.get(state_id, ())), hidden)
            # one plain sentence on the screen; OpenTofu's own lines go to the log beside it
            message = exc.message
            if said:
                message = message.replace("The output says why.", "The log says why.")
            await self._step(run_id, state_id, step=step, message=redact(message, hidden),
                             log=said or None)  # fmt: skip
        except asyncio.CancelledError:
            raise  # OmniKrux is stopping: the state stays unfinished and starts again
        except Exception:
            log.exception("Writing the code for %s failed", state_id)
            message = "Writing the code stopped with an error. Try again; the log says why."
            await self._step(run_id, state_id, step="failed", message=message)
        finally:
            self.hidden.pop(state_id, None)
            self.said.pop(state_id, None)
            self.runs.release(environment_id)

    async def _schema(self, run: Run) -> dict:
        if self.schema is None:
            self.schema = m.schema_of(await run.schema(), {t for t, _ in m.TYPES.values()})
        return self.schema

    async def _env(self, run: Run, account_id: str, provider: str) -> None:
        run.env |= await cloud_env(self.state.hub_cloud, {account_id: provider}, run.folder)
        try:
            local = {
                "azure": azure.local_env,
                "gcp": gcp.local_env,
                "oci": oci.local_env,
                "hetzner": hetzner.local_env,
                "digitalocean": digitalocean.local_env,
                "cloudflare": cloudflare.local_env,
                "proxmox": proxmox.local_env,
                "vsphere": vsphere.local_env,
            }.get(provider, aws.local_env)
            run.env |= local(self.state.endpoints)
        except ValueError as exc:
            raise TofuFailed(str(exc), code="invalid") from None
        run.env |= self.runs.extra_env

    async def _write(self, run_id: str, state_id: str, environment_id: str) -> None:
        await self._step(run_id, state_id, step="writing", changes_left=None, message=None,
                         log=None, started_at=iso(self.state.clock()))  # fmt: skip
        async with self.state.sessionmaker() as session:
            state = await session.get(SplitState, state_id)
            environment = await session.get(Environment, environment_id)
            if environment is not None and environment.place:  # imports would miss the bucket
                raise TofuFailed(IN_BUCKET)
            members = (await session.scalars(
                select(SplitMember).where(SplitMember.state_id == state_id)
            )).all()  # fmt: skip
            rows = {r.id: r for r in await session.scalars(
                select(Resource).where(Resource.id.in_([x.resource_id for x in members]))
            )}  # fmt: skip
            answered = (await session.scalars(
                select(Question).where(
                    Question.resource_id.in_(list(rows)), Question.answer.is_not(None)
                )
            )).all()  # fmt: skip
            secret_values = {
                row.id: self.state.box.decrypt(row.value).decode()
                for row in await session.scalars(
                    select(Secret).where(
                        Secret.id.in_([q.answer.get("secret_id") for q in answered])
                    )
                )
            }
            # an answer whose secret was removed with its environment is asked again
            dangling = [q for q in answered if q.answer.get("choice") == "secret"
                        and q.answer.get("secret_id") not in secret_values]  # fmt: skip
            for question in dangling:
                await session.delete(question)
            if dangling:
                await session.commit()
            answers = {
                (q.resource_id, q.path or q.kind): q.answer for q in answered if q not in dangling
            }
            own = {
                row.variable: self.state.box.decrypt(row.value).decode()
                for row in await session.scalars(
                    select(Secret).where(Secret.environment_id == environment_id)
                )
            }
            lookups, other = await self._lookups(session, state)
            gone = (await gone_by_environment(session)).get(environment_id, 0)
        provider = next((r.provider for r in rows.values()), "aws")  # a state is one provider
        region = environment.region or next((r.region for r in rows.values() if r.region), "")
        if provider == "aws":
            region = aws.provider(region, None)["region"]
        code = dict(environment.code or {})
        todo = [x for x in members if x.status == "not_yet" and x.resource_id in rows]
        if not todo:  # no plan runs here, so nothing is said about changes
            asked = sum(x.status == "needs_you" and x.resource_id in rows for x in members)
            message = UNCHANGED
            if gone:
                one = "resource no longer exists" if gone == 1 else "resources no longer exist"
                message = f"Out of date: {gone} {one}."
            elif asked:
                message = _need_you(asked)
            elif not rows:
                message = "Nothing was written: its resources are no longer in the cloud."
            await self._step(run_id, state_id, step="needs_you" if asked else "done",
                             changes_left=None, message=message)  # fmt: skip
            return

        self.hidden[state_id] = set(own.values()) | set(secret_values.values())
        said = self.said[state_id] = deque(maxlen=SAID)
        with self.make_run(
            tofu=self.runs.tofu,
            cache=self.runs.cache,
            files={"main.tf": m.providers(provider, region, self.state.endpoints)},
            state=self.state.box.decrypt(environment.state) if environment.state else None,
            lock_file=environment.lock_file,
            on_line=said.append,
        ) as run:
            await self._env(run, state.account_id, provider)
            logins = ("AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "GOOGLE_OAUTH_ACCESS_TOKEN")
            self.hidden[state_id] |= {run.env[name] for name in logins if name in run.env}
            run.env |= {f"TF_VAR_{name}": value for name, value in own.items()}
            async with self.runs.init_lock:
                await run.init()
            schema = await self._schema(run)
            work = Work(provider, region, self.state.endpoints, schema, answers, secret_values)
            work.found |= set(own.values()) | set(secret_values.values())
            self.hidden[state_id] = work.found
            unsupported = self._pieces(work, members, todo, rows)
            work.refs |= {k: v for k, v in other.items() if k not in work.refs}
            await self._generate(run, work, code)

            await self._step(run_id, state_id, step="polishing")
            for piece in work.live:
                work.polish(piece)

            shown, planfile = await self._settle(run_id, state_id, run, work, code, lookups)
            reason = gate(shown)
            if reason:
                raise TofuFailed(reason, code="changes")
            files = work.files(code, lookups, with_imports=False)
            if leaked(files, work.found | set(own.values()) | set(work.variables.values())):
                raise TofuFailed("A secret was about to be saved in the code, so nothing was "
                                 "saved. Leave that resource out and try again.")  # fmt: skip
            if any((e.get("change") or {}).get("importing") for e in
                   shown.get("resource_changes") or []):  # fmt: skip
                await self._step(run_id, state_id, step="importing")
                await self._import(run_id, run, planfile, environment_id, work.found)
            self._write_files(run, files)
            await run.fmt()
            files = {name: (run.read(name) or b"").decode() for name in files}
            await self._save(environment_id, state_id, work, files, unsupported, run)
        left = len(work.asks) + len(work.failed) + len(unsupported)
        await self._step(run_id, state_id, step="needs_you" if left else "done", changes_left=0,
                         message=_need_you(left) if left else None)  # fmt: skip
        async with self.lock, self.state.sessionmaker() as session:
            run_row = await session.get(CodifyRun, run_id)
            run_row.planned_at = self.state.clock()
            await session.commit()

    def _pieces(self, work: Work, members, todo, rows) -> list[str]:
        """A piece per resource to write; answers the ids of types OmniKrux can't write yet."""
        used = {x.address.split(".")[1] for x in members if x.address}
        unsupported = []
        for member in members:
            row = rows.get(member.resource_id)
            if row is None or m.tf_type(row.type) is None:
                if member in todo:
                    unsupported.append(member.resource_id)
                continue
            tf = m.tf_type(row.type)
            native = m.import_id(row.type, row.native_id, row.cells)
            if member in todo:
                piece = m.Piece(row.id, row.type, tf, m.name_of(row.name, used), native,
                                row.region or work.region)  # fmt: skip
                work.pieces.append(piece)
                address = piece.address
            elif member.address:
                address = member.address
            else:
                continue
            work.refs |= m.referable(tf, address, native, row.native_id)
        return unsupported

    async def _lookups(self, session, state: SplitState) -> tuple[dict, dict]:
        """`data` lookups for what other accepted states hold: expression head to its block, and
        literal to expression."""
        rows = await session.execute(
            select(Resource)
            .join(SplitMember, SplitMember.resource_id == Resource.id)
            .join(SplitState, SplitState.id == SplitMember.state_id)
            .where(
                SplitState.id != state.id,
                SplitState.environment_id.is_not(None),
                SplitState.account_id == state.account_id,
            )
        )
        blocks, literals = {}, {}
        for (row,) in rows:
            tf = m.tf_type(row.type)
            if tf is None or tf not in m.LOOKUPS:
                continue
            native = m.import_id(row.type, row.native_id, row.cells)
            name = m.lookup_name(tf, native)
            found = m.lookup(tf, name, native, row.native_id)
            if found:
                blocks[f"data.{tf}.{name}."], literals = found[0], literals | found[1]
        return blocks, literals

    async def _generate(self, run: Run, work: Work, code: dict) -> None:
        """OpenTofu reads each resource and writes all it read; what it can't read needs you."""
        files = work.files(code, {}, with_imports=True, pieces=False)
        self._write_files(run, files)
        try:
            await run.plan("-generate-config-out=generated.tf")
        except TofuFailed as exc:  # expected: the generated config has arguments that clash
            first = exc
        else:
            first = None
        text = (run.read("generated.tf") or b"").decode()
        generated = m.parse(text)
        work.found |= {f.value for address, items in generated.items()
                       for f in m.secrets(items, address.split(".")[0])}  # fmt: skip
        reasons = {_blame(files, e): e["message"] for e in run.errors}
        for piece in work.pieces:
            if piece.address in generated:
                piece.generated = generated[piece.address]
            else:
                work.fail(piece, reasons.get(piece.address) or "OpenTofu could not read it.")
        if not generated and first is not None and None in reasons:
            raise first  # nothing read, and not because of one resource: the state stops

    def _write_files(self, run: Run, files: dict[str, str]) -> None:
        for path in run.folder.glob("*.tf"):
            path.unlink()
        for name, text in files.items():
            run.write(name, text.encode())

    async def _settle(self, run_id, state_id, run, work: Work, code, lookups) -> tuple[dict, bytes]:
        """Plans until nothing changes: puts back what differs, sets aside what won't settle."""
        last_round = False
        for number in range(PLANS):
            files = work.files(code, lookups, with_imports=True)
            self._write_files(run, files)
            run.env |= {f"TF_VAR_{name}": value for name, value in work.variables.items()}
            await self._step(run_id, state_id, step="planning")
            try:
                shown, planfile = await run.plan()
            except TofuFailed as exc:
                by_address = {p.address: p for p in work.live}
                blamed = [(by_address.get(_blame(files, e)), e) for e in run.errors]
                if any(p is None for p, _ in blamed) or not blamed:
                    if "Cycle" in exc.message and work.refs:
                        work.refs = {}  # references that go round in a circle: raw ids instead
                        for piece in work.live:
                            work.polish(piece)
                        continue
                    raise
                for piece, error in blamed:
                    work.fail(piece, error["message"])
                continue
            changing = self._changing(shown, work)
            await self._step(run_id, state_id, changes_left=len(changing))
            if not changing:
                return shown, planfile
            for piece, names in changing.items():
                if last_round or not piece.put_back(names, work.schema[piece.tf]) < names:
                    changes = ", ".join(sorted(names)) or "the whole resource"
                    work.fail(piece, f"The code still changes {changes}.")
                else:
                    work.settle(piece)
            last_round = number >= PLANS - 3
        raise TofuFailed("The plan kept changing, so nothing was imported. Try again.")

    def _changing(self, shown: dict, work: Work) -> dict[m.Piece, set[str]]:
        by_address = {p.address: p for p in work.live}
        out = {}
        for entry in shown.get("resource_changes") or []:
            change = entry.get("change") or {}
            actions = change.get("actions") or []
            if entry.get("mode") == "data" or actions in (["no-op"], ["read"]):
                continue
            names = m.differs(change) - m.STATE_ONLY.get(entry["type"], set())
            if actions == ["update"] and not names:
                continue
            piece = by_address.get(entry["address"])
            if piece is None:  # code written before no longer matches: the gate says so
                continue
            out[piece] = names
        return out

    async def _import(self, run_id, run: Run, planfile: bytes, environment_id, hidden) -> None:
        """Imports only. The state they make is saved with the code (`_save`), never alone: a
        state that holds what the code lacks would have Build delete it."""
        async with self.state.sessionmaker() as session:
            environment = await session.get(Environment, environment_id)
            row = await session.get(CodifyRun, run_id)
            entry = AppAuditEntry(row.actor, "infra", "infra_import", "environment",
                                  f"{environment.service}/{environment.name}")  # fmt: skip
            try:
                record = await self.state.audit.begin_app(entry)
            except AuditUnavailable:
                raise TofuFailed("The audit log can't be reached, so nothing was imported.",
                                 code="no_audit") from None  # fmt: skip

            outcome, message = "succeeded", None
            try:
                await run.apply(planfile)
            except TofuFailed as exc:
                outcome, message = "failed", redact(exc.message, hidden)
                raise
            except BaseException:
                outcome, message = "failed", STOPPED
                raise
            finally:
                await self.state.audit.finish(record, outcome, message)

    async def _save(self, environment_id, state_id, work: Work, files, unsupported, run: Run):
        """The code with its state, its secrets (encrypted), each member's status and the
        questions, in one commit."""
        now = self.state.clock()
        async with self.state.splitter.lock, self.state.sessionmaker() as session:
            environment = await session.get(Environment, environment_id)
            environment.code = files
            environment.drift = None  # checked against the code before: the next check says
            environment.lock_file = run.lock_file
            if run.state:
                environment.state = self.state.box.encrypt(run.state)
            for name, value in work.variables.items():
                await session.execute(delete(Secret).where(
                    Secret.environment_id == environment_id, Secret.variable == name))  # fmt: skip
                session.add(Secret(id=uuid.uuid4().hex, environment_id=environment_id,
                                   variable=name, value=self.state.box.encrypt(value.encode()),
                                   created_at=now))  # fmt: skip
            members = {
                x.resource_id: x
                for x in await session.scalars(
                    select(SplitMember).where(SplitMember.state_id == state_id)
                )
            }
            for piece in work.live:
                member = members[piece.resource_id]
                member.status = "exceptions" if piece.reasons else "in_code"
                member.exception_reason = "; ".join(piece.reasons) or None
                member.address = piece.address
            asks = list(work.asks)
            for resource_id, message in work.failed.items():
                asks.append({"resource_id": resource_id, "kind": "failed", "path": None,
                             "label": "Import",
                             "message": f"{UNSETTLED} {redact(message, work.found)}",
                             "choices": ["leave_out", "retry"], "suggested": "leave_out"})  # fmt: skip
            for resource_id in unsupported:
                asks.append({"resource_id": resource_id, "kind": "failed", "path": None,
                             "label": "Type", "suggested": "leave_out", "choices": ["leave_out"],
                             "message": "OmniKrux can't write code for this type yet."})  # fmt: skip
            # this run's questions replace the open ones about what it wrote
            done = [p.resource_id for p in work.pieces] + list(unsupported)
            await session.execute(delete(Question).where(
                Question.resource_id.in_(done), Question.answer.is_(None),
                Question.kind != "two_states",
            ))  # fmt: skip
            for ask in asks:
                members[ask["resource_id"]].status = "needs_you"
                session.add(Question(id=uuid.uuid4().hex, state_id=state_id, created_at=now,
                                     **ask))  # fmt: skip
            await session.commit()
        from omnikrux.infra import history, places  # places builds on this module

        places.commit_soon(
            self.state, environment_id, "Write the code from the state", history.AUTOMATIC
        )
