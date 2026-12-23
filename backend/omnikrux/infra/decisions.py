"""Drift as decisions (L21): each field a drift check finds changed becomes a row to decide on:
put it back, accept it into the code, or always expect this kind of change. Who made the change
is read lazily from the resource's activity log, the same reader and cache Debug uses, and only
from the one event on that resource that explains it. Nothing is guessed."""

import re
import uuid
from datetime import datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from omnikrux.audit.store import actor_of
from omnikrux.infra import code_edit, debug, history  # debug is still loading: it imports routes
from omnikrux.infra.engine.changes import ARGUMENT, SENSITIVE, UNKNOWN, _plain
from omnikrux.infra.engine.runs import Busy
from omnikrux.infra.environments import (
    MISSING,
    RUN_GOING,
    begin,
    codegen,
    draft_of,
    drift_items,
    finish,
    keep,
    label,
    live_rows,
    managed_ids,
    plan_out,
    put_back,
    render_input,
    state_of,
)
from omnikrux.infra.migrations.versions.i0009_drift import BUILTIN
from omnikrux.infra.models import (
    Account,
    Drift,
    Environment,
    ExpectedRule,
    History,
    Plan,
    Resource,
    Setting,
    utc,
)
from omnikrux.infra.providers.base import Unsupported, pick
from omnikrux.infra.routes import Session, fail, iso, view
from omnikrux.security.identity import require

# a field whose name holds one of these is about who can reach or read something: put it back
SECURITY = ("public", "ingress", "egress", "cidr", "encrypt", "kms", "policy", "acl", "ssl", "tls",
            "https", "firewall", "network_rules", "admin", "password")  # fmt: skip
FIELDED = ("update", "replace", "import")  # changes whose fields are each a decision
CLOSED = ("resolved", "accepted")  # rows a check no longer matches
OPEN_PLAN = ("planning", "ready", "approval", "waiting", "applying")
PREFIXES = {
    "aws_": "aws",
    "azurerm_": "azure",
    "azapi_": "azure",
    "google_": "gcp",
    "hcloud_": "hetzner",
    "proxmox_": "proxmox",
    "vsphere_": "vsphere",
    "digitalocean_": "digitalocean",
    "cloudflare_": "cloudflare",
    "oci_": "oci",
}
# a field of a key with several cloud resources is named `<address>.<name>`
ADDRESS = re.compile(rf"((?:{'|'.join(PREFIXES)})\w*\.[^.\[]+(?:\[[^\]]*\])?)\.(.+)")
MARK = "omnikrux_main"
TAGS_ALL = re.compile(r"(^|\.)tags_all(?=\.|$)")  # AWS says every tag twice
TAG_MAP = re.compile(r"(tags|labels|resource_labels)\.[^.\[\]]+")
PAGES = 5  # activity-log pages read to reach back to the change
LATE = timedelta(minutes=15)  # how late CloudTrail may deliver an event
NO_EVENT = ("No activity-log event explains this change. It may be older than 90 days, or "
            "logging was off when it happened.")  # fmt: skip
CANT_KEEP = ("OmniKrux can't write this value into the definition. Put it back, or change the "
             "definition in Build.")  # fmt: skip
OTHERS = ("Accepting this takes every live value of the resource, and one of them is a secret "
          "OmniKrux does not write. Put that one back first.")  # fmt: skip
UNCOVERED = ("OmniKrux can't write every one of these changes into the definition. Put back the "
             "ones it can't, or change the definition in Build.")  # fmt: skip
TOGETHER = ("Accepting takes every change of this resource, and the list is not the one you "
            "confirmed. Reload, check it and accept again.")  # fmt: skip
IN_CODE = ("OmniKrux can't write this value into the code field by field. Put it back, or change "
           "the code in Code mode.")  # fmt: skip
# Azure application ids of its portal and CLI, as an Activity Log event's claims name them
AZURE_APPS = {"c44b4083-3bb0-49c1-b47d-974e53cbdf3c": "the Azure portal",
              "04b07795-8ddb-461a-bbee-02f9e1bf7b46": "the Azure CLI"}  # fmt: skip
