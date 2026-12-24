"""Building: environments, their definitions, plans and applies, adopt, drift and secrets. The
code comes from `codegen`; the runs from `engine.runs`. Every plan, apply, cancel, adopt,
protection switch and secret reveal is audited through the hub before it happens."""

import asyncio
import hashlib
import importlib
import json
import logging
import re
import uuid
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError

from omnikrux.audit.store import Action, AppAuditEntry, AuditUnavailable, actor_of, no_audit_message
from omnikrux.cloud.http import CloudError
from omnikrux.infra import approvals, catalog, history, rules
from omnikrux.infra.codegen import aws, disks
from omnikrux.infra.engine.runs import EDIT, ONE_ACCOUNT, WAIT, Busy
from omnikrux.infra.engine.tofu import key_of
from omnikrux.infra.models import (
    Account,
    Coverage,
    Detail,
    Drift,
    Environment,
    Group,
    History,
    Plan,
    Question,
    Resource,
    Secret,
    Snapshot,
    SplitMember,
    SplitState,
    utc,
)
from omnikrux.infra.routes import Session, fail, iso, read_detail, save_detail, view
from omnikrux.infra.snapshots import KEPT, OPEN, ctx_for, removes_day, still_there
from omnikrux.infra.sync import CODABLE
from omnikrux.security import compliance
from omnikrux.security.identity import identity_of, require, scopes

KEY = r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$"
TYPES = Literal[
    "vm", "disk", "network", "firewall", "database", "bucket", "dns_zone", "load_balancer",
    "certificate", "kubernetes",
]  # fmt: skip
PROVIDERS = Literal["aws", "azure", "gcp", "hetzner", "oci", "digitalocean", "cloudflare",
                    "proxmox", "vsphere"]  # fmt: skip
MAX_DEFINITION = 64 * 1024
OTHER_IAC = ("terraform", "opentofu", "pulumi", "cloudformation", "crossplane")
OTHER_TOOL = (
    "Another tool (Terraform, CloudFormation, Pulumi) seems to manage it. Tick it to bring it in."
)
log = logging.getLogger(__name__)
RUN_GOING = "A change is running or waiting in this environment. Wait for it or cancel it."
APPLY_GOING = "An apply is running. It cannot be cancelled. Plan again when it ends."
ENDED = ("applied", "failed", "cancelled")
# core values an adopted resource's code can't be written without; some clouds have none to read
NEEDED = {
    "vm": ("size", "image"),
    "disk": ("size_gb",),
    "network": ("cidr",),
    "database": ("engine", "version", "size", "storage_gb"),
}
NOT_NEEDED = {("gcp", "network", "cidr"), ("gcp", "database", "storage_gb"),
              ("azure", "database", "storage_gb")}  # fmt: skip
WORDS = {"size_gb": "size", "storage_gb": "storage size", "cidr": "address range"}

router = APIRouter()


class Link(BaseModel):
    model_config = ConfigDict(extra="forbid")
    to: str = Field(pattern=KEY)
    kind: Literal["network", "firewall", "target", "record", "attach"]


