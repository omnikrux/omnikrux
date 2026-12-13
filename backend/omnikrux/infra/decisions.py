"""Drift as decisions (L21): each field a drift check finds changed becomes a row to decide on:
put it back, accept it into the code, or always expect this kind of change. Who made the change
is read lazily from the resource's activity log, the same reader and cache Debug uses, and only
from the one event on that resource that explains it. Nothing is guessed."""

import uuid
from datetime import datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel
from sqlalchemy import func, select

from omnikrux.audit.store import actor_of
from omnikrux.infra import code_edit, debug, history  # debug is still loading: it imports routes
from omnikrux.infra.engine.changes import ARGUMENT, SENSITIVE, UNKNOWN, _plain
from omnikrux.infra.engine.runs import Busy
from omnikrux.infra.environments import (
    MISSING,
    RUN_GOING,
    begin,
    drift_items,
    finish,
    keep,
    label,
    live_rows,
    managed_ids,
    plan_out,
    put_back,
    state_of,
)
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
PAGES = 5  # activity-log pages read to reach back to the change
LATE = timedelta(minutes=15)  # how late CloudTrail may deliver an event
NO_EVENT = ("No activity-log event explains this change. It may be older than 90 days, or "
            "logging was off when it happened.")  # fmt: skip
CANT_KEEP = ("OmniKrux can't write this value into the definition. Put it back, or change the "
             "definition in Build.")  # fmt: skip
OTHERS = ("Accepting this takes every live value of the resource, so decide its other changes "
          "first.")  # fmt: skip
IN_CODE = ("OmniKrux can't write this value into the code field by field. Put it back, or change "
           "the code in Code mode.")  # fmt: skip
# Azure application ids of its portal and CLI, as an Activity Log event's claims name them
AZURE_APPS = {"c44b4083-3bb0-49c1-b47d-974e53cbdf3c": "the Azure portal",
              "04b07795-8ddb-461a-bbee-02f9e1bf7b46": "the Azure CLI"}  # fmt: skip
READ_ONLY = ("get", "list", "describe", "lookup", "head", "aggregatedlist", "testiampermissions")

router = APIRouter()


class Choice(BaseModel):
    choice: Literal["accept", "put_back", "expect"]


def suggestion_of(field: str | None, missing: bool, extra: bool) -> str | None:
    if extra:
        return None
    if missing or any(word in (field or "").lower() for word in SECURITY):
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
            for field in change["fields"]:
                if field["after"] == UNKNOWN:
                    continue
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


# shortcut: rules match field names exactly, so a key with several cloud resources (fields named
# `<address>.<field>`) is not hidden by them; match by address too if users ask
def rule_for(rules: list[ExpectedRule], provider: str, type_: str, field: str | None):
    return next(
        (r for r in rules if (r.provider, r.resource_type, r.field) == (provider, type_, field)),
        None,
    )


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
    if drift.get("status") != "drifted" or not row:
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
        await accept(request, session, environment, row)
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


@router.delete("/drift/expected/{rule_id}", status_code=204)
async def remove_rule(rule_id: str, request: Request, session: Session) -> Response:
    """Rows it hid stay hidden until the next check, which shows them again if still there."""
    rule = await session.get(ExpectedRule, rule_id)
    if rule is None:
        raise fail(404, "not_found", "This expected change is no longer listed.")
    record = await begin(request, "infra_environment_change", "expected_change",
                         f"{rule.resource_type}.{rule.field}", {"remove": rule.provider})  # fmt: skip
    try:
        await session.delete(rule)
        await session.commit()
    except BaseException:
        await finish(request, record, False, "The rule could not be removed.")
        raise
    await finish(request, record, True)
    return Response(status_code=204)


# ---------------------------------------------------------------- the three choices