READ_ONLY = ("get", "list", "describe", "lookup", "head", "aggregatedlist", "testiampermissions")

router = APIRouter()


class Choice(BaseModel):
    choice: Literal["accept", "put_back", "expect"]
    # accept: the resource's other changes the person confirmed it takes along
    together: list[str] = Field(default=[], max_length=500)


class NewRule(BaseModel):
    provider: Literal[tuple(sorted(set(PREFIXES.values())))]
    resource_type: str = Field(min_length=1, max_length=200)
    field: str = Field(min_length=1, max_length=500)


def split(field: str) -> tuple[str | None, str]:
    """(the address in front of the field's name, or None; the name)."""
    found = ADDRESS.fullmatch(field)
    return (found[1], found[2]) if found else (None, field)


def suggestion_of(field: str | None, missing: bool, extra: bool) -> str | None:
    if extra:
        return None
    # managed-by is OmniKrux's own marker: accepting would drop it from the code for good
    if (
        missing
        or field == "tags.managed-by"
        or any(word in (field or "").lower() for word in SECURITY)
    ):
        return "put_back"
    return "accept"


def provider_of(environment: Environment, key: str, type_: str, accounts: dict) -> str:
    """The definition's cloud, else the cloud type's prefix, else the environment's account."""
    for definition in (environment.applied or []) + environment.definitions:
        if definition["key"] == key:
            return definition["provider"]
    for prefix, provider in PREFIXES.items():
        if type_.startswith(prefix):
            return provider
    return next((accounts[a] for a in environment.account_ids if a in accounts), "")


def found_in(listed: list[dict]) -> list[dict]:
    """The decisions in a check's changes: each changed field of an update, one row for a
    resource the code has and the cloud lost (`missing`) or the cloud has and the code not
    (`extra`). A bare import is not drift; a value only known after apply follows another."""
    out = []
    for change in listed:
        base = {"key": change["key"], "resource_type": change["type"] or "", "sensitive": False,
                "code": None, "cloud": None, "missing": False, "extra": False, "field": None}  # fmt: skip
        if change["action"] == "create":
            out.append(base | {"missing": True})
        elif change["action"] == "delete":
            out.append(base | {"extra": True})
        elif change["action"] in FIELDED:
            names = {f["name"] for f in change["fields"]}
            for field in change["fields"]:
                twin = TAGS_ALL.sub(r"\1tags", field["name"])
                if field["after"] == UNKNOWN or (twin != field["name"] and twin in names):
                    continue
                if any(n.startswith(field["name"] + ".") for n in names):
                    continue  # a map whose keys are listed below it: the keys say what changed
                hidden = SENSITIVE in (field["before"], field["after"])
                out.append(base | {"field": field["name"], "sensitive": hidden,
                                   "code": None if hidden else field["after"],
                                   "cloud": None if hidden else field["before"]})  # fmt: skip
    return out


def counted(listed: list[dict], expected: set[tuple[str, str | None]]) -> list[dict]:
    """The changes that count as drift: not those whose every decision is expected."""
    out = []
    for change in listed:
        rows = [(r["key"], r["field"]) for r in found_in([change])]
        if not (rows and all(row in expected for row in rows)):
            out.append(change)
    return out


def covers(rule: ExpectedRule, field: str | None) -> bool:
    """A rule names the field alone; one saved with the address in front still matches."""
    return field is not None and rule.field in (field, split(field)[1])


def rule_for(rules: list[ExpectedRule], provider: str, type_: str, field: str | None):
    return next(
        (r for r in rules
         if (r.provider, r.resource_type) == (provider, type_) and covers(r, field)),
        None,
    )  # fmt: skip