class Definition(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(pattern=KEY)
    type: TYPES
    provider: PROVIDERS
    account_id: str = Field(min_length=1, max_length=200)
    region: str = Field(default="", max_length=100)
    core: dict = Field(default_factory=dict)
    extras: dict = Field(default_factory=dict)
    links: list[Link] = Field(default_factory=list, max_length=200)
    adopted_from: str | None = Field(default=None, max_length=500)

    @field_validator("extras", "core")
    @classmethod
    def small(cls, value: dict) -> dict:
        if len(json.dumps(value)) > MAX_DEFINITION:
            raise ValueError("is too large")
        return value


def name_field(**more):
    return Field(min_length=1, max_length=100, pattern=r"^[^\x00-\x1f]+$", **more)


class NewEnvironment(BaseModel):
    service: str = Field(pattern=KEY, max_length=63)
    name: str = Field(pattern=KEY, max_length=63)
    account_id: str = Field(min_length=1, max_length=200)
    region: str | None = Field(default=None, max_length=100)


class EnvironmentPatch(BaseModel):
    protected: bool | None = None
    name: str | None = name_field(default=None)


class Definitions(BaseModel):
    definitions: list[Definition] = Field(max_length=500)
    version: str | None = Field(
        default=None,
        max_length=64,
        description="The `version` of the definitions this list was made from. If another save "
        "came in since, the answer is 409 `changed` and nothing is written. Left out, the save "
        "overwrites whatever is stored, as it always did.",
    )


class Confirm(compliance.ReasonIn):
    confirm_name: str | None = Field(default=None, max_length=100)


class Adopt(BaseModel):
    service: str = Field(min_length=1, max_length=300)
    environment: str = Field(default="", max_length=300)
    include: list[str] = Field(default_factory=list, max_length=1000)
    preview: bool = False


MISSING = (
    "It is gone from the cloud, so there is no live value to keep. Put it back, or delete "
    "its block and apply."
)


class DriftChoice(BaseModel):
    choice: Literal["keep", "revert"]


def codegen(request: Request):
    """The translator; tests hand in their own (`create_app(codegen=...)`)."""
    return request.app.state.codegen or importlib.import_module("omnikrux.infra.codegen")


async def begin(
    request: Request, action: Action, kind: str, name: str, details: dict, actor: str | None = None
) -> int:
    """The `started` record's id; 503 (nothing changes) when the hub can't write it. `actor`:
    someone other than the caller (the requester of an approved change)."""
    try:
        return await request.app.state.audit.begin_app(
            AppAuditEntry(actor or actor_of(request), "infra", action, kind, name, details)
        )
    except AuditUnavailable as exc:
        raise fail(503, "audit_unavailable", no_audit_message(exc)) from None


async def finish(request: Request, record: int, ok: bool, message: str | None = None) -> None:
    await request.app.state.audit.finish(record, "succeeded" if ok else "failed", message)


def label(environment: Environment) -> str:
    return f"{environment.service}/{environment.name}"


def version_of(code: dict | None) -> str:
    """What an edit of the written code started from: it plans only if the code is still this."""
    return hashlib.sha256(json.dumps(code or {}, sort_keys=True).encode()).hexdigest()[:16]


def definitions_version(definitions: list[dict] | None) -> str:
    """The stamp of the stored definitions, from the same normal form a save compares with."""
    return version_of({"definitions": comparable(definitions)})


CHANGED = "Someone else saved this environment since you opened it. Your last change is not saved."
_saving: dict[str, asyncio.Lock] = {}


def saving(environment_id: str) -> asyncio.Lock:
    """One writer of an environment's definitions at a time: the check and the write of a save
    must not be split by another request. shortcut: one process, move to a row condition if the
    hub ever runs Cloud in several."""
    return _saving.setdefault(environment_id, asyncio.Lock())


async def environment_or_404(session, environment_id: str) -> Environment:
    found = await session.get(Environment, environment_id)
    if found is None:
        raise fail(404, "not_found", "This environment no longer exists.")
    return found


async def plan_or_404(session, plan_id: str) -> tuple[Plan, Environment]:
    plan = await session.get(Plan, plan_id)
    if plan is None:
        raise fail(404, "not_found", "This plan no longer exists.")
    return plan, await environment_or_404(session, plan.environment_id)


def state_of(request: Request, environment: Environment) -> dict:
    if not environment.state:
        return {}
    return json.loads(request.app.state.box.decrypt(environment.state))


def only_adopted(environment: Environment, ids: dict[str, set[str]]) -> bool:
    """Its state holds resources, and only ones it adopted: nothing it made itself."""
    adopted = {d["key"] for d in environment.applied or [] if d.get("adopted_from")}
    return bool(ids) and set(ids) <= adopted


def managed_ids(state: dict) -> dict[str, set[str]]:
    """Definition key to the lower-case ids and ARNs its resources have in the state."""
    found: dict[str, set[str]] = {}
    for resource in state.get("resources") or []:
        if resource.get("mode") != "managed":
            continue
        key = key_of(f"{resource.get('type')}.{resource.get('name')}")
        for instance in resource.get("instances") or []:
            attributes = instance.get("attributes") or {}
            for field in ("id", "arn"):
                if isinstance(attributes.get(field), str) and attributes[field]:
                    found.setdefault(key, set()).add(attributes[field].lower())
    return found


def attached_places(state: dict) -> dict[str, int]:
    """Key to place of the disks an AWS or Azure state holds attached to their machine."""
    found = {}
    for resource in state.get("resources") or []:
        for instance in resource.get("instances") or []:
            attributes = instance.get("attributes") or {}
            place = 0
            if resource.get("type") == "aws_volume_attachment":
                place = aws.DEVICES.find((attributes.get("device_name") or " ")[-1]) + 1
            elif resource.get("type") == "azurerm_virtual_machine_data_disk_attachment":
                lun = attributes.get("lun")
                place = 0 if lun is None else int(lun) + 1
            if place:
                found[key_of(f"{resource['type']}.{resource['name']}")] = place
    return found


async def placed(request: Request, session, environment: Environment, definitions) -> list[dict]:
    """The definitions with each data disk where the cloud has it (`disks.place`)."""
    query = select(Plan).where(Plan.environment_id == environment.id, Plan.status == "failed")
    if environment.last_apply_at:
        query = query.where(Plan.created_at > environment.last_apply_at)
    failed = [
        (p.definitions, (p.error or {}).get("done") or [])
        for p in await session.scalars(query.order_by(Plan.created_at))
    ]
    attached = attached_places(state_of(request, environment))
    return disks.place(definitions, environment.applied, environment.definitions, failed, attached)


def environment_dict(environment: Environment) -> dict:
    ids = {d["account_id"] for d in environment.definitions} | set(environment.account_ids)
    return {
        "id": environment.id,
        "service": environment.service,
        "name": environment.name,
        "region": environment.region,
        "protected": environment.protected,
        "account_ids": sorted(ids),
        "definitions": environment.definitions,
        "last_apply_at": iso(environment.last_apply_at),
        "managed": True,
        "adopted_from": environment.adopted_from,
    }


def render_input(environment: Environment, imports: dict[str, str], endpoints) -> dict:
    """What `codegen.render` reads: applied definitions now gone are `removed`, so they can be
    destroyed."""
    keys = {d["key"] for d in environment.definitions}
    removed = [d for d in environment.applied or [] if d["key"] not in keys]
    own = {"imports": imports, "removed": removed, "endpoints": endpoints}
    return environment_dict(environment) | own


def of_state(environment_id: str, *columns):
    """A query over the members of the split state this environment was made from."""
    return (
        select(*columns)
        .select_from(SplitMember)
        .join(SplitState, SplitState.id == SplitMember.state_id)
        .where(SplitState.environment_id == environment_id)
    )


async def gone_counts(session) -> dict[str, int]:
    # imported here: split_routes builds on this module
    from omnikrux.infra.split_routes import gone_by_environment

    return await gone_by_environment(session)


async def environment_out(
    request: Request, session, environment: Environment, gone: dict[str, int] | None = None
) -> dict:
    secrets = await session.scalars(
        select(Secret).where(Secret.environment_id == environment.id).order_by(Secret.variable)
    )
    gone = (await gone_counts(session) if gone is None else gone).get(environment.id, 0)
    ids = managed_ids(state_of(request, environment))
    stop = not environment.code and only_adopted(environment, ids)
    missing = await vanished(request, session, environment)
    everything_gone = bool(missing) and set(missing) == set(ids)
    status, plan_id = await status_of(request, session, environment, gone)
    counts = dict(
        (
            await session.execute(
                of_state(environment.id, SplitMember.status, func.count()).group_by(
                    SplitMember.status
                )
            )
        ).all()
    )
    snapshots = await session.scalars(
        select(Snapshot)
        .where(Snapshot.environment_id == environment.id)
        .order_by(Snapshot.taken_at.desc())
    )
    return environment_dict(environment) | {
        "definitions": disks.without(environment.definitions),
        "version": definitions_version(environment.definitions),
        "snapshots": [snapshot_out(row) for row in snapshots],
        "status": status,
        "plan_id": plan_id,  # the newest plan that still matters, so a page can resume it
        "from_cloud": bool(environment.code),
        "drift": environment.drift,  # the last automatic check, None until one ran
        "resource_count": counts.get("in_code", 0) + counts.get("exceptions", 0),
        "needs_you": counts.get("needs_you", 0),
        "gone": gone,
        # code from the cloud is only forgotten; definitions must destroy what they made first
        "removable": bool(environment.code) or not ids or stop or everything_gone,
        # resources it made that are no longer in the cloud: Rebuild puts them back
        "vanished": missing,
        "all_vanished": everything_gone,
        # all it holds was adopted: removing it forgets the state and leaves the cloud as it is
        "stop_managing": stop,
        "secrets": [
            {"id": row.id, "key": row.variable.split("__")[0].replace("_", "-"),
             "name": row.variable.split("__", 1)[-1]}
            for row in secrets
        ],
    }  # fmt: skip


def snapshot_out(row: Snapshot) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "source": row.source,
        "kind": row.kind,
        "type": row.type,
        "provider": row.provider,
        "status": row.status,
        "reason": row.reason,
        "taken_at": iso(row.taken_at),
        "remove_after": iso(row.remove_after),
        "removed_at": iso(row.removed_at),
    }


def plan_out(plan: Plan, environment: Environment, request: Request | None = None) -> dict:
    """`request`: whose view, for a change request's `mine` and `can_decide`."""
    identity = identity_of(request) if request is not None else None
    return {
        "id": plan.id,
        "environment_id": plan.environment_id,
        "status": plan.status,
        "changes": plan.changes,
        "code": plan.code,
        "apply_at": iso(plan.apply_at),
        "error": plan.error,
        "created_at": iso(plan.created_at),
        "destructive": plan.destructive,
        "needs_name": bool(environment.protected and plan.destructive),
        "adopt": plan.adopt,
        # an edit of the code can change no resource and still has something to save
        "edit": EDIT in (plan.live or {}),
        "approval": approvals.approval_out(plan, environment, identity),
    }


def comparable(definitions: list[dict] | None) -> list[dict]:
    """A starter or a copy stores no `adopted_from`, the editor saves it as None: the same."""
    return [{"adopted_from": None, **d} for d in disks.without(definitions)]


