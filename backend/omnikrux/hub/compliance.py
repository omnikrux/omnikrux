"""Compliance mode (X49): one hub switch that holds the stricter settings 2 to 12 of the G0
report. The Compliance app turns it on through the internal port after a clean scan; an admin
turns it off here with a typed confirmation and a reason. It helps you meet a framework's
controls; it never makes an install certified."""

import asyncio
import json
import logging
import os
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import and_, or_, select

from omnikrux.audit.api import AUDIT_HOLD_KEY, keep_floor, keep_setting
from omnikrux.audit.store import (
    LOCAL_ACTOR,
    SYSTEM_ACTOR,
    AppAuditEntry,
    AuditRecord,
    AuditUnavailable,
    no_audit_message,
)
from omnikrux.backup import CHAINS
from omnikrux.clusters.kubeconfig import plain_cluster
from omnikrux.hub.address import is_local, public_address
from omnikrux.hub.api import audited_change
from omnikrux.hub.models import HubSetting, NoticeRecord
from omnikrux.hub.notify.channels import BUILTIN
from omnikrux.hub.notify.notifier import NotifyRequest
from omnikrux.hub.people.store import MAX_TOKEN_DAYS, STRICT, STRICT_TOKEN_DAYS
from omnikrux.joinkey import caller
from omnikrux.security.identity import HEADER as PERSON
from omnikrux.security.identity import HUB_APP, SCOPE_KEY, Identity, can, require

log = logging.getLogger(__name__)
router = APIRouter()
internal = APIRouter(prefix="/internal", include_in_schema=False)

NAME = "Compliance mode"
CONFIRM = "turn off"
WATCH_SECONDS = 3600  # the chain head goes to the log every hour
FULL_CHECK_EVERY = 24  # and the whole chain is checked every 24th time: daily