async def record(session, environment: Environment, listed: list[dict], now: datetime) -> list:
    """Brings the environment's rows in line with a check that ran: new ones pending, found ones
    kept (a changed cloud value clears the cached source), the rest resolved. Returns the changes
    that count, without the expected ones. The caller commits."""
    rules = list(await session.scalars(select(ExpectedRule)))
    accounts = dict((await session.execute(select(Account.id, Account.provider))).all())
    rows = {
        (r.key, r.field): r
        for r in await session.scalars(
            select(Drift).where(
                Drift.environment_id == environment.id, Drift.outcome.not_in(CLOSED)
            )
        )
    }
    seen = set()
    for item in found_in(listed):
        where = (item["key"], item["field"])
        if where in seen:  # one key's field written twice can't happen; never two rows anyway
            continue
        seen.add(where)
        provider = provider_of(environment, item["key"], item["resource_type"], accounts)
        row = rows.get(where)
        if row is None:
            row = rows[where] = Drift(
                id=uuid.uuid4().hex, environment_id=environment.id, provider=provider,
                found_at=now, outcome="pending", **item,
            )  # fmt: skip
            session.add(row)
        elif (row.cloud, row.code, row.sensitive) != (
            item["cloud"],
            item["code"],
            item["sensitive"],
        ):
            if row.cloud != item["cloud"]:  # a new change: its source is looked for again
                row.source, row.found_at = None, now
            row.cloud, row.code, row.sensitive = item["cloud"], item["code"], item["sensitive"]
        row.seen_at = now
        row.suggestion = suggestion_of(row.field, row.missing, row.extra)
        if row.outcome == "put_back" and row.plan_id:  # its plan may not be applied yet
            plan = await session.get(Plan, row.plan_id)
            if plan is not None and plan.status in OPEN_PLAN:
                continue
            row.plan_id = None
        rule = rule_for(rules, provider, row.resource_type, row.field)
        row.outcome, row.rule_id = ("expected", rule.id) if rule else ("pending", None)
    for where, row in rows.items():
        if where not in seen:
            row.outcome = "resolved"
    expected = {where for where, row in rows.items() if row.outcome == "expected"}
    return counted(listed, expected)


async def recount(request: Request, session, environment: Environment) -> None:
    """The environment's drift counted again the way its last check counted it, with the rows
    now expected left out: only expected drift left is In sync, with no bell."""
    drift = environment.drift or {}
    row = drift.get("history_id") and await session.get(History, drift["history_id"])
    if drift.get("status") not in ("drifted", "in_sync") or not row or row.result != "done":
        return
    expected = set(
        (await session.execute(
            select(Drift.key, Drift.field).where(
                Drift.environment_id == environment.id, Drift.outcome == "expected"
            )
        )).all()
    )  # fmt: skip
    from omnikrux.infra.drift import advance  # drift imports this module

    new, _ = advance(
        drift, row, drift["checked_at"], history.counts(counted(row.changes, expected))
    )
    new["actor"] = actor_of(request) if new["status"] == "in_sync" else drift.get("actor")
    if drift["status"] == "in_sync" and new["status"] == "drifted":
        new["noticed"] = True  # shown again by hand: no bell
    environment.drift = new


# ---------------------------------------------------------------- out


def rule_out(rule: ExpectedRule | None) -> dict | None:
    if rule is None:
        return None
    return {"id": rule.id, "provider": rule.provider, "resource_type": rule.resource_type,
            "field": rule.field, "source": rule.source, "created_by": rule.created_by,
            "created_at": iso(rule.created_at)}  # fmt: skip


def decision_out(row: Drift, environment: Environment, rule: ExpectedRule | None) -> dict:
    return {
        "id": row.id,
        "environment_id": row.environment_id,
        "environment_name": label(environment),
        "key": row.key,
        "resource_type": row.resource_type,
        "provider": row.provider,
        "field": row.field,
        "missing": row.missing,
        "extra": row.extra,
        "sensitive": row.sensitive,
        "code": row.code,
        "cloud": row.cloud,
        "found_at": iso(row.found_at),
        "suggestion": row.suggestion,
        "outcome": row.outcome,
        "can_accept": not environment.code or not (row.missing or row.extra or row.sensitive),
        "rule": rule_out(rule),
        "source": row.source,
    }


def showing(environment: Environment) -> bool:
    """Rows stand for the last check only while its drift does: an apply since leaves them
    unknown until the next check, so they are not shown. A clean plan settles them like a check."""
    return environment.drift is not None