async def status_of(
    request: Request, session, environment: Environment, gone: int = 0
) -> tuple[str, str | None]:
    """The environment's status and the id of the plan behind it, if one still matters. `gone`
    counts its resources no longer in the cloud."""
    newest = (
        await session.execute(
            select(Plan.id, Plan.status, Plan.changes, Plan.destructive)
            .where(Plan.environment_id == environment.id, Plan.status != "cancelled")
            .order_by(Plan.created_at.desc())
            .limit(1)
        )
    ).first()
    plan_id, latest, changes, destructive = newest or (None, None, [], False)
    unchanged = (
        latest == "ready" and not destructive and all(c["action"] == "none" for c in changes)
    )
    drifted = (environment.drift or {}).get("status") == "drifted"
    if latest in ("applying", "planning", "approval"):
        return latest, plan_id
    if latest == "waiting":  # an apply confirmed, counting down its delete delay
        return "waiting_delete", plan_id
    if latest == "ready" and not unchanged:
        # a check of code written from the cloud that found changes is drift, not a plan to apply
        return ("drift" if environment.code and drifted else "plan_waiting"), plan_id
    if latest == "failed":
        return "failed", plan_id
    plan_id = plan_id if unchanged else None
    if gone or drifted:
        return "drift", plan_id
    if environment.last_apply_at is None:
        return ("in_code" if environment.code else "new"), plan_id
    if await drift_items(request, session, environment):
        return "drift", plan_id
    saved, done = (
        {d["key"]: d for d in comparable(x)} for x in (environment.definitions, environment.applied)
    )
    return ("in_sync" if saved == done else "changed"), plan_id


async def vanished(request: Request, session, environment: Environment) -> list[str]:
    """Keys of the applied definitions whose resources were in the state and are gone from the
    cloud: the offers Rebuild and Remove the state. Empty until a sync after the apply."""
    applied = {d["key"] for d in environment.applied or []}
    ids = {k for k in managed_ids(state_of(request, environment)) if k in applied}
    if not ids or environment.code:
        return []
    return sorted(await missing_keys(request, session, environment) & ids)


async def live_rows(request: Request, session, environment: Environment) -> dict[str, Resource]:
    """Definition key to the synced copy of its resource: by adoption, else by its state id."""
    ids = managed_ids(state_of(request, environment))
    wanted = {}
    for definition in environment.applied or []:
        index = await native_index(session, definition["account_id"])
        rows = [index.get(native) for native in sorted(ids.get(definition["key"], ()))]
        wanted[definition["key"]] = [definition.get("adopted_from"), *rows]
    every = {x for candidates in wanted.values() for x in candidates if x}
    if not every:
        return {}
    by_id = {r.id: r for r in await session.scalars(select(Resource).where(Resource.id.in_(every)))}
    found = {}
    for key, candidates in wanted.items():
        row = next((by_id[x] for x in candidates if x in by_id), None)
        if row is not None:
            found[key] = row
    return found


async def native_index(session, account_id: str) -> dict[str, str]:
    """The account's native ids, lower case, whole and by every part after a "/", to the row
    id. Read once per session."""
    kept = session.info.setdefault("native_index", {})
    if account_id not in kept:
        index: dict[str, str] = {}
        query = select(Resource.id, Resource.native_id).where(Resource.account_id == account_id)
        for row_id, native in await session.execute(query):
            native = native.lower()
            index[native] = row_id
            for at, char in enumerate(native):
                if char == "/":
                    index.setdefault(native[at + 1 :], row_id)
        kept[account_id] = index
    return kept[account_id]


async def live_definition(request: Request, session, row: Resource, since=None) -> dict:
    """`since`: a detail read before this moment says nothing about the resource now."""
    detail = await session.get(Detail, row.id)
    if detail is not None and since is not None and detail.fetched_at < since:
        detail = None
    return codegen(request).from_live(
        {column.key: getattr(row, column.key) for column in Resource.__table__.columns},
        {
            "fields": [(f["label"], f["value"]) for f in detail.fields],
            "sections": detail.sections,
        }
        if detail
        else None,
    )


async def unread_regions(session, environment: Environment) -> dict[tuple[str, str], str]:
    """(account id, region) the last scan did not read, with why: a region switched off, or a
    service there that was denied, not enabled or failed. What lives there is unknown, not gone."""
    out: dict[tuple[str, str], str] = {}
    for account_id in environment.account_ids or []:
        account = await session.get(Account, account_id)
        for r in (account.regions if account else None) or []:
            if not r.get("enabled", True):
                out[(account_id, r["region"])] = "the region is switched off for this account"
        for c in await session.scalars(
            select(Coverage).where(Coverage.account_id == account_id, Coverage.status != "read")
        ):
            out.setdefault((account_id, c.region), f"{c.service} could not be read ({c.status})")
    return out


async def missing_keys(request: Request, session, environment: Environment, rows=None) -> set[str]:
    """Applied definitions whose resource a sync after the apply no longer found, in a place the
    scan really read: a resource in a region it skipped or failed on is unknown, never gone."""
    rows = await live_rows(request, session, environment) if rows is None else rows
    since = environment.last_apply_at
    ids = managed_ids(state_of(request, environment))
    unread = await unread_regions(session, environment)
    out = set()
    for key, definition in {d["key"]: d for d in environment.applied or []}.items():
        if key in rows or not (ids.get(key) or definition.get("adopted_from")):
            continue
        if (definition["account_id"], definition.get("region")) in unread:
            continue
        # shortcut: a read that failed keeps the rows it saw, so only a type the reader never
        # lists could show as missing; every type Build writes is read today
        account = await session.get(Account, definition["account_id"])
        if since and account and account.updated_at and utc(account.updated_at) > utc(since):
            out.add(key)
    return out


async def drift_items(request: Request, session, environment: Environment) -> list[dict]:
    """Applied definitions against what the last sync saw. A resource not read since the apply
    says nothing yet; one a sync after the apply no longer found is `missing`."""
    applied = {d["key"]: d for d in environment.applied or []}
    since = environment.last_apply_at
    rows = await live_rows(request, session, environment)
    items = []
    for key, row in rows.items():
        if since and utc(row.last_seen) < utc(since):
            continue
        try:
            live = await live_definition(request, session, row, since)
        except ValueError:
            continue
        items += codegen(request).drift(applied[key], live)
    items += [
        {"key": k, "field": None, "definition": None, "live": None, "missing": True}
        for k in await missing_keys(request, session, environment, rows)
    ]
    return items


def problems_of(request: Request, definitions: list[dict], accounts: dict[str, str]) -> list:
    """Plain-word problems, each `{key, field, message}`; an empty list means a plan can run."""
    out = []
    keys = [d["key"] for d in definitions]
    defs = {d["key"]: d for d in definitions}
    for definition in definitions:
        key = definition["key"]
        if keys.count(key) > 1:
            out.append({"key": key, "field": "key", "message": "Another resource has this name."})
        provider = accounts.get(definition["account_id"])
        if provider is None:
            out.append({"key": key, "field": "account_id", "message": "This account is gone."})
        elif provider != definition["provider"]:
            message = "This account belongs to another cloud."
            out.append({"key": key, "field": "account_id", "message": message})
        for link in definition.get("links") or []:
            if link["to"] not in keys:
                message = f"It links to {link['to']}, which isn't here."
                out.append({"key": key, "field": "links", "message": message})
        for problem in codegen(request).validate(definition, defs):
            out.append({"key": key, **problem})
    clouds = [p for p in {d["account_id"]: d["provider"] for d in definitions}.values()]
    if len(clouds) != len(set(clouds)):
        out.append({"key": None, "field": "account_id", "message": ONE_ACCOUNT})
    return out


async def draft_of(request: Request, session, environment: Environment) -> tuple[dict, list]:
    """The saved definitions as code, and what stops them from being planned."""
    problems = problems_of(request, environment.definitions, await account_providers(session))
    try:
        return codegen(request).render(
            render_input(environment, {}, request.app.state.endpoints)
        ), problems
    except ValueError as exc:
        return {}, [*problems, {"key": None, "field": None, "message": str(exc)}]