async def accept(request: Request, session, environment: Environment, row: Drift) -> None:
    """Today's keep, for this one field: a top-level argument of the main resource is written
    into the definition's extras (which win over what is written); anything else takes the live
    values the last sync read for the resource, the way Build's keep does."""
    if environment.code:
        return await accept_in_code(request, session, environment, row)
    if row.missing:
        raise fail(409, "missing", MISSING)
    if row.extra or row.sensitive:
        raise fail(422, "cant_keep", CANT_KEEP)
    if ARGUMENT.fullmatch(row.field or "") and _plain(row.cloud):
        items = [{"key": row.key, "field": f"extras.{row.field}", "live": row.cloud}]
    else:  # keeps every live value of the resource: only when it is the last change left
        others = await session.scalar(
            select(func.count()).where(
                Drift.environment_id == environment.id, Drift.key == row.key,
                Drift.outcome == "pending", Drift.id != row.id,
            )
        )  # fmt: skip
        if others:
            raise fail(422, "cant_keep", OTHERS)
        items = [
            i
            for i in await drift_items(request, session, environment)
            if i["key"] == row.key and not i.get("missing")
        ]
    if not items:
        raise fail(422, "cant_keep", CANT_KEEP)
    await keep(request, session, environment, row.key, items, [row])


async def accept_in_code(request: Request, session, environment: Environment, row: Drift) -> None:
    """Written code: the field's cloud value is written into its block (only that argument's
    lines change), the way keep writes it into a definition. The cloud has it already, so
    nothing is planned; ready plans of the old code are cancelled."""
    if row.missing:
        raise fail(409, "missing", MISSING)
    if row.extra or row.sensitive:
        raise fail(422, "cant_keep", IN_CODE)
    runs = request.app.state.runs
    try:
        runs.claim(environment.id)  # never under a plan or apply of this code
    except Busy:
        raise fail(409, "run_going", RUN_GOING) from None
    try:
        await session.refresh(environment)  # the code an apply kept while this waited
        try:
            files = code_edit.accepted(
                environment.code, row.key, row.resource_type, row.field or "", row.cloud
            )
        except ValueError:
            raise fail(422, "cant_keep", IN_CODE) from None
        files = await code_edit.formatted(runs, files)
        await code_edit.refuse_secrets(request, session, environment, files)
        await keep(request, session, environment, row.key, [{"field": row.field}], [row],
                   code=files)  # fmt: skip
    finally:
        runs.release(environment.id)


async def expect(
    request: Request, session, environment: Environment, row: Drift
) -> tuple[ExpectedRule, int]:
    """A rule for this kind of change; every pending row it matches is hidden, and each
    environment they belong to is counted again."""
    if row.field is None:
        raise fail(422, "cant_expect", "Only a changed field can be expected. Put the resource "
                                       "back or change the code.")  # fmt: skip
    what = f"{row.resource_type}.{row.field}"
    record = await begin(request, "infra_environment_change", "expected_change", what,
                         {"add": row.provider, "environment": environment.id})  # fmt: skip
    try:
        now, actor = request.app.state.clock(), actor_of(request)
        rule = await session.scalar(
            select(ExpectedRule).where(
                ExpectedRule.provider == row.provider,
                ExpectedRule.resource_type == row.resource_type,
                ExpectedRule.field == row.field,
            )
        )
        if rule is None:
            rule = ExpectedRule(id=uuid.uuid4().hex, provider=row.provider,
                                resource_type=row.resource_type, field=row.field, source="user",
                                created_by=actor, created_at=now)  # fmt: skip
            session.add(rule)
        matched = list(
            await session.scalars(
                select(Drift).where(
                    Drift.outcome == "pending",
                    Drift.provider == row.provider,
                    Drift.resource_type == row.resource_type,
                    Drift.field == row.field,
                )
            )
        )
        for found in matched:
            found.outcome, found.rule_id = "expected", rule.id
            found.decided_by, found.decided_at = actor, now
        await session.flush()
        for environment_id in {m.environment_id for m in matched}:
            other = await session.get(Environment, environment_id)
            if other is not None:
                await recount(request, session, other)
        await history.record(
            request.app.state, session, environment_id=environment.id, kind="decision",
            actor=actor, started=now, result="done", changes=[], output=[],
            message=f"Expected: {row.resource_type}.{row.field}, {len(matched)} hidden.",
        )  # fmt: skip
        await session.commit()
    except BaseException:
        await finish(request, record, False, "The rule could not be saved.")
        raise
    await finish(request, record, True)
    return rule, len(matched)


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