async def decision_or_404(session, decision_id: str) -> tuple[Drift, Environment]:
    row = await session.get(Drift, decision_id)
    environment = row and await session.get(Environment, row.environment_id)
    if row is None or environment is None:
        raise fail(404, "not_found", "This change is no longer listed.")
    return row, environment


# ---------------------------------------------------------------- routes


@router.get("/drift/decisions")
async def list_decisions(
    session: Session,
    environment: Annotated[str | None, Query(max_length=200)] = None,
    expected: bool = False,
) -> dict:
    found = await session.execute(
        select(Drift, Environment)
        .join(Environment, Environment.id == Drift.environment_id)
        .where(Drift.outcome.in_(("pending", "expected")))
        .order_by(Drift.found_at.desc(), Drift.key, Drift.field)
    )
    rows = [(d, e) for d, e in found if showing(e)]
    rules = {r.id: r for r in await session.scalars(select(ExpectedRule))}
    pending = [(d, e) for d, e in rows if d.outcome == "pending"]
    chips: dict[str, dict] = {}
    for _, e in pending:
        chips.setdefault(e.id, {"id": e.id, "name": label(e), "count": 0})["count"] += 1
    mine = [(d, e) for d, e in rows if environment in (None, e.id)]
    want = "expected" if expected else "pending"
    setting = await session.get(Setting, 1)
    return {
        "items": [decision_out(d, e, rules.get(d.rule_id)) for d, e in mine if d.outcome == want],
        "total": len(pending),
        "expected": sum(d.outcome == "expected" for d, _ in mine),
        "environments": sorted(chips.values(), key=lambda c: c["name"]),
        "checked_at": iso(setting.drift_checked_at) if setting else None,
    }


@router.get("/drift/decisions/{decision_id}/source")
async def get_source(decision_id: str, request: Request, session: Session) -> dict:
    row, environment = await decision_or_404(session, decision_id)
    if row.source:
        return row.source
    found = await source_of(request, session, row, environment)
    young = request.app.state.clock() - utc(row.found_at) < LATE
    # a failed read is asked again next time; so is "none" while the log may still deliver it
    if found["status"] == "found" or (found["status"] == "none" and not young):
        row.source = found
        await session.commit()
    return found


@router.post("/drift/decisions/{decision_id}")
async def decide(decision_id: str, body: Choice, request: Request, session: Session) -> dict:
    row, environment = await decision_or_404(session, decision_id)
    if body.choice == "expect":  # the rule hides this change in every environment
        require(request, "infra", "operator")
    if row.outcome != "pending" or not showing(environment):  # an apply since settled it
        raise fail(409, "decided", "This change was decided already. Reload to see what is left.")
    plan, rule, hidden = None, None, 0
    if body.choice == "put_back":
        plan = await put_back(request, session, environment)
        # the plan puts back every change of the environment, so each is decided by it
        for other in await session.scalars(
            select(Drift).where(Drift.environment_id == environment.id, Drift.outcome == "pending")
        ):
            other.outcome, other.plan_id = "put_back", plan.id
            other.decided_by, other.decided_at = actor_of(request), request.app.state.clock()
        await session.commit()
    elif body.choice == "accept":
        await accept(request, session, environment, row, body.together)
        from omnikrux.infra import places  # places builds on these routes

        places.commit_soon(request.app.state, environment.id,
                           f"Accept drift in {label(environment)}", actor_of(request))  # fmt: skip
    else:
        rule, hidden = await expect(request, session, environment, row)
    return {
        "decision": decision_out(row, environment, rule),
        "plan": plan_out(plan, environment) if plan else None,
        "rule": rule_out(rule),
        "hidden": hidden,
    }


@router.get("/drift/expected")
async def list_rules(session: Session) -> dict:
    rules = await session.scalars(
        select(ExpectedRule).order_by(
            ExpectedRule.provider, ExpectedRule.resource_type, ExpectedRule.field
        )
    )
    return {"items": [rule_out(r) for r in rules]}


async def recount_all(request: Request, session, environment_ids: set[str]) -> None:
    for environment_id in environment_ids:
        environment = await session.get(Environment, environment_id)
        if environment is not None:
            await recount(request, session, environment)