async def account_providers(session) -> dict[str, str]:
    return dict((await session.execute(select(Account.id, Account.provider))).all())


async def make_plan(
    request: Request,
    session,
    environment: Environment,
    *,
    action: Action = "infra_plan",
    record: int | None = None,
    adopt: bool = False,
    code: dict | None = None,
    edit: dict | None = None,
) -> Plan:
    """Checks, audits and starts a plan; one run per environment. `code` with `edit` plans an
    edit of the written code (code_edit.py): applying it makes `code` the environment's code."""
    runs = request.app.state.runs
    try:
        problems = problems_of(request, environment.definitions, await account_providers(session))
        if problems:
            first = problems[0]
            where = f"{first['key']}: " if first["key"] else ""
            raise fail(422, "invalid", f"Fix the definitions first. {where}{first['message']}")
        in_state = managed_ids(state_of(request, environment))
        imports = {}
        for definition in environment.definitions:
            adopted = definition.get("adopted_from")
            if adopted and definition["key"] not in in_state:
                row = await session.get(Resource, adopted)
                if row is not None:
                    imports[definition["key"]] = row.native_id
        # the plan keeps each disk's place, so applying it keeps them too
        definitions = await placed(request, session, environment, environment.definitions)
        try:
            source = render_input(environment, imports, request.app.state.endpoints)
            source["definitions"] = definitions
            # code written from the cloud (Write the code) is the source; definitions are empty
            code = code or environment.code or codegen(request).render(source)
        except ValueError as exc:  # a definition the translator can't write yet
            raise fail(422, "invalid", str(exc)) from None
        runs.claim(environment.id)
    except Exception:
        if record is not None:
            await finish(request, record, False, "The plan could not start.")
        raise
    try:
        if record is None:
            details = {"environment": environment.id} | ({"edit": edit["what"]} if edit else {})
            record = await begin(request, action, "environment", label(environment), details)
        await session.execute(
            update(Plan)
            .where(Plan.environment_id == environment.id, Plan.status == "ready")
            .values(status="cancelled", planfile=None)
        )
        plan = Plan(
            id=uuid.uuid4().hex,
            environment_id=environment.id,
            status="planning",
            definitions=definitions,
            code=code,
            changes=[],
            output=[],
            adopt=adopt,
            live={EDIT: edit} if edit else {},
            actor=actor_of(request),
            audit_id=record,
            created_at=request.app.state.clock(),
        )
        session.add(plan)
        await session.commit()
    except BaseException:
        runs.release(environment.id)
        if record is not None:
            await finish(request, record, False, "The plan could not start.")
        raise
    runs.start_plan(plan, actor_of(request))
    return plan


async def in_states(session) -> set[tuple[str, str]]:
    """Groups (service, environment) with a resource in an accepted state: that state's code
    takes them in, so Build no longer offers to adopt them."""
    rows = await session.execute(
        select(Resource.service, func.coalesce(Resource.environment, ""))
        .join(SplitMember, SplitMember.resource_id == Resource.id)
        .join(SplitState, SplitState.id == SplitMember.state_id)
        .where(SplitState.environment_id.is_not(None))
        .distinct()
    )
    return set(rows.all())


@router.get("/environments")
async def list_environments(request: Request, session: Session) -> dict:
    rows = await session.scalars(
        select(Environment).order_by(Environment.service, Environment.name)
    )
    groups = await session.scalars(
        select(Group).where(Group.status == "suggested").order_by(Group.service, Group.environment)
    )
    taken = await in_states(session)
    rows = list(rows)
    named = {(row.service, row.name) for row in rows}  # its own resources, tagged by its code
    gone = await gone_counts(session)
    return {
        "environments": [await environment_out(request, session, row, gone) for row in rows],
        "suggested": [
            {"service": g.service, "environment": g.environment, "resources": g.resources}
            for g in groups
            if (g.service, g.environment) not in taken
            and (g.service, g.environment or "default") not in named
        ],
    }


@router.post("/environments", status_code=201)
async def add_environment(body: NewEnvironment, request: Request, session: Session) -> dict:
    account = await session.get(Account, body.account_id)
    if account is None:
        raise fail(404, "not_found", "This cloud account is gone.")
    regions = {r["region"] for r in account.regions or []}
    if body.region and regions and body.region not in regions:
        raise fail(422, "invalid", f"This account has no region {body.region}.")
    not_state(body.service)
    await name_free(session, body.service, body.name)
    record = await begin(request, "infra_environment_add", "environment",
                         f"{body.service}/{body.name}", {})  # fmt: skip
    environment = Environment(
        id=uuid.uuid4().hex,
        service=body.service,
        name=body.name,
        region=body.region,
        protected=rules.protected(body.name),
        account_ids=[body.account_id],
        definitions=[],
        created_at=request.app.state.clock(),
    )
    session.add(environment)
    try:
        await session.commit()
    except IntegrityError:  # the same name, added at the same moment
        await finish(request, record, False, "The name was taken.")
        raise fail(
            409, "name_taken", f"{body.service} already has an environment named {body.name}."
        ) from None
    await finish(request, record, True)
    return await environment_out(request, session, environment)


def not_state(service: str) -> None:
    """State environments come only from Places, which finds them by service and name."""
    from omnikrux.infra.places import STATE_SERVICE  # here: places imports this module

    if service == STATE_SERVICE:
        raise fail(
            422, "reserved", "That service is kept for state buckets. Set one up from Places."
        )


async def name_free(session, service: str, name: str) -> None:
    taken = await session.scalar(
        select(Environment.id).where(Environment.service == service, Environment.name == name)
    )
    if taken is not None:
        raise fail(409, "name_taken", f"{service} already has an environment named {name}.")


@router.get("/environments/{environment_id}")
async def get_environment(environment_id: str, request: Request, session: Session) -> dict:
    environment = await environment_or_404(session, environment_id)
    _, problems = await draft_of(request, session, environment)
    out = await environment_out(request, session, environment) | {"problems": problems}
    if not environment.code:
        return out
    members = await session.execute(
        of_state(environment.id, SplitMember, Resource)
        .join(Resource, Resource.id == SplitMember.resource_id)
        .where(SplitMember.status.in_(("in_code", "exceptions", "needs_you")))
        .order_by(Resource.name, Resource.id)
    )
    return out | {
        "code": environment.code,  # Write the code refuses code that holds a secret
        "resources": [
            {"id": row.id, "name": row.name, "type": catalog.label(row.type),
             "address": member.address, "status": member.status,
             "exception_reason": member.exception_reason}
            for member, row in members
        ],
    }  # fmt: skip


@router.patch("/environments/{environment_id}")
async def change_environment(
    environment_id: str, body: EnvironmentPatch, request: Request, session: Session
) -> dict:
    environment = await environment_or_404(session, environment_id)
    if body.name is not None and body.name != environment.name:
        await name_free(session, environment.service, body.name)
        record = await begin(request, "infra_environment_change", "environment",
                             label(environment), {"name": body.name})  # fmt: skip
        environment.name = body.name
        await session.commit()
        await finish(request, record, True)
    if body.protected is not None and body.protected != environment.protected:
        if not body.protected and await compliance.is_on(request.app.state):
            require(request, "infra", "admin")  # else one Operator could skip the second person
        record = await begin(request, "infra_protect", "environment", label(environment),
                             {"protected": body.protected})  # fmt: skip
        environment.protected = body.protected
        await session.commit()
        await finish(request, record, True)
    return await environment_out(request, session, environment)