def _fail(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


async def security_event(
    state: Any, title: str, *, level: str = "warning", bell_when_off: bool = True, always=False
) -> None:
    """Setting 9: on (or `always`), a security event goes to the bell and the default channel;
    off, to the bell only (or nowhere without `bell_when_off`)."""
    people = getattr(state, "people", None)
    if people is None:  # the one-process Kubernetes app (omnikrux.main) has no people or channels
        return
    if always or await people.strict():
        request = NotifyRequest("hub", title, link="#/audit", level=level)
        await state.notifier.notify(request, base=await public_address(state), actor="hub")
    elif bell_when_off:
        await state.notices.add("hub", title, None, "#/audit", level)


async def strict_notices(state: Any) -> None:
    """What only the environment can change: a retention under the floor (raised to it), and,
    when on, a secret key read from its file (setting 12)."""
    settings = state.settings
    days = settings.audit_keep_days
    floor = await keep_floor(state.sessionmaker)
    notes = []
    if days and days < floor:
        notes.append(
            f"OMNIKRUX_AUDIT_KEEP_DAYS={days} is under the floor: audit records are kept "
            f"{floor} days."
        )
    if await state.people.strict() and not settings.secret_key:
        notes.append(
            "The secret key is read from its file in the data folder. Keep it in a secret store "
            "and pass it as OMNIKRUX_SECRET_KEY instead."
        )
    for note in notes:
        log.warning(note)
        async with state.sessionmaker() as session:  # one notice, not one per restart
            shown = await session.scalar(
                select(NoticeRecord.id).where(NoticeRecord.title == note).limit(1)
            )
        if shown is None:
            await state.notices.add("hub", note, None, "#/settings/compliance", "warning")


# Setting 11: plain connections


def plain_mail(server: dict | None) -> bool:
    """A mail account that sends its password without encryption to another machine."""
    return any(
        isinstance(half := (server or {}).get(part), dict)
        and half.get("security") == "none"
        and not is_local(str(half.get("host", "")))
        for part in ("imap", "smtp")
    )


async def plain_connections(state: Any, accounts: list) -> list[dict[str, str]]:
    """`accounts`: the mail accounts the reader may see."""
    found = [
        {"kind": "mail", "id": a.id, "name": a.address} for a in accounts if plain_mail(a.server)
    ]
    for info in await state.registry.list():
        try:
            config = await state.registry.get_kubeconfig(info.id)
        except Exception:  # noqa: BLE001, S112 (a cluster OmniKrux won't use is not a connection)
            continue
        if plain_cluster(config, info.original_server or info.server):
            found.append({"kind": "cluster", "id": info.id, "name": info.name})
    return found


# The read: each setting, what on requires, and facts about this install


def _cap_eff() -> str:
    try:
        lines = Path("/proc/self/status").read_text().splitlines()
    except OSError:
        return "unknown"
    for line in lines:
        if line.startswith("CapEff:"):
            value = line.split()[1]
            return "none" if int(value, 16) == 0 else value
    return "unknown"


def _read_only_root() -> bool | str:
    try:
        mounts = Path("/proc/self/mounts").read_text().splitlines()
    except OSError:
        return "unknown"
    found: bool | str = "unknown"
    for line in mounts:
        parts = line.split()
        if len(parts) > 3 and parts[1] == "/":
            found = "ro" in parts[3].split(",")  # the last mount on / is the one in use
    return found


def _arrived(request: Request) -> str:
    if request.url.scheme == "https":
        return "https"
    return (
        "http from this machine"
        if is_local(request.client.host if request.client else "")
        else "http"
    )


async def _last(state: Any, action: str) -> dict[str, datetime]:
    """When each app last finished `action`, as the backup tool notes it (last_<action>:<app>)."""
    like = f"last_{action}:%".replace("_", "\\_")
    async with state.sessionmaker() as session:
        rows = await session.scalars(
            select(HubSetting).where(HubSetting.key.like(like, escape="\\"))
        )
        return {row.key.split(":", 1)[1]: datetime.fromisoformat(row.value) for row in rows}


def _said(when: dict[str, datetime]) -> str:
    return ", ".join(f"{app} {at:%Y-%m-%d %H:%M} UTC" for app, at in sorted(when.items()))


def _within(when: dict[str, datetime], days: int, kept: set[str]) -> bool:
    """G0 H13: the hub and every installed app with a database did one within `days`."""
    since = datetime.now(UTC) - timedelta(days=days)
    return all(app in when and when[app] >= since for app in kept)


async def _checks(request: Request, arrived: str, keep_source: str) -> list[dict[str, Any]]:
    state = request.app.state
    user = await state.people.break_glass()
    try:
        status = await state.audit.chain_status()
        chain = "intact" if status.intact else f"broken at record {status.broken_id}"
    except Exception:  # noqa: BLE001 (a fact we can't read is said so)
        chain = "unknown"
    # Rows of removed apps don't count; an installed app with a database and no row does.
    kept = {"hub"} | {a.id for a in state.directory.apps() if a.id in CHAINS}
    backups, tests = await _last(state, "backup"), await _last(state, "restore_test")
    backups = {app: at for app, at in backups.items() if app in kept}
    tests = {app: at for app, at in tests.items() if app in kept}
    facts = [
        ("uid", "Process user id", os.getuid() if hasattr(os, "getuid") else "unknown"),
        ("capabilities", "Effective capabilities", _cap_eff()),
        ("read_only_root", "Read-only root filesystem", _read_only_root()),
        ("key_source", "Secret key from", "environment" if state.settings.secret_key else "file"),
        ("request", "This request arrived over", arrived),
        ("public_address", "Public address", await public_address(state)),
        ("trusted_proxies", "Trusted proxies set", bool(state.settings.trusted_proxies)),
        ("sso", "Single sign-on configured", await state.people.sso() is not None),
        ("totp", "Break-glass authenticator enrolled", bool(user and user.totp_enc)),
        ("chain", "Audit chain", chain),
        ("keep_source", "Audit retention set in", keep_source),
        ("last_backup", "Last backup", _said(backups) or "none recorded"),
        ("backup_recent", "Backup in the last 7 days", _within(backups, 7, kept)),
        ("last_restore_test", "Last restore test", _said(tests) or "none recorded"),
        ("restore_test_recent", "Restore test in the last 12 months", _within(tests, 365, kept)),
    ]
    return [{"id": i, "title": title, "value": value} for i, title, value in facts]


@router.get("/api/hub/compliance")
async def read_compliance(request: Request) -> dict[str, Any]:
    # A Viewer sees only the mail accounts they may use, as /api/hub/accounts shows them.
    return await _facts(
        request, _arrived(request), await request.app.state.accounts.usable(request)
    )


async def _access(state: Any) -> dict[str, Any]:
    """For the Compliance app's scan only (G0 H3, H4, H6, H7, H14): who holds what, the service
    tokens (never their secrets), who with a grant was not seen in 90 days, and whether security
    events have a channel beyond the bell."""
    people = state.people
    grants = await people.grants()
    users = [u for u in await people.users() if u["kind"] != "removed"]  # current people only
    since = datetime.now(UTC) - timedelta(days=90)

    def granted(user: dict) -> bool:
        return user["kind"] == "break_glass" or any(
            (g["subject_kind"], g["subject"]) == ("user", user["id"])
            or (g["subject_kind"] == "group" and g["subject"] in user["groups"])
            for g in grants
        )

    unseen = [
        u
        for u in users
        if granted(u)
        and (u["last_seen_at"] is None or datetime.fromisoformat(u["last_seen_at"]) < since)
    ]
    return {
        "grants": grants,
        "people": users,
        "tokens": await people.tokens(),
        "not_seen_90_days": [u["id"] for u in unseen],
        "default_channel_set": await state.notifier.channels.default_id() != BUILTIN,
    }


async def _facts(request: Request, arrived: str, accounts: list) -> dict[str, Any]:
    """Facts only: each setting's value now and what on requires."""
    state = request.app.state
    people = state.people
    value = await people.compliance()
    on = value["on"]
    limits = await people.timeouts()
    days, keep_source = await keep_setting(state.settings, state.sessionmaker)
    settings = [
        ("totp", "Break-glass authenticator", "required" if on else "optional",
         "Required: an account without one enrols at its next sign-in"),
        ("idle_timeout", "Idle timeout in minutes", limits["idle_minutes"],
         f"{STRICT['idle_minutes']} minutes or less"),
        ("session_length", "Session length in hours", limits["absolute_hours"],
         f"{STRICT['absolute_hours']} hours or less"),
        ("token_days", "Longest service token in days", STRICT_TOKEN_DAYS if on else MAX_TOKEN_DAYS,
         f"{STRICT_TOKEN_DAYS} days or less; longer ones are cut to {STRICT_TOKEN_DAYS} days"),
        ("audit_retention", "Audit retention in days (0: for ever)", days,
         "For ever, or at least 400 days and the longest open audit period"),
        ("audit_stream", "Audit events to the hub's output", on,
         "Every event is also a JSON line on stdout, and the chain head every hour"),
        ("chain_watch", "Daily audit chain check", on,
         "A break raises a danger notice and a channel message"),
        ("security_events", "Security events to the default channel", on,
         ("Break-glass sign-ins, lockouts, chain breaks, switch changes, Admin tokens and "
          "retention changes")),
        ("https", "Require HTTPS", on,
         "Sign-in and sessions only over HTTPS (here or at a trusted proxy) or on this machine"),
        ("plain_connections", "Plain connections", "refused" if on else "allowed",
         ("New mail accounts without encryption and clusters that skip certificate checks are "
          "refused; old ones are listed")),
        ("secret_key", "Secret key from", "environment" if state.settings.secret_key else "file",
         "The environment (OMNIKRUX_SECRET_KEY), from a secret store"),
    ]  # fmt: skip
    return value | {
        "settings": [
            {"id": i, "title": title, "value": v, "on_requires": needs}
            for i, title, v, needs in settings
        ],
        "checks": await _checks(request, arrived, keep_source),
        "plain_connections": await plain_connections(state, accounts),
    }


# Turning on (the Compliance app) and off (an admin)


class OnIn(BaseModel):
    scan_id: str = Field(min_length=1, max_length=100)
    open_blockers: int = Field(ge=0)


async def _scanner(request: Request) -> Identity | None:
    """The person the Compliance app acts for, from the identity header the hub sent it. The hub
    opens the sealed `ref` in it: the app can name only someone whose session or token it was
    handed, while that still lives."""
    if caller(request) != "compliance":
        raise _fail(403, "not_your_app", "Only the Compliance app asks this.")
    try:
        ref = Identity.decode(request.headers.get(PERSON, "")).ref
    except (ValueError, TypeError, KeyError):
        ref = None
    who = ref and await request.app.state.people.by_ref(ref)
    return None if not who or who.kind == "token" else who


@internal.get("/compliance")
async def internal_compliance(request: Request) -> dict[str, Any]:
    """Any app may read the switch (settings 13 to 15 are theirs). The Compliance app gets the
    facts its scan checks: for a person with Viewer on OmniKrux (only the mail accounts they may
    use, as the public read), or alone for its daily re-scan (every account)."""
    state = request.app.state
    if caller(request) != "compliance":
        return {"on": await state.people.strict()}
    accounts = await state.accounts.store.list()
    if PERSON in request.headers:
        who = await _scanner(request)
        if not can(who, HUB_APP, "viewer"):
            raise _fail(403, "forbidden", "Reading compliance facts takes Viewer on OmniKrux.")
        person = await state.people.person_of(who)
        accounts = [a for a in accounts if person is not None and a.usable_by(person)]
    facts = await _facts(request, "the internal port", accounts)
    return facts | {"access": await _access(state), "directory": await state.sso_directory.facts()}


@internal.get("/compliance/access")
async def internal_access(request: Request) -> dict[str, Any]:
    """For the Compliance Access area only: every user, service token and grant, and the whole
    directory read. Never a secret: tokens come as their public rows."""
    if caller(request) != "compliance":
        raise _fail(403, "not_your_app", "Only the Compliance app asks this.")
    people = request.app.state.people
    users = await people.users(created=True)
    # A removed person stays (kind "removed"), so one who still reaches a cluster or a cloud is a
    # leaver. An email shared by two rows matches nobody, so a removed row keeps its email only
    # when no current person has it and it is the newest removed row with it.
    current = {(u["email"] or "").casefold() for u in users if u["kind"] != "removed"}
    newest: dict[str, dict] = {}
    for u in users:
        mail = (u["email"] or "").casefold()
        old = newest.get(mail)
        if u["kind"] == "removed" and mail and mail not in current:
            newest[mail] = u if old is None or u["created_at"] > old["created_at"] else old
    users = [
        u | {"email": None}
        if u["kind"] == "removed" and newest.get((u["email"] or "").casefold()) is not u
        else u
        for u in users
    ]
    return {
        "users": users,
        "grants": await people.grants(),
        "tokens": await people.tokens(),
        "directory": await request.app.state.sso_directory.everyone(),
    }


@internal.get("/secops/people")
async def internal_people(request: Request) -> dict[str, Any]:
    """For the Security app's identity checks: who is in OmniKrux and what they may do. Never a
    hash, a TOTP secret or a token value; `last_used_at` is null where the hub doesn't record it."""
    if caller(request) != "secops":
        raise _fail(403, "not_your_app", "Only the Security app asks this.")
    people = request.app.state.people
    keys = ("id", "kind", "email", "name", "totp", "created_at", "last_seen_at")
    users = await people.users(created=True)
    now = datetime.now(UTC).isoformat()
    # a grant to a group reaches each member, so one row per person
    who = {u["id"]: u for u in users}
    grants = [
        {"user_id": u, "app": g["app"], "role": g["role"], "scope": g["scope"]}
        for g in await people.grants()
        for u in (
            [g["subject"]]
            if g["subject_kind"] == "user"
            else [i for i, p in who.items() if g["subject"] in p["groups"]]
        )
        if u in who
    ]
    return {
        "users": [{k: u[k] for k in keys} for u in users],
        "grants": grants,
        "tokens": [
            {k: t[k] for k in ("id", "name", "created_at", "last_used_at")}
            | {"apps": sorted({g["app"] for g in t["grants"]})}
            for t in await people.tokens()
            if t["revoked_at"] is None
            and (t["expires_at"] or "9") > now  # an expired token is dead
        ],
    }


class HoldIn(BaseModel):
    start: date | None  # the earliest open audit period's first day; none: no period is open


@internal.post("/compliance/audit-hold")
async def audit_hold(body: HoldIn, request: Request) -> dict[str, bool]:
    """Retention never goes under an open audit period (`audit.api.keep_floor`)."""
    if caller(request) != "compliance":
        raise _fail(403, "not_your_app", "Only the Compliance app sets this.")
    async with request.app.state.sessionmaker() as session:
        if body.start is None:
            row = await session.get(HubSetting, AUDIT_HOLD_KEY)
            if row:
                await session.delete(row)
        else:
            await session.merge(HubSetting(key=AUDIT_HOLD_KEY, value=body.start.isoformat()))
        await session.commit()
    return {"ok": True}


AUDIT_PAGE = 1000


@internal.get("/compliance/audit")
async def period_audit(
    request: Request, start: date, end: date, after: str | None = None
) -> dict[str, Any]:
    """One page of the records started from `start` to `end`, for the Compliance app's export:
    for a person with Auditor on OmniKrux, as GET /api/audit/export asks. The first page carries
    the chain check and records the export; `next` asks for the page after."""
    who = await _scanner(request)
    if not can(who, HUB_APP, "auditor"):
        raise _fail(403, "forbidden", "Exporting the audit trail takes Auditor on OmniKrux.")
    try:
        cursor = None
        if after is not None:
            stamp, _, last = after.rpartition(",")
            cursor = (datetime.fromisoformat(stamp), int(last))
            if not 0 <= cursor[1] < 2**63:  # SQLite holds 64-bit ids only
                raise ValueError(last)
        since = datetime.combine(start, time(), UTC)
        until = datetime.combine(end + timedelta(days=1), time(), UTC)
    except (ValueError, OverflowError):
        raise _fail(422, "bad_range", "That range can't be read.") from None
    audit = request.app.state.audit
    head: dict[str, Any] = {}
    if after is None:
        request.scope[SCOPE_KEY] = who  # the record names the person behind the export
        try:
            record = await audit.begin_app(
                AppAuditEntry(
                    actor=who.actor,
                    app="hub",
                    action="audit_export",
                    kind="Audit trail",
                    name=f"{start} to {end}",
                    details={"start": str(start), "end": str(end), "format": "compliance"},
                )
            )
        except AuditUnavailable as exc:
            raise _fail(503, "audit_unavailable", no_audit_message(exc)) from None
        status = await audit.check()
        head["chain"] = status.model_dump(mode="json", exclude={"good_through"}) | {
            "range_intact": await audit.range_intact(status, since, until)
        }
        await audit.finish(record, "succeeded", "Read by the Compliance app for its export.")
    records: list[dict[str, Any]] = []
    async for values in audit.export(since, until, cursor):
        records.append(values)
        if len(records) == AUDIT_PAGE:
            break
    more = len(records) == AUDIT_PAGE
    next_page = f"{records[-1]['started_at']},{records[-1]['id']}" if more else None
    return head | {"records": records, "next": next_page}


# The audit actions that change a cluster or a cloud environment (G6b, OPS-17), through the action
# pipeline or Cloud's plans. UNGATED ones get into a pod or a node past it: listed, not judged.
KUBE_CHANGES = ("create", "edit", "scale", "restart", "rollback", "delete", "evict", "cordon",
                "uncordon", "drain", "suspend", "resume", "run_now")  # fmt: skip
CHANGES = or_(
    and_(AuditRecord.app == "kubernetes", AuditRecord.action.in_(KUBE_CHANGES)),
    AuditRecord.action.in_(("infra_apply", "infra_protect")),
)
SHELLS = ("debug_container", "shell", "node_shell")
UNGATED = and_(AuditRecord.app == "kubernetes", AuditRecord.action.in_(SHELLS))
# A page ends at whichever comes first, so each answer stays well under the relay's 1.5 MB.
CHANGES_PAGE = 1000
CHANGES_PAGE_BYTES = 1_000_000


def _change(record: dict[str, Any], kinds: dict[str, str]) -> dict[str, Any]:
    def kind(actor: str) -> str:
        known = {SYSTEM_ACTOR: "system", LOCAL_ACTOR: "local"}
        return kinds.get(actor) or known.get(actor, "unknown")

    details = json.loads(record["details"] or "{}")
    actor, approver = record["actor"], details.get("approved_by")
    return {
        "id": record["id"],
        "at": record["started_at"],
        "app": record["app"],
        "action": record["action"],
        "cluster_id": record["cluster_id"],
        "cluster": record["cluster_name"],
        "namespace": record["namespace"],
        "kind": record["kind"],
        "name": record["name"],
        "outcome": record["outcome"],
        "actor": actor,
        "actor_kind": kind(actor),
        "approver": approver,
        # "approval" is set only on a break-glass change made without a second person
        "break_glass": "approval" in details
        or details.get("approver_sign_in") == "break_glass"
        or "break_glass" in (kind(actor), approver and kind(approver)),
        "plan": details.get("plan"),
        "request": details.get("request"),
        "protected": details.get("protected"),
    }


@internal.get("/compliance/changes")
async def period_changes(
    request: Request, start: date, end: date, after: str | None = None
) -> dict[str, Any]:
    """For the Compliance app's change checks and export only: one page of the changes to a
    cluster or a cloud environment started from `start` to `end`, and of the shells and debug
    containers (`sessions`, listed apart), oldest first, with who made it, who approved it and
    whether break-glass was used; `next` asks for the page after. Never the diff or the
    reasons. For a person (the export), only with Auditor on OmniKrux, as the audit records.
    `truncated` says a page follows, for an app that reads only the first."""
    if caller(request) != "compliance":
        raise _fail(403, "not_your_app", "Only the Compliance app asks this.")
    if PERSON in request.headers and not can(await _scanner(request), HUB_APP, "auditor"):
        raise _fail(403, "forbidden", "Reading the change log takes Auditor on OmniKrux.")
    try:
        cursor = None
        if after is not None:
            stamp, _, last = after.rpartition(",")
            cursor = (datetime.fromisoformat(stamp), int(last))
            if not 0 <= cursor[1] < 2**63:  # SQLite holds 64-bit ids only
                raise ValueError(last)
        since = datetime.combine(start, time(), UTC)
        until = datetime.combine(end + timedelta(days=1), time(), UTC)
    except (ValueError, OverflowError):
        raise _fail(422, "bad_range", "That range can't be read.") from None
    kinds = await request.app.state.people.actors()
    page: dict[str, list[dict[str, Any]]] = {"changes": [], "sessions": []}
    read_at, size, count, last, more = datetime.now(UTC).isoformat(), 0, 0, None, False
    audit = request.app.state.audit
    async for record in audit.export(since, until, cursor, where=or_(CHANGES, UNGATED)):
        if count == CHANGES_PAGE or size >= CHANGES_PAGE_BYTES:
            more = True
            break
        row = _change(record, kinds)
        shell = record["app"] == "kubernetes" and record["action"] in SHELLS
        page["sessions" if shell else "changes"].append(row)
        size, count, last = size + len(json.dumps(row)), count + 1, record
    next_page = f"{last['started_at']},{last['id']}" if more and last else None
    return {"read_at": read_at, **page, "next": next_page, "truncated": more}


@internal.post("/compliance/on")
async def turn_on(body: OnIn, request: Request) -> dict[str, bool]:
    state = request.app.state
    people = state.people
    who = await _scanner(request)
    if body.open_blockers:
        raise _fail(409, "open_blockers", "The scan still has open blockers. Fix them first.")
    if who is None or not can(who, HUB_APP, "admin"):
        raise _fail(403, "forbidden", "Turning compliance mode on takes Admin on OmniKrux.")
    if not (await public_address(state)).startswith("https://"):
        # On, sign-in needs HTTPS: over plain HTTP nobody could sign in again to turn it off.
        raise _fail(
            409,
            "https_needed",
            "Compliance mode needs HTTPS: save an https:// public address in Settings, served "
            "here or by a trusted proxy, before turning it on.",
        )
    async with people.switching:
        return await _turn_on(request, body, who)


async def _turn_on(request: Request, body: OnIn, who: Identity) -> dict[str, bool]:
    state = request.app.state
    people = state.people
    if await people.strict():
        raise _fail(409, "already_on", "Compliance mode is already on.")
    request.scope[SCOPE_KEY] = who  # the record names the admin behind the scan
    now = datetime.now(UTC)
    cap = now + timedelta(days=STRICT_TOKEN_DAYS)
    longer = [
        t["name"]
        for t in await people.tokens()
        if not t["revoked_at"] and datetime.fromisoformat(t["expires_at"]) > cap
    ]
    value = {
        "on": True,
        "scan_id": body.scan_id,
        "changed_at": now.isoformat(),
        "changed_by": who.actor,
        "reason": None,
    }
    details = {"scan_id": body.scan_id, "tokens_capped": longer}
    state.audit.stream = True  # the record of turning on is the first one streamed
    try:
        async with audited_change(request, "compliance_on", "Setting", NAME, details):
            await people.save_compliance(value, cap_tokens_at=cap)
    finally:  # the switch may be saved even if its record failed to finish
        state.audit.stream = on = await people.strict()
        if on:
            await security_event(state, f"Compliance mode is on (scan {body.scan_id})")
            await strict_notices(state)
    return {"on": True}


class OffIn(BaseModel):
    confirm: str = Field(max_length=40)
    reason: str = Field(max_length=500)


@router.post("/api/hub/compliance/off")
async def turn_off(body: OffIn, request: Request) -> dict[str, bool]:
    state = request.app.state
    who = require(request, HUB_APP, "admin")
    if who.kind == "token":
        raise _fail(403, "forbidden", "A person turns compliance mode off, not a service token.")
    if body.confirm.strip().lower() != CONFIRM:
        raise _fail(422, "not_confirmed", f"Type {CONFIRM} to confirm.")
    reason = body.reason.strip()
    if not reason:
        raise _fail(422, "no_reason", "Say why compliance mode is turned off.")
    async with state.people.switching:
        return await _turn_off(request, who, reason)


async def _turn_off(request: Request, who: Identity, reason: str) -> dict[str, bool]:
    state = request.app.state
    if not await state.people.strict():
        raise _fail(409, "already_off", "Compliance mode is already off.")
    value = {
        "on": False,
        "scan_id": None,
        "changed_at": datetime.now(UTC).isoformat(),
        "changed_by": who.actor,
        "reason": reason,
    }
    try:
        async with audited_change(request, "compliance_off", "Setting", NAME, {"reason": reason}):
            await state.people.save_compliance(value)
    finally:  # the switch may be saved even if its record failed to finish
        state.audit.stream = on = await state.people.strict()
        if not on:
            title = f"Compliance mode was turned off by {who.actor}"
            await security_event(state, title, always=True)
    return {"on": False}


# Settings 7 and 8: the chain head every hour, the whole chain every day


async def watch_once(state: Any, *, full: bool) -> None:
    if not await state.people.strict():
        return
    print(json.dumps({"chain_head": await state.audit.head()}), flush=True)
    if full:
        status = await state.audit.check()
        if not status.intact:
            title = f"The audit chain is broken at record {status.broken_id}"
            await security_event(state, title, level="danger")


async def watch(state: Any) -> None:
    tick = 0
    while True:
        await asyncio.sleep(WATCH_SECONDS)
        try:
            await watch_once(state, full=tick % FULL_CHECK_EVERY == 0)
        except Exception as exc:  # noqa: BLE001 (the watch keeps going)
            log.warning("The compliance watch failed (%s)", type(exc).__name__)
        tick += 1