async def hide(request: Request, session, rule: ExpectedRule) -> int:
    """Every pending row the rule matches is expected now, and its environment counted again."""
    now, actor = request.app.state.clock(), actor_of(request)
    await session.flush()
    pending = await session.scalars(
        select(Drift).where(
            Drift.outcome == "pending",
            Drift.provider == rule.provider,
            Drift.resource_type == rule.resource_type,
        )
    )
    matched = [row for row in pending if covers(rule, row.field)]
    for row in matched:
        row.outcome, row.rule_id = "expected", rule.id
        row.decided_by, row.decided_at = actor, now
    await session.flush()
    await recount_all(request, session, {row.environment_id for row in matched})
    return len(matched)


async def rule_of(request: Request, session, provider: str, type_: str, field: str):
    """The rule for this kind of change, made if there is none; a built-in one comes back as
    built-in."""
    rule = await session.scalar(
        select(ExpectedRule).where(
            ExpectedRule.provider == provider,
            ExpectedRule.resource_type == type_,
            ExpectedRule.field == field,
        )
    )
    if rule is not None:
        return rule
    number = next((n for n, b in enumerate(BUILTIN, 1) if b == (provider, type_, field)), None)
    rule = ExpectedRule(
        id=f"builtin{number}" if number else uuid.uuid4().hex, provider=provider,
        resource_type=type_, field=field, source="builtin" if number else "user",
        created_by=None if number else actor_of(request), created_at=request.app.state.clock(),
    )  # fmt: skip
    session.add(rule)
    return rule


async def add_rules(request: Request, session, wanted: list[tuple], target: str) -> list:
    record = await begin(request, "infra_environment_change", "expected_change", target,
                         {"add": [list(w) for w in wanted]})  # fmt: skip
    try:
        rules = []
        for provider, type_, field in wanted:
            rules.append(await rule_of(request, session, provider, type_, field))
            await hide(request, session, rules[-1])
        await session.commit()
    except BaseException:
        await finish(request, record, False, "The rule could not be saved.")
        raise
    await finish(request, record, True)
    return rules


@router.post("/drift/expected")
async def add_rule(body: NewRule, request: Request, session: Session) -> dict:
    require(request, "infra", "operator")
    wanted = (body.provider, body.resource_type, body.field)
    rules = await add_rules(request, session, [wanted], f"{body.resource_type}.{body.field}")
    return rule_out(rules[0])


@router.post("/drift/expected/builtin")
async def restore_builtin(request: Request, session: Session) -> dict:
    require(request, "infra", "operator")
    rules = await add_rules(request, session, BUILTIN, "built-in rules")
    return {"items": [rule_out(r) for r in rules]}


@router.delete("/drift/expected/{rule_id}", status_code=204)
async def remove_rule(rule_id: str, request: Request, session: Session) -> Response:
    """What the rule hid is listed again."""
    rule = await session.get(ExpectedRule, rule_id)
    if rule is None:
        raise fail(404, "not_found", "This expected change is no longer listed.")
    record = await begin(request, "infra_environment_change", "expected_change",
                         f"{rule.resource_type}.{rule.field}", {"remove": rule.provider})  # fmt: skip
    try:
        await session.delete(rule)
        await session.flush()
        rules = list(await session.scalars(select(ExpectedRule)))
        hidden = list(
            await session.scalars(
                select(Drift).where(Drift.rule_id == rule_id, Drift.outcome == "expected")
            )
        )
        for row in hidden:
            other = rule_for(rules, row.provider, row.resource_type, row.field)
            row.rule_id = other and other.id
            if other is None:
                row.outcome, row.decided_by, row.decided_at = "pending", None, None
        await session.flush()
        await recount_all(request, session, {row.environment_id for row in hidden})
        await session.commit()
    except BaseException:
        await finish(request, record, False, "The rule could not be removed.")
        raise
    await finish(request, record, True)
    return Response(status_code=204)


# ---------------------------------------------------------------- the three choices