@router.delete("/environments/{environment_id}", status_code=204)
async def remove_environment(environment_id: str, request: Request, session: Session) -> None:
    environment = await environment_or_404(session, environment_id)
    runs = request.app.state.runs
    try:
        runs.claim(environment.id)  # no plan may start while it goes
    except Busy:
        raise fail(409, "run_going", RUN_GOING) from None
    try:
        ids = {} if environment.code else managed_ids(state_of(request, environment))
        stop = only_adopted(environment, ids)
        gone = (
            bool(ids)
            and not stop
            and set(await vanished(request, session, environment)) == set(ids)
        )
        if ids and not stop and not gone:
            raise fail(409, "has_resources",
                       "It still holds resources. Remove its definitions and apply first.")  # fmt: skip
        due = await session.scalar(
            select(func.max(Snapshot.remove_after)).where(
                Snapshot.environment_id == environment.id,
                Snapshot.status.in_(OPEN),
                Snapshot.type != "cloud_sql",
            )
        )
        if due is not None:  # its Final snapshots list, and Keep, would go with it
            raise fail(409, "has_snapshots",
                       f"Its final snapshots are removed on {removes_day(due)}. Keep them, "
                       "or remove the environment after that.")  # fmt: skip
        own = set(await session.scalars(
            select(Secret.id).where(Secret.environment_id == environment.id)
        ))  # fmt: skip
        users, answers = set(), []  # other environments' answers, and its own
        seen = scopes(identity_of(request), "infra")
        for question, state in await session.execute(
            select(Question, SplitState)
            .join(SplitState, SplitState.id == Question.state_id)
            .where(Question.answer.is_not(None))
        ):
            if question.answer.get("secret_id") not in own:
                continue
            if state.environment_id in (environment.id, None):  # a proposal's answer is asked again
                answers.append(question)
            else:
                other = state.environment_id and await session.get(
                    Environment, state.environment_id
                )
                if not (seen.all or (other and seen.sees_environment(other.id))):
                    users.add("another environment")
                else:
                    users.add(label(other) if other else state.name)
        if users:
            names = sorted(users)
            said = " and ".join([", ".join(names[:-1]), names[-1]] if len(names) > 1 else names)
            verb = "use" if len(names) > 1 else "uses"
            raise fail(409, "secret_used", f"{said} {verb} a secret of this environment. "
                       "Change their answers first.")  # fmt: skip
        record = await begin(request, "infra_environment_remove", "environment",
                             label(environment), {"stop_managing": True} if stop or gone else {})  # fmt: skip
        for question in answers:  # its secrets go with it: asked again when written again
            await session.delete(question)
        # the cloud keeps what is left, as resources of no environment
        await session.execute(
            update(Resource)
            .where(Resource.environment_id == environment.id)
            .values(environment_id=None, ownership="codable", ownership_reason=CODABLE)
        )
        for table in (Plan, Secret, History, Drift):
            await session.execute(delete(table).where(table.environment_id == environment.id))
        members = of_state(environment.id, SplitMember.resource_id)
        await session.execute(
            delete(Question).where(Question.resource_id.in_(members), Question.answer.is_(None))
        )
        await session.execute(
            update(SplitMember)
            .where(SplitMember.resource_id.in_(members))
            .values(status="not_yet", address=None, exception_reason=None)
        )
        await session.execute(  # its split state is a proposal again
            update(SplitState)
            .where(SplitState.environment_id == environment.id)
            .values(environment_id=None)
        )
        if environment.adopted_from:
            group = environment.adopted_from
            await session.execute(
                update(Group)
                .where(Group.service == group["service"], Group.environment == group["environment"])
                .values(status="suggested")
            )
        await session.delete(environment)
        await session.commit()
        await finish(request, record, True)
    finally:
        runs.release(environment.id)


def reach(definitions: list[dict]) -> set[tuple[str, str]]:
    """Where inside its login a definition builds, when it says: a scope or provider argument."""
    return {
        (name, json.dumps(value, sort_keys=True))
        for d in definitions
        for name, value in (d.get("extras") or {}).items()
        if name in ("_scope", "project", "compartment_id", "account_id") and value is not None
    }


@router.put("/environments/{environment_id}/definitions")
async def put_definitions(
    environment_id: str, body: Definitions, request: Request, session: Session
) -> dict:
    """Saves the draft whatever its problems; nothing reaches a cloud until a plan is applied."""
    environment = await environment_or_404(session, environment_id)
    if environment.code:
        raise fail(409, "in_code", "This environment's code was written from the cloud, so it "
                   "has no definitions to change here.")  # fmt: skip
    definitions = disks.without([d.model_dump() for d in body.definitions])
    if not scopes(identity_of(request), "infra", "operator").all:
        # the id names a resource the caller may not hold: adopting is for the whole app
        held = [*(environment.definitions or []), *(environment.applied or [])]
        if (
            {d.get("adopted_from") for d in definitions}
            - {d.get("adopted_from") for d in held}
            - {None}
        ):
            require(request, "infra", "operator")
        # another account or scope would run this environment's plans with another's login
        own = {*(environment.account_ids or []), *(d["account_id"] for d in held)}
        if {d["account_id"] for d in definitions} - own or reach(definitions) - reach(held):
            require(request, "infra", "operator")
    async with saving(environment.id):
        await session.refresh(environment)  # what another request stored while this one waited
        stored = comparable(environment.definitions)
        changed = definitions != stored
        if (
            changed
            and body.version
            and body.version != definitions_version(environment.definitions)
        ):
            raise fail(409, "changed", CHANGED)
        environment.definitions = await placed(request, session, environment, definitions)
        code, problems = await draft_of(request, session, environment)
        if changed:  # a ready plan no longer matches the definitions; an unchanged save keeps it
            await session.execute(
                update(Plan)
                .where(Plan.environment_id == environment.id, Plan.status.in_(approvals.STALE))
                .values(status="cancelled", planfile=None)
            )
        await session.commit()
    return {"code": code, "problems": problems, "version": definitions_version(definitions)}


@router.post("/environments/{environment_id}/plans", status_code=201)
async def plan_environment(environment_id: str, request: Request, session: Session) -> dict:
    environment = await environment_or_404(session, environment_id)
    try:
        plan = await make_plan(request, session, environment)
    except Busy:
        applying = await session.scalar(
            select(Plan.id).where(Plan.environment_id == environment.id, Plan.status == "applying")
        )
        raise fail(409, "run_going", APPLY_GOING if applying else RUN_GOING) from None
    return plan_out(plan, environment)


@router.get("/plans/{plan_id}")
async def get_plan(plan_id: str, request: Request, session: Session) -> dict:
    plan, environment = await plan_or_404(session, plan_id)
    asks = await approvals.asks(request, plan, environment)
    return plan_out(plan, environment, request) | {"asks_approval": asks}


@router.get("/plans/{plan_id}/output")
async def plan_output(plan_id: str, request: Request, session: Session, after: int = 0) -> dict:
    plan, _ = await plan_or_404(session, plan_id)
    return request.app.state.runs.output(plan, max(after, 0))