async def taken_along(
    session, environment: Environment, row: Drift, together: list[str]
) -> tuple[list[Drift], bool]:
    """The resource's other pending changes this accept writes too (exactly the ones the person
    confirmed), and whether one is left that is never written (a secret, a missing resource)."""
    others = list(
        await session.scalars(
            select(Drift).where(
                Drift.environment_id == environment.id, Drift.key == row.key,
                Drift.outcome == "pending", Drift.id != row.id,
            )
        )
    )  # fmt: skip
    writable = [o for o in others if not (o.missing or o.extra or o.sensitive)]
    if {o.id for o in writable} != set(together):
        raise fail(409, "confirm_all", TOGETHER)
    return writable, len(writable) < len(others)


def main_of(request: Request, environment: Environment, key: str) -> str | None:
    """The address of the resource that takes the definition's extras, which is often not the
    first one written (a VM's network card comes before it): the one a marker extra lands on."""
    data = render_input(environment, {}, request.app.state.endpoints)
    data = data | {"definitions": [
        d | {"extras": {**(d.get("extras") or {}), MARK: True}} if d.get("key") == key else d
        for d in data["definitions"]
    ]}  # fmt: skip
    try:
        files = codegen(request).render(data)
    except ValueError:
        return None
    return next(
        (b.address for f, text in files.items() for b in code_edit.blocks(f, text)
         if any(i.name == MARK for i in b.items)),
        None,
    )  # fmt: skip


async def build_items(
    request: Request, session, environment: Environment, rows: list[Drift]
) -> tuple[list[dict], list[Drift]]:
    """What each row writes into its definition, and the rows with no place of their own."""
    key = rows[0].key
    code, _ = await draft_of(request, session, environment)
    main = main_of(request, environment, key)
    items, unwritten = {}, []
    for row in rows:
        address, name = split(row.field or "")
        name = TAGS_ALL.sub(r"\1tags", name)
        type_ = address.split(".")[0] if address else row.resource_type
        on_main = address in (None, main)
        if on_main and ARGUMENT.fullmatch(name) and _plain(row.cloud):
            items[f"extras.{name}"] = row.cloud
        elif on_main and main and (entry := TAG_MAP.fullmatch(name)):
            # the whole map, as written, with this one entry changed
            try:
                code = code_edit.accepted(code, key, type_, f"{main}.{name}", row.cloud)
            except ValueError:
                unwritten.append(row)
                continue
            items[f"extras.{entry[1]}"] = next(
                code_edit.literal(i.value)
                for f, t in code.items() for b in code_edit.blocks(f, t) if b.address == main
                for i in b.items if i.name == entry[1]
            )  # fmt: skip
        elif (type_, name) == (
            "aws_s3_bucket_versioning",
            "versioning_configuration[0].status",
        ) and (row.cloud in ("Enabled", "Suspended")):
            items["core.versioning"] = row.cloud == "Enabled"
        else:
            unwritten.append(row)
    return [{"key": key, "field": f, "live": v} for f, v in items.items()], unwritten


async def accept(
    request: Request, session, environment: Environment, row: Drift, together: list[str]
) -> None:
    """Today's keep, for this change and the resource's others: each is written into the
    definition's extras (which win over what is written) or core; one with no place of its own
    takes the live values the last sync read for the resource, the way Build's keep does."""
    if environment.code:
        return await accept_in_code(request, session, environment, row, together)
    if row.missing:
        raise fail(409, "missing", MISSING)
    if row.extra or row.sensitive:
        raise fail(422, "cant_keep", CANT_KEEP)
    others, left = await taken_along(session, environment, row, together)
    rows = [row, *others]
    items, unwritten = await build_items(request, session, environment, rows)
    if unwritten:  # keeps every live value of the resource
        if left:
            raise fail(422, "cant_keep", OTHERS)
        live = [
            i
            for i in await drift_items(request, session, environment)
            if i["key"] == row.key and not i.get("missing")
        ]
        if not live:
            raise fail(422, "cant_keep", CANT_KEEP)
        items = live + items  # what the check saw is newer than the last sync
        # Several confirmed together: none is marked accepted unless it is really written.
        written = {i["field"] for i in items}
        if others and any(r.field not in written for r in unwritten):
            raise fail(422, "cant_keep", UNCOVERED)
    await keep(request, session, environment, row.key, items, rows)