@router.post("/plans/{plan_id}/apply")
async def apply_plan(plan_id: str, body: Confirm, request: Request, session: Session) -> dict:
    plan, environment = await plan_or_404(session, plan_id)
    if plan.status != "ready" or plan.planfile is None:
        raise fail(409, "plan_not_ready", "This plan can't be applied now. Plan again.")
    if environment.protected and plan.destructive and body.confirm_name != environment.name:
        raise fail(422, "confirm_name",
                   f"Type {environment.name} to confirm: this deletes or replaces resources.")  # fmt: skip
    mode = await approvals.mode(request, environment)  # before anything: the hub may not answer
    why: dict = {}
    if environment.protected:
        why = compliance.reason_details(await compliance.is_on(request.app.state), body.reason)
    state, runs = request.app.state, request.app.state.runs
    try:
        runs.claim(environment.id)
    except Busy:
        raise fail(409, "run_going", RUN_GOING) from None
    try:
        await session.refresh(plan)  # another request may have applied or cancelled it meanwhile
        if plan.status != "ready" or plan.planfile is None:
            raise fail(409, "plan_not_ready", "This plan can't be applied now. Plan again.")
        await still_current(session, plan, environment)
        plan.actor = actor_of(request)
        details = {"plan": plan.id, "changes": counts_of(plan), **why}
        if mode == "wait":
            await approvals.record(state, plan.actor, "change_request", label(environment),
                                   details, approvals.WAITING)  # fmt: skip
            approvals.ask(state, plan, identity_of(request), why.get("reason"))
        else:
            if mode == "break_glass":
                details["approval"] = approvals.BREAK_GLASS
            await begin_apply(request, plan, environment, details)
        await session.commit()
    except BaseException:
        runs.release(environment.id)
        raise
    name = identity_of(request).name if mode else ""
    if mode == "wait":
        runs.release(environment.id)
        await state.hub_cloud.notify(f"{name} asks for approval: apply to {label(environment)}",
                                     f"/#/infra/build/{quote(environment.id, safe='')}", environment.id,
                                     level="info")  # fmt: skip
        return plan_out(plan, environment, request)
    runs.start_apply(plan)
    if mode == "break_glass":
        await state.hub_cloud.notify(
            f"{name} applied to {label(environment)} with break-glass, no second person",
            f"/#/infra/build/{quote(environment.id, safe='')}", environment.id,
        )  # fmt: skip
    return plan_out(plan, environment, request)


def counts_of(plan: Plan) -> dict[str, int]:
    counts: dict[str, int] = {}
    for change in plan.changes:
        counts[change["action"]] = counts.get(change["action"], 0) + 1
    return counts


async def still_current(session, plan: Plan, environment: Environment) -> None:
    """409 when what the plan was made from moved on since: it would put the old values back."""
    await session.refresh(environment)
    edit = (plan.live or {}).get(EDIT)
    if edit and edit["base"] != version_of(environment.code):
        raise fail(409, "changed", "The code changed since this plan was made. Plan again.")
    if edit:
        return
    # a pushed change's plan is meant to differ: only the code it was compared with counts
    pushed = next((i for i in environment.incoming or [] if i.get("plan_id") == plan.id), None)
    if pushed:
        if pushed.get("base", version_of(environment.code)) != version_of(environment.code):
            said = "This environment changed since this change was pushed. Push it again."
            raise fail(409, "changed", said)
        return
    if environment.code:
        stale = version_of(plan.code) != version_of(environment.code)
    else:
        stale = definitions_version(plan.definitions) != definitions_version(
            environment.definitions
        )
    if stale:
        said = "This environment changed since this plan was made. Plan again."
        raise fail(409, "changed", said)


async def begin_apply(
    request: Request, plan: Plan, environment: Environment, details: dict
) -> None:
    """The apply's open record, actor `plan.actor`, then its status; the caller commits and
    starts it. A destructive plan first waits its delay."""
    plan.audit_id = await begin(request, "infra_apply", "environment", label(environment),
                                details, actor=plan.actor)  # fmt: skip
    if plan.destructive:
        plan.status, plan.apply_at = "waiting", request.app.state.clock() + WAIT
    else:
        plan.status = "applying"


@router.post("/plans/{plan_id}/approve")
async def approve_plan(
    plan_id: str, body: approvals.Decision, request: Request, session: Session
) -> dict:
    """Runs the requester's plan, exactly as reviewed, as a normal apply of theirs."""
    plan, environment = await plan_or_404(session, plan_id)
    state, runs, reason = request.app.state, request.app.state.runs, approvals.reason_of(body)
    who = approvals.decider(request, plan, environment, state.clock())
    try:
        runs.claim(environment.id)
    except Busy:
        raise fail(409, "run_going", RUN_GOING) from None
    try:
        await session.refresh(plan)
        approvals.decider(request, plan, environment, state.clock())
        await still_current(session, plan, environment)
        glass = who.method == "break_glass"
        if not await approvals.requester_may(state, plan, environment):  # nothing runs
            await approvals.record(state, who.actor, "change_review", label(environment),
                                   approvals.review(plan, "no_access", reason, who),
                                   approvals.NO_ACCESS)  # fmt: skip
            approvals.decide(plan, "no_access", who.name, reason, glass)
            await session.commit()
            raise fail(409, "no_access", approvals.NO_ACCESS)
        details = {"plan": plan.id, "changes": counts_of(plan), "approved_by": who.actor,
                   "request": plan.id, "approver_reason": reason,
                   **approvals.sign_in(who)}  # fmt: skip
        if asked := plan.approval.get("requester_reason"):
            details["reason"] = asked
        await begin_apply(request, plan, environment, details)
        approvals.decide(plan, "approved", who.name, reason, glass)
        await session.commit()
    except BaseException:
        runs.release(environment.id)
        raise
    runs.start_apply(plan)
    try:  # the change's own record already names the approver
        await approvals.record(state, who.actor, "change_review", label(environment),
                               approvals.review(plan, "approved", reason, who))  # fmt: skip
    except Exception:
        log.exception("The approval of %s could not be recorded on its own", plan.id)
    return plan_out(plan, environment, request)


@router.post("/plans/{plan_id}/reject")
async def reject_plan(
    plan_id: str, body: approvals.Decision, request: Request, session: Session
) -> dict:
    reason = approvals.reason_of(body)
    if reason is None:
        raise fail(422, "reason", "Say why you reject this change.")
    plan, environment = await plan_or_404(session, plan_id)
    state = request.app.state
    who = approvals.decider(request, plan, environment, state.clock())
    with approvals.held(state.runs, environment.id):
        await session.refresh(plan)
        approvals.decider(request, plan, environment, state.clock())
        await approvals.record(state, who.actor, "change_review", label(environment),
                               approvals.review(plan, "rejected", reason, who))  # fmt: skip
        approvals.decide(plan, "rejected", who.name, reason, who.method == "break_glass")
        await session.commit()
    return plan_out(plan, environment, request)