async def accept_in_code(
    request: Request, session, environment: Environment, row: Drift, together: list[str]
) -> None:
    """Written code: each field's cloud value is written into its block (only that argument's
    lines change), the way keep writes it into a definition. The cloud has it already, so
    nothing is planned; ready plans of the old code are cancelled."""
    if row.missing:
        raise fail(409, "missing", MISSING)
    if row.extra or row.sensitive:
        raise fail(422, "cant_keep", IN_CODE)
    others, _ = await taken_along(session, environment, row, together)
    rows = [row, *others]
    runs = request.app.state.runs
    try:
        runs.claim(environment.id)  # never under a plan or apply of this code
    except Busy:
        raise fail(409, "run_going", RUN_GOING) from None
    try:
        await session.refresh(environment)  # the code an apply kept while this waited
        files = environment.code
        try:
            for one in rows:
                field = TAGS_ALL.sub(r"\1tags", one.field or "")
                files = code_edit.accepted(files, one.key, one.resource_type, field, one.cloud)
        except ValueError:
            raise fail(422, "cant_keep", IN_CODE) from None
        files = await code_edit.formatted(runs, files)
        await code_edit.refuse_secrets(request, session, environment, files)
        await keep(request, session, environment, row.key, [{"field": r.field} for r in rows],
                   rows, code=files)  # fmt: skip
    finally:
        runs.release(environment.id)


async def expect(
    request: Request, session, environment: Environment, row: Drift
) -> tuple[ExpectedRule, int]:
    """A rule for this kind of change (its plain field name); every pending row it matches is
    hidden, and each environment they belong to is counted again."""
    if row.field is None:
        raise fail(422, "cant_expect", "Only a changed field can be expected. Put the resource "
                                       "back or change the code.")  # fmt: skip
    field = split(row.field)[1]
    what = f"{row.resource_type}.{field}"
    record = await begin(request, "infra_environment_change", "expected_change", what,
                         {"add": row.provider, "environment": environment.id})  # fmt: skip
    try:
        now, actor = request.app.state.clock(), actor_of(request)
        rule = await rule_of(request, session, row.provider, row.resource_type, field)
        hidden = await hide(request, session, rule)
        await history.record(
            request.app.state, session, environment_id=environment.id, kind="decision",
            actor=actor, started=now, result="done", changes=[], output=[],
            message=f"Expected: {what}, {hidden} hidden.",
        )  # fmt: skip
        await session.commit()
    except BaseException:
        await finish(request, record, False, "The rule could not be saved.")
        raise
    await finish(request, record, True)
    return rule, hidden


# ---------------------------------------------------------------- the source


async def resource_of(request: Request, session, environment: Environment, key: str):
    """The synced copy of the key's resource: by its definition, else by its id in the state."""
    found = await live_rows(request, session, environment)
    if key in found:
        return found[key]
    for native in sorted(managed_ids(state_of(request, environment)).get(key, ())):
        query = select(Resource).where(
            (func.lower(Resource.native_id) == native)
            | func.lower(Resource.native_id).endswith("/" + native, autoescape=True)
        )
        if environment.account_ids:
            query = query.where(Resource.account_id.in_(environment.account_ids))
        row = await session.scalar(query.limit(1))
        if row is not None:
            return row
    return None


def unavailable(message: str) -> dict:
    return source(status="unavailable", message=message)


def source(**known) -> dict:
    empty = dict.fromkeys(("who", "how", "at", "action", "reason", "message"))
    return empty | {"status": "none", "message": NO_EVENT} | known


def read_only(event: dict) -> bool:
    raw = event.get("raw") or {}
    if raw.get("readOnly") in (True, "true"):
        return True
    name = str(raw.get("eventName") or pick(raw, "data.eventName") or "").lower()
    method = str(pick(raw, "protoPayload.methodName") or "").rsplit(".", 1)[-1].lower()  # GCP
    operation = str((raw.get("operationName") or {}).get("value") or "").lower()
    action = str(pick(raw, "data.request.action") or "").upper()  # OCI
    return (name.startswith(READ_ONLY) or method.startswith(READ_ONLY)
            or operation.endswith("/read") or action in ("GET", "HEAD"))  # fmt: skip