@router.post("/plans/{plan_id}/cancel")
async def cancel_plan(plan_id: str, request: Request, session: Session) -> dict:
    plan, environment = await plan_or_404(session, plan_id)
    if plan.status in ENDED:
        raise fail(409, "plan_ended", "This plan has already ended.")
    applying = "An apply can't be stopped once it has started. It ends on its own."
    if plan.status == "applying":
        raise fail(409, "apply_going", applying)
    who = identity_of(request)
    if plan.status == "approval" and (
        who is None or who.person != plan.approval["requested_by_id"]
    ):
        raise fail(403, "forbidden", approvals.ONLY_REQUESTER)
    record = await begin(request, "infra_cancel", "environment", label(environment),
                         {"plan": plan.id})  # fmt: skip
    await session.refresh(plan)  # it may have ended while the audit was written
    if plan.status in ENDED:
        await finish(request, record, False, "It had already ended.")
        raise fail(409, "plan_ended", "This plan has already ended.")
    runs = request.app.state.runs
    if plan.status == "approval":  # a change request withdrawn: never while it is decided
        with approvals.held(runs, environment.id):
            await session.refresh(plan)
            if plan.status != "approval":
                await finish(request, record, False, approvals.DECIDED)
                raise fail(409, "decided", approvals.DECIDED)
            approvals.decide(plan, "withdrawn", who.name, None)
            await session.commit()
        await finish(request, record, True)
        return plan_out(plan, environment, request)
    task = runs.tasks.get(plan.id)
    phase = runs.cancel(plan.id)
    if phase == "applying":
        await finish(request, record, False, applying)
        raise fail(409, "apply_going", applying)
    if phase == "planning":
        await asyncio.wait({task})  # the run records its own end
        await session.refresh(plan)
    else:
        open_record, plan.audit_id = plan.audit_id, None
        waited = plan.status == "waiting"
        plan.status, plan.planfile, plan.apply_at = "cancelled", None, None
        if waited:  # an apply cancelled in its wait; a ready plan was only a plan
            await history.record(
                request.app.state, session, environment_id=environment.id, kind="apply",
                actor=actor_of(request), started=plan.created_at, result="cancelled",
                changes=plan.changes, output=[], message="Cancelled before it started.",
                plan_id=plan.id,
            )  # fmt: skip
        await session.commit()
        if open_record is not None:
            await request.app.state.audit.finish(
                open_record, "ended", "Cancelled before it started."
            )
    await finish(request, record, True)
    return plan_out(plan, environment, request)


@router.post("/snapshots/{snapshot_id}/keep")
async def keep_snapshot(snapshot_id: str, request: Request, session: Session) -> dict:
    """OmniKrux never removes this snapshot; there is no undo, the cloud console removes it."""
    row = await session.get(Snapshot, snapshot_id)
    if row is None:
        raise fail(404, "not_found", "This snapshot is no longer listed.")
    if row.type == "cloud_sql":
        raise fail(409, "kept_by_cloud", "Google Cloud keeps this backup 7 days and removes it.")
    if row.status == "kept":
        return snapshot_out(row)
    async with request.app.state.snapshots_lock:  # never while the cleaner is removing it
        await session.refresh(row)
        if row.status not in ("waiting", "failed", "left") or row.delete_sent:
            raise fail(409, "snapshot_gone", "This snapshot is already being removed.")
        try:
            ctx = await ctx_for(request.app.state, session, row.account_id, row.provider)
            there = await still_there(ctx, row, request.app.state.clock())
        except CloudError:
            there = True  # keeping is safe: OmniKrux then never removes it
        if not there:
            await session.commit()
            raise fail(409, "snapshot_gone", "This snapshot is no longer in the cloud.")
        environment = await session.get(Environment, row.environment_id)
        record = await begin(request, "infra_snapshot_keep", "snapshot", row.name or row.source,
                             {"type": row.type, "cloud": row.provider, "snapshot": row.native_id,
                              "environment": label(environment) if environment else None})  # fmt: skip
        row.status, row.reason = "kept", KEPT
        await session.commit()
    await finish(request, record, True)
    return snapshot_out(row)


@router.post("/environments/adopt", status_code=201)
async def adopt(body: Adopt, request: Request, response: Response, session: Session) -> dict:
    not_state(body.service)
    group = await session.get(Group, (body.service, body.environment))
    if group is None or group.status != "suggested":
        raise fail(404, "not_found", "This group isn't waiting to be adopted.")
    if (body.service, body.environment) in await in_states(session):
        raise fail(409, "in_state", "Some of these resources are in an accepted state now. "
                   "Write the code for that state instead.")  # fmt: skip
    name = body.environment or "default"
    await name_free(session, body.service, name)
    rows = await session.scalars(
        select(Resource)
        .where(
            Resource.service == body.service,
            func.coalesce(Resource.environment, "") == body.environment,
        )
        .order_by(Resource.name, Resource.id)
    )
    rows = list(rows)
    await read_missing(request, session, rows, body)
    looked = []  # (row, definition or None, reason or None)
    for row in rows:
        try:
            definition = await live_definition(request, session, row)
        except ValueError as exc:
            looked.append((row, None, str(exc) or "OmniKrux can't manage this type yet."))
            continue
        problems = codegen(request).validate(definition)
        missing = [
            name
            for name in NEEDED.get(definition["type"], ())
            if definition["core"].get(name) in (None, "")
            and (definition["provider"], definition["type"], name) not in NOT_NEEDED
        ]
        if missing:
            what = WORDS.get(missing[0], missing[0])
            reason = (
                f"OmniKrux could not read its {what}. Use Split and Write the code for this one."
            )
            looked.append((row, None, reason))
        elif problems:
            looked.append((row, None, problems[0]["message"]))
        elif other_iac(row.tags):
            looked.append((row, definition, OTHER_TOOL))
        else:
            looked.append((row, definition, None))
    if body.preview:  # a look before confirming: nothing is created or audited
        response.status_code = 200
        return {
            "resources": [
                {"id": row.id, "name": row.name, "type": catalog.label(row.type),
                 "provider": row.provider,
                 "include": definition is not None and reason is None,
                 "reason": reason, "pickable": definition is not None}
                for row, definition, reason in looked
            ]
        }  # fmt: skip
    definitions, skipped, used = [], [], set()
    for row, definition, reason in looked:
        if definition is None or reason is not None and row.id not in body.include:
            skipped.append({"resource_id": row.id, "name": row.name, "reason": reason})
            continue
        key, number = definition["key"], 2
        while definition["key"] in used:
            definition["key"], number = f"{key[:58]}-{number}", number + 1
        used.add(definition["key"])
        definitions.append(definition | {"adopted_from": row.id})
    if not definitions:
        raise fail(422, "nothing_to_adopt", "None of these resources can be adopted yet.")
    record = await begin(request, "infra_adopt", "environment", f"{body.service}/{name}",
                         {"resources": len(definitions), "skipped": len(skipped)})  # fmt: skip
    environment = Environment(
        id=uuid.uuid4().hex,
        service=body.service,
        name=name,
        region=definitions[0].get("region") or "",
        protected=rules.protected(name),
        account_ids=sorted({d["account_id"] for d in definitions}),
        definitions=definitions,
        adopted_from={"service": body.service, "environment": body.environment},
        created_at=request.app.state.clock(),
    )
    session.add(environment)
    group.status = "adopted"
    try:
        plan = await make_plan(request, session, environment, record=record, adopt=True)
    except BaseException:
        await session.rollback()
        raise
    return {
        "environment": await environment_out(request, session, environment),
        "plan": plan_out(plan, environment),
        "skipped": skipped,
    }


async def read_missing(request: Request, session, rows: list[Resource], body: Adopt) -> None:
    """Reads, live, the rows nobody has opened yet: a definition comes from their detail."""
    listed = {a["id"]: a for a in (await view(request, session)).listed}
    wanted = []
    for row in rows:
        if row.account_id not in listed or await session.get(Detail, row.id) is not None:
            continue
        try:  # a type Build can't edit is not worth a read
            codegen(request).from_live(
                {c.key: getattr(row, c.key) for c in Resource.__table__.columns}, None
            )
        except ValueError:
            continue
        # S3 reads are billed: only for a bucket being adopted now, never to preview
        adopting = not body.preview and (not other_iac(row.tags) or row.id in body.include)
        if row.type != "s3:bucket" or adopting:
            wanted.append(row)
    limit = asyncio.Semaphore(8)

    async def read(row: Resource):
        async with limit:
            return await read_detail(request.app.state, listed[row.account_id], row)

    for row, (found, _) in zip(wanted, await asyncio.gather(*map(read, wanted)), strict=True):
        if found is not None:  # one the cloud wouldn't give says so as a missing value
            await save_detail(request.app.state, session, row, found)
    await session.commit()