def how_of(provider: str, raw: dict) -> str:
    if provider == "azure":
        return AZURE_APPS.get(str((raw.get("claims") or {}).get("appid") or "").lower(),
                              "an Azure API call")  # fmt: skip
    if provider == "oci" and pick(raw, "data.identity.consoleSessionId"):
        return "the OCI Console"
    agent = str(raw.get("userAgent") or pick(raw, "protoPayload.requestMetadata.callerSuppliedUserAgent")
                or pick(raw, "data.identity.userAgent") or "").lower()  # fmt: skip
    if provider == "gcp" and "mozilla" in agent:
        return "the Google Cloud console"
    # shortcut: `sessionCredentialFromConsole` is scrubbed from kept events (it says
    # "credential"), so the console is told by its user agents; keep the flag if they fall short
    if provider == "aws" and ("console.amazonaws.com" in agent or "signin.amazonaws.com" in agent):
        return "the AWS Console"
    if "terraform" in agent or "opentofu" in agent:
        return "Terraform"
    if provider == "aws" and "aws-cli" in agent:
        return "the AWS CLI"
    if provider == "aws" and ("aws-sdk" in agent or "boto" in agent):
        return "an AWS SDK"
    if provider == "gcp" and ("google-cloud-sdk" in agent or "gcloud" in agent):
        return "the gcloud CLI"
    if provider == "oci" and "oracle-pythoncli" in agent:
        return "the OCI CLI"
    if provider == "oci" and agent.startswith("oracle-"):
        return "an OCI SDK"
    return "an API call"


def explained(row: Drift, event: dict) -> dict:
    at = datetime.fromisoformat(event["at"])
    who = event.get("who") or "Someone"
    how = how_of(row.provider, event.get("raw") or {})
    when = f"on {at:%d %b %Y} at {at:%H:%M} UTC"
    return source(status="found", who=event.get("who"), how=how, at=event["at"],
                  action=event.get("action"), reason=f"{who} made this change from {how}, {when}.",
                  message=None)  # fmt: skip


async def source_of(request: Request, session, row: Drift, environment: Environment) -> dict:
    """The newest successful write on the resource between the environment's last apply and the
    check that found the change. No guessing from other resources or nearby times."""
    resource = await resource_of(request, session, environment, row.key)
    if resource is None:
        return source()
    v = await view(request, session)
    if resource.account_id not in v.ids:
        return unavailable("This resource's cloud account is not connected now.")
    since, until = utc(environment.last_apply_at), utc(row.found_at)
    cursor = None
    for page in range(PAGES):
        got = (await debug._settled(debug._ask(request, v, resource, "history", debug._stored(resource), cursor)))[0]  # fmt: skip
        if page == 0:  # the first page is kept for Debug's What changed, as Debug keeps it
            body = await debug._kept(request, session, f"changes:{resource.id}", got,
                                     debug.history_body, debug.NO_HISTORY)  # fmt: skip
            if body["error"] or body["note"]:
                return unavailable(body["note"] or body["error"]["message"])
        elif isinstance(got, debug.Failed):
            return unavailable(got.error["message"])
        elif isinstance(got, Unsupported):
            return unavailable(str(got))
        else:
            body = await debug.history_body(got)
        events = body["events"]
        for event in events:
            at = utc(datetime.fromisoformat(event["at"]))
            if at > until or event.get("failed") or read_only(event):
                continue
            if since is not None and at <= since:
                return source()
            return explained(row, event)
        oldest = events and utc(datetime.fromisoformat(events[-1]["at"]))
        if not body["next"] or (since is not None and oldest and oldest <= since):
            return source()
        cursor = body["next"]
    return unavailable(f"This resource has more activity-log events since the change than "
                       f"OmniKrux reads ({PAGES * 50}). Open What changed in Debug to read them.")  # fmt: skip