def other_iac(tags: dict) -> bool:
    """Tags another tool leaves on what it manages (`managed-by=terraform`, a stack name)."""
    text = " ".join(f"{k}={v}" for k, v in (tags or {}).items()).lower()
    return any(word in text for word in OTHER_IAC)


@router.get("/environments/{environment_id}/drift")
async def get_drift(environment_id: str, request: Request, session: Session) -> dict:
    environment = await environment_or_404(session, environment_id)
    return {
        "items": await drift_items(request, session, environment),
        "checked_at": iso(await session.scalar(select(func.max(Account.updated_at)))),
    }


@router.post("/environments/{environment_id}/drift/{key}")
async def settle_drift(
    environment_id: str, key: str, body: DriftChoice, request: Request, session: Session
) -> dict:
    environment = await environment_or_404(session, environment_id)
    items = [i for i in await drift_items(request, session, environment) if i["key"] == key]
    if not items:
        return await keep_imported(request, session, environment, key, body.choice)
    if body.choice == "revert":
        plan = await put_back(request, session, environment)
        return {"environment": await environment_out(request, session, environment),
                "plan": plan_out(plan, environment)}  # fmt: skip
    if items[0].get("missing"):
        raise fail(409, "missing", MISSING)
    rows = await session.scalars(
        select(Drift).where(
            Drift.environment_id == environment.id, Drift.key == key, Drift.outcome == "pending"
        )
    )
    await keep(request, session, environment, key, items, list(rows))
    return {"environment": await environment_out(request, session, environment), "plan": None}


async def put_back(request: Request, session, environment: Environment) -> Plan:
    """Put it back: a plan of the code, which changes the cloud back to it."""
    try:
        return await make_plan(request, session, environment)
    except Busy:
        raise fail(409, "run_going", RUN_GOING) from None


async def keep(
    request: Request,
    session,
    environment: Environment,
    key: str,
    items: list[dict],
    rows: list,
    code: dict | None = None,
) -> None:
    """Accept into code: writes each item's live value into the definition (saved and applied),
    or with `code` makes it the written code, marks the drift rows it settles accepted, and ends
    the drift when nothing is left."""
    record = await begin(request, "infra_environment_change", "environment", label(environment),
                         {"drift": key, "fields": [i["field"] for i in items]})  # fmt: skip
    lock = saving(environment.id)  # read, change and write with no save in between
    await lock.acquire()
    try:
        await session.refresh(environment)
        now = request.app.state.clock()
        if code is not None:
            environment.code = code
        await session.execute(  # planned from the values before: plan again
            update(Plan)
            .where(Plan.environment_id == environment.id, Plan.status.in_(approvals.STALE))
            .values(status="cancelled", planfile=None)
        )
        for listed in ("definitions", "applied") if code is None else ():
            values = [dict(d) for d in getattr(environment, listed) or []]
            for definition in values:
                if definition["key"] == key:
                    for item in items:
                        put(definition, item["field"], item["live"])
            setattr(environment, listed, values)
        for row in rows:
            row.outcome, row.decided_by, row.decided_at = "accepted", actor_of(request), now
        entry = await history.record(
            request.app.state, session, environment_id=environment.id, kind="decision",
            actor=actor_of(request), started=now, result="done", changes=[],
            output=[], message=f"Kept the live value of {key}.",
        )  # fmt: skip
        await session.flush()
        left = await session.scalar(
            select(func.count()).where(
                Drift.environment_id == environment.id, Drift.outcome == "pending"
            )
        )
        if (
            (environment.drift or {}).get("status") == "drifted"
            and not left
            and not await drift_items(request, session, environment)
        ):
            from omnikrux.infra.drift import advance  # drift imports this module

            environment.drift, _ = advance(environment.drift, entry, iso(now))
            environment.drift["actor"] = actor_of(request)
        await session.commit()
    except BaseException:
        lock.release()
        await finish(request, record, False, "The live value could not be kept.")
        raise
    lock.release()
    await finish(request, record, True)


async def keep_imported(
    request: Request, session, environment: Environment, key: str, choice: str
) -> dict:
    """An adopt whose import plan would change a resource: "keep" writes the cloud's values into
    the definition's extras and plans the import again. "Put back" is applying that plan."""
    plan = await session.scalar(
        select(Plan)
        .where(Plan.environment_id == environment.id, Plan.status != "cancelled")
        .order_by(Plan.created_at.desc())
        .limit(1)
    )
    differs = (
        plan is not None
        and plan.adopt
        and plan.status == "ready"
        and any(c["key"] == key and c["fields"] for c in plan.changes)
    )
    if not differs:
        raise fail(404, "not_found", "This resource no longer differs from its definition.")
    if choice == "revert":
        raise fail(409, "apply_the_plan", "Apply the import plan to put the definition back.")
    kept = (plan.live or {}).get(key)
    if not kept:
        raise fail(422, "cant_keep",
                   "These values can't be kept. Apply the import plan to put the definition back.")  # fmt: skip
    async with saving(environment.id):  # make_plan commits the change with the plan or not at all
        await session.refresh(environment)
        definitions = [dict(d) for d in environment.definitions]
        for definition in definitions:
            if definition["key"] == key:
                definition["extras"] = {**(definition.get("extras") or {}), **kept}
        environment.definitions = definitions
        try:
            plan = await make_plan(request, session, environment, adopt=True)
        except Busy:
            await session.rollback()
            raise fail(409, "run_going", RUN_GOING) from None
        except BaseException:
            await session.rollback()
            raise
    return {"environment": await environment_out(request, session, environment),
            "plan": plan_out(plan, environment)}  # fmt: skip


def put(target: dict, field: str, value) -> None:
    """Sets `core.subnets[0].cidr` in a definition (copying what it changes)."""
    parts = [
        int(p[1:-1]) if p.startswith("[") else p for p in re.findall(r"\[\d+\]|[^.\[\]]+", field)
    ]
    node = target
    for index, part in enumerate(parts[:-1]):
        child = node[part] if isinstance(node, list) else node.get(part)
        if child is None:
            child = [] if isinstance(parts[index + 1], int) else {}
        child = list(child) if isinstance(child, list) else dict(child)
        node[part] = child
        node = child
    node[parts[-1]] = value


@router.post("/secrets/{secret_id}/reveal")
async def reveal_secret(
    secret_id: str, request: Request, session: Session, body: compliance.ReasonIn | None = None
) -> dict:
    row = await session.get(Secret, secret_id)
    if row is None:
        raise fail(404, "not_found", "This secret no longer exists.")
    environment = await environment_or_404(session, row.environment_id)
    on = await compliance.is_on(request.app.state)
    why = compliance.reason_details(on, body.reason if body else None)
    record = await begin(request, "secret_reveal", "secret", f"{label(environment)}/{row.variable}",
                         {"environment": environment.id, **why})  # fmt: skip
    value = request.app.state.box.decrypt(row.value).decode()
    await finish(request, record, True)
    return {"value": value}
