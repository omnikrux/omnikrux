"""Every route under /api/assistant (phase 2a: providers, usage, consent, settings).

Anyone with a grant on the Assistant reads the providers they may use and can add a personal one
(unless an admin turned personal keys off). Admins add and change team providers, set who may use
them, the cap, the data they may receive and the consent.

GET    /providers                     the providers this person may use, no key (last four only)
POST   /providers                     add one {kind, name, base_url, scope, key?, ...}; it is probed
PATCH  /providers/{id}                change fields (a new key replaces the old)
DELETE /providers/{id}
POST   /providers/{id}/check          probe again
GET    /providers/{id}/loaded         Ollama: a sentence per loaded model whose context is off
PUT    /providers/{id}/models/{model}/override {tools?, context?}   a person's own word
PUT    /providers/{id}/models/{model}/price {price_in, price_out}   USD per million tokens
PUT    /providers/{id}/consent {given}   admin: Email and Calendar contents may go to it
GET    /usage                         this person's month
GET    /usage/all                     admin: everyone's month
GET, PUT /settings                    admin: {personal_keys, team_instructions, retention_days}
GET, PUT /me                          this person's own instructions

Every change writes its audit record first; no audit, no change (503). A key is never in an
answer, an audit record or a log line."""

import asyncio
import logging
import re
import uuid
from typing import Annotated, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import func, select

from omnikrux.assistant import chatgpt, consent, usage
from omnikrux.assistant.egress import EgressRefused, reach, split_url
from omnikrux.assistant.models import (
    Conversation,
    Provider,
    ProviderModel,
    Setting,
    Usage,
    new_id,
    now,
)
from omnikrux.assistant.probe import KINDS, PROBE_SECONDS, loaded_notes, probe
from omnikrux.audit.store import Action, AppAuditEntry, AuditUnavailable, actor_of, no_audit_message
from omnikrux.security.identity import SATISFIES, Identity, can, identity_of, require
from omnikrux.stamp import check, guard, stamp
from omnikrux.web_security import is_cross_origin

log = logging.getLogger(__name__)


def fail(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status, {"code": code, "message": message})


async def refuse_cross_origin(request: Request) -> None:
    if is_cross_origin(request):
        raise fail(403, "cross_origin", "Cross-origin request refused")


async def signed_in(request: Request) -> Identity:
    me = require(request, "assistant", "viewer")
    # A personal token is for MCP, where its switches hold; the rest is the person's own window.
    if me.kind == "token" and request.url.path != "/api/assistant/mcp":
        raise fail(
            403, "person_only", "A personal token reaches the OmniKrux assistant through MCP only."
        )
    return me


router = APIRouter(
    prefix="/api/assistant", dependencies=[Depends(refuse_cross_origin), Depends(signed_in)]
)


async def one_writer(request: Request):
    async with request.app.state.writing:
        yield


WRITE = [Depends(one_writer)]


def admin(request: Request) -> Identity:
    return require(request, "assistant", "admin")


def audit_name(p: Provider) -> str:
    """The audit record names a ChatGPT sign-in by its kind: its row name holds the account email."""
    return "ChatGPT plan" if p.kind == "chatgpt" else p.name


async def audited(request: Request, action: Action, kind: str, name: str, details: dict, work):
    """Write "started", do `work`, finish the record; 503 and nothing done when it can't be
    written."""
    state = request.app.state
    entry = AppAuditEntry(actor_of(request), "assistant", action, kind, name, details)
    try:
        record = await state.audit.begin_app(entry)
    except AuditUnavailable as exc:
        raise fail(503, "audit_unavailable", no_audit_message(exc)) from None
    try:
        result = await work()
    except Exception:
        await state.audit.finish(record, "failed", "The change could not be saved.")
        raise
    await state.audit.finish(record, "succeeded")
    return result


# --- who sees what -------------------------------------------------------------------------


def is_admin(request: Request) -> bool:
    return can(identity_of(request), "assistant", "admin")


def visible(request: Request, p: Provider) -> bool:
    me = identity_of(request)
    if p.scope == "personal":
        return me is not None and p.owner == me.person
    if is_admin(request) or p.roles is None:
        return True
    return me is not None and any(
        r in SATISFIES[g.role] for g in me.grants if g.app == "assistant" for r in p.roles
    )


def mine_or_admin(request: Request, p: Provider) -> bool:
    me = identity_of(request)
    if p.scope == "personal":
        return me is not None and p.owner == me.person
    return is_admin(request)


async def provider_of(request: Request, session, provider_id: str, *, change: bool) -> Provider:
    p = await session.get(Provider, provider_id)
    # A provider this person can't see is a missing one, not a forbidden one.
    if p is None or not visible(request, p):
        raise fail(404, "not_found", "No such provider.")
    if change and not mine_or_admin(request, p):
        raise fail(403, "admin_needed", "Only an admin changes a team provider.")
    return p


async def personal_keys_on(session) -> bool:
    row = await session.get(Setting, "personal_keys")
    return True if row is None else bool(row.value.get("on", True))


def out(p: Provider, found: list[ProviderModel], standing: dict | None = None) -> dict:
    return {
        "id": p.id, "kind": p.kind, "name": p.name, "base_url": p.base_url, "scope": p.scope,
        "owner": p.owner, "roles": p.roles, "has_key": p.key_enc is not None,
        "key_last4": p.key_last4, "local": p.local, "on_network": p.on_network,
        "reach": reach(p.base_url, p.on_network),  # machine, network or remote, from the address
        "data_allow": p.data_allow,
        "mail_consent": (
            None if p.mail_consent_at is None
            else {"by": p.mail_consent_by, "at": p.mail_consent_at.isoformat() + "Z"}
        ),
        "cap_tokens": p.cap_tokens, "cap_per": p.cap_per, "enabled": p.enabled,
        "checked_at": p.checked_at and p.checked_at.isoformat() + "Z",
        "check_error": p.check_error,
        "models": [
            {
                "id": m.model_id, "tools": m.override_tools or m.tools,
                "context": m.override_context or m.context, "found_tools": m.tools,
                "found_context": m.context, "pictures": m.pictures,
                "overridden": bool(m.override_tools or m.override_context),
                "price_in": m.price_in, "price_out": m.price_out,
            }
            for m in found
        ],
        "usage": standing,
    }  # fmt: skip


async def models_of(session, provider_id: str) -> list[ProviderModel]:
    rows = await session.execute(
        select(ProviderModel).where(ProviderModel.provider_id == provider_id)
    )
    return sorted(rows.scalars(), key=lambda m: m.model_id)


def fingerprint(p: Provider) -> tuple:
    """What a probe depends on: a result for other values is thrown away."""
    # a ChatGPT row's key_enc changes at every token refresh, which must not stale a good check
    return (p.kind, p.base_url, None if p.kind == "chatgpt" else p.key_enc, p.on_network)


async def probed(request: Request, p: Provider, key: str | None = None) -> tuple[tuple, list | str]:
    """Probe with no session and outside the write lock (it can take a minute): what was
    probed, and the models found or the sentence for `check_error`."""
    state, seen = request.app.state, fingerprint(p)
    try:
        if key is not None:
            pass
        elif p.kind == "chatgpt":
            key = await chatgpt.access_token(state, p.id)
        elif p.key_enc:
            key = state.box.decrypt(p.key_enc).decode()
        async with asyncio.timeout(PROBE_SECONDS):
            return seen, await probe(state.egress, p.kind, p.base_url, key, p.on_network)
    except (EgressRefused, chatgpt.ProviderDown) as exc:
        return seen, str(exc.args[0])
    except TimeoutError:
        return seen, "The provider took too long to answer."


async def store_probe(session, p: Provider, result: tuple[tuple, list | str]) -> None:
    """Keep what the probe found, unless the provider changed meanwhile (the caller commits)."""
    seen, found = result
    if fingerprint(p) != seen:
        return
    p.checked_at, p.check_error = now(), found if isinstance(found, str) else None
    if isinstance(found, str):
        return
    old = {m.model_id: m for m in await models_of(session, p.id)}
    # shortcut: a model gone from the list takes its typed price with it; keep priced rows
    # if people often have to type a price again.
    for m in old.values():
        if m.model_id not in {f.id for f in found}:
            await session.delete(m)
    for f in found:
        row = old.get(f.id)
        if row is None:
            session.add(
                ProviderModel(
                    provider_id=p.id,
                    model_id=f.id,
                    tools=f.tools,
                    context=f.context,
                    pictures=f.pictures,
                )
            )
        else:
            row.tools, row.context, row.pictures = f.tools, f.context, f.pictures


async def probe_and_store(request: Request, provider_id: str) -> dict:
    """Probe outside the lock, then store under it; the answer is the provider as stored."""
    state = request.app.state
    async with state.sessionmaker() as session:
        p = await provider_of(request, session, provider_id, change=False)
    result = await probed(request, p)
    async with state.writing, state.sessionmaker() as session:
        p = await provider_of(request, session, provider_id, change=False)
        await store_probe(session, p, result)
        await session.commit()
        return out(p, await models_of(session, p.id))


def checked_base(url: str) -> str:
    try:
        split_url(url)
    except EgressRefused as exc:
        raise fail(422, "bad_address", str(exc.args[0])) from None
    return url.strip().rstrip("/")


def last4(key: str) -> str:
    return key[-4:] if len(key) >= 12 else ""


Name = Annotated[str, Field(min_length=1, max_length=100)]
Apps = Literal[
    "hub", "kubernetes", "monitoring", "email", "calendar", "infra", "secops", "compliance"
]
Kind = Literal["openai_compatible", "anthropic", "ollama", "lmstudio", "llamacpp"]
assert set(KINDS) == set(Kind.__args__)
Roles = Annotated[
    list[Literal["admin", "operator", "viewer", "auditor", "member"]], Field(max_length=5)
]


KEY_OK = re.compile(r"[\x21-\x7e]+")


def clean_key(key: SecretStr | None) -> str | None:
    """The key without stray whitespace; a header can't carry anything but printable ASCII."""
    if key is None:
        return None
    secret = key.get_secret_value().strip()
    if not KEY_OK.fullmatch(secret):
        raise fail(422, "bad_key", "The key has characters a key can't have.")
    return secret


class ProviderIn(BaseModel):
    kind: Kind
    name: Name
    base_url: Annotated[str, Field(min_length=1, max_length=500)]
    scope: Literal["team", "personal"] = "personal"
    key: SecretStr | None = Field(default=None, max_length=500)
    roles: Roles | None = None
    local: bool = False
    on_network: bool = False
    data_allow: list[Apps] | None = Field(default=None, max_length=20)
    cap_tokens: int | None = Field(default=None, ge=1, le=10**12)
    cap_per: Literal["everyone", "person"] = "everyone"


class ProviderPatch(BaseModel):
    name: Name | None = None
    base_url: Annotated[str, Field(min_length=1, max_length=500)] | None = None
    key: SecretStr | None = Field(default=None, max_length=500)
    roles: Roles | None = None
    local: bool | None = None
    on_network: bool | None = None
    data_allow: list[Apps] | None = Field(default=None, max_length=20)
    cap_tokens: int | None = Field(default=None, ge=1, le=10**12)
    clear_cap: bool = False
    cap_per: Literal["everyone", "person"] | None = None
    enabled: bool | None = None


def checked_allow(allow: list[str] | None) -> list[str]:
    if allow is None:
        return list(consent.DEFAULT_ALLOW)
    # Email and Calendar are added only by the consent route, with a name and a time on it.
    return [a for a in dict.fromkeys(allow) if a not in consent.SENSITIVE]


@router.get("/status")
async def status(request: Request):
    """Whether this person has at least one enabled provider to use (the shell's Ask button)."""
    async with request.app.state.sessionmaker() as session:
        rows = (await session.execute(select(Provider).where(Provider.enabled))).scalars()
        return {"configured": any(visible(request, p) for p in rows)}


@router.get("/providers")
async def list_providers(request: Request):
    state, month = request.app.state, usage.month_of(request.app.state.clock())
    me = identity_of(request)
    async with state.sessionmaker() as session:
        rows = (await session.execute(select(Provider))).scalars()
        shown = sorted((p for p in rows if visible(request, p)), key=lambda p: (p.scope, p.name))
        return {
            "personal_keys": await personal_keys_on(session),
            "providers": [
                out(p, await models_of(session, p.id),
                    await usage.standing(session, p, me.person, month))
                for p in shown
            ],
        }  # fmt: skip


@router.post("/providers", status_code=201)
async def add_provider(body: ProviderIn, request: Request):
    team = body.scope == "team"
    if team or body.local or body.on_network:  # network reach is the admin's word, never a member's
        admin(request)
    me = identity_of(request)
    state = request.app.state
    p = Provider(
        id=new_id(), kind=body.kind, name=body.name.strip(), base_url=checked_base(body.base_url),
        scope=body.scope, owner=None if team else me.person, roles=body.roles if team else None,
        local=body.local, on_network=body.on_network, data_allow=checked_allow(body.data_allow),
        cap_tokens=body.cap_tokens if team else None, cap_per=body.cap_per, enabled=True,
        created_by=me.actor,
    )  # fmt: skip
    if (secret := clean_key(body.key)) is not None:
        p.key_enc, p.key_last4 = state.box.encrypt(secret.encode()), last4(secret)
    details = {"kind": p.kind, "scope": p.scope, "base_url": p.base_url,
               "key": "set" if p.key_enc else "none", "local": p.local,
               "on_network": p.on_network}  # fmt: skip
    if not team:  # asked before the probe too, so a refused add never reaches the provider
        async with state.sessionmaker() as session:
            if not await personal_keys_on(session):
                raise fail(403, "personal_keys_off", "An admin turned personal keys off.")
    result = await probed(request, p)
    async with state.writing, state.sessionmaker() as session:
        if not team and not await personal_keys_on(session):
            raise fail(403, "personal_keys_off", "An admin turned personal keys off.")

        async def work():
            session.add(p)
            await store_probe(session, p, result)
            await session.commit()

        await audited(request, "assistant_provider_add", "provider", audit_name(p), details, work)
        return out(p, await models_of(session, p.id))


@router.patch("/providers/{provider_id}")
async def change_provider(provider_id: str, body: ProviderPatch, request: Request):
    state, given = request.app.state, body.model_dump(exclude_unset=True)
    async with state.writing, state.sessionmaker() as session:
        p = await provider_of(request, session, provider_id, change=True)
        # Network reach, who may use it and the cap are the admin's, on a personal provider too.
        if set(given) & {"roles", "local", "on_network", "cap_tokens", "cap_per", "clear_cap"}:
            admin(request)
        if p.kind == "chatgpt" and set(given) & {"key", "base_url", "roles", "local", "on_network"}:
            raise fail(422, "chatgpt_fixed", "A ChatGPT sign-in has no key or address to change.")
        secret = clean_key(body.key)
        new_base = checked_base(body.base_url) if body.base_url is not None else p.base_url
        moved = urlsplit(new_base).netloc.lower() != urlsplit(p.base_url).netloc.lower()
        if moved and secret is None and p.key_enc is not None:
            raise fail(422, "key_again", "Enter the key again for the new address.")
        rebase = moved or "base_url" in given or "on_network" in given or secret is not None
        details = {"fields": sorted(k for k in given if k != "key"),
                   "key": "changed" if secret is not None else "same",
                   "from": p.base_url, "to": new_base}  # fmt: skip

        async def work():
            if body.name is not None:
                p.name = body.name.strip()
            if moved:  # consent and "local" were for the old host
                p.local = False
                p.data_allow = [a for a in p.data_allow if a not in consent.SENSITIVE]
                p.mail_consent_by = p.mail_consent_at = None
            p.base_url = new_base
            if secret is not None:
                p.key_enc, p.key_last4 = state.box.encrypt(secret.encode()), last4(secret)
            for field in ("roles", "local", "on_network", "cap_per", "enabled"):
                if field in given and (field == "roles" or given[field] is not None):
                    setattr(p, field, given[field])
            if "data_allow" in given:
                keep = [a for a in p.data_allow if a in consent.SENSITIVE]
                p.data_allow = keep + checked_allow(given["data_allow"] or [])
            if body.clear_cap:
                p.cap_tokens = None
            elif body.cap_tokens is not None:
                p.cap_tokens = body.cap_tokens
            await session.commit()

        await audited(
            request, "assistant_provider_change", "provider", audit_name(p), details, work
        )
        if not rebase:
            return out(p, await models_of(session, p.id))
    return await probe_and_store(request, provider_id)


@router.delete("/providers/{provider_id}", status_code=204, dependencies=WRITE)
async def remove_provider(provider_id: str, request: Request):
    async with request.app.state.sessionmaker() as session:
        p = await provider_of(request, session, provider_id, change=True)
        if p.kind == "chatgpt":  # best effort, short: the row goes either way
            try:
                await chatgpt.revoke(
                    request.app.state, chatgpt.unseal(request.app.state, p.key_enc)
                )
            except chatgpt.ProviderDown:
                pass

        async def work():
            for m in await models_of(session, p.id):
                await session.delete(m)
            for u in (
                await session.execute(select(Usage).where(Usage.provider_id == p.id))
            ).scalars():
                await session.delete(u)
            await session.delete(p)
            await session.commit()

        await audited(request, "assistant_provider_remove", "provider", audit_name(p),
                      {"scope": p.scope}, work)  # fmt: skip


@router.post("/providers/{provider_id}/check")
async def check_provider(provider_id: str, request: Request):
    async with request.app.state.sessionmaker() as session:
        await provider_of(request, session, provider_id, change=True)
    return await probe_and_store(request, provider_id)


@router.get("/providers/{provider_id}/loaded")
async def loaded_models(provider_id: str, request: Request):
    """Per model loaded in Ollama right now, a sentence when its context is off (asked live)."""
    state = request.app.state
    async with state.sessionmaker() as session:
        p = await provider_of(request, session, provider_id, change=False)
    if p.kind == "chatgpt":
        return {"notes": {}}
    key = state.box.decrypt(p.key_enc).decode() if p.key_enc else None
    try:
        async with asyncio.timeout(PROBE_SECONDS):
            return {
                "notes": await loaded_notes(state.egress, p.kind, p.base_url, key, p.on_network)
            }
    except TimeoutError:
        return {"notes": {}}


class Override(BaseModel):
    tools: Literal["native", "prompted", "none"] | None = None
    context: int | None = Field(default=None, ge=256, le=10**8)


@router.put("/providers/{provider_id}/models/{model_id:path}/override", dependencies=WRITE)
async def override_model(provider_id: str, model_id: str, body: Override, request: Request):
    async with request.app.state.sessionmaker() as session:
        p = await provider_of(request, session, provider_id, change=True)
        row = await session.get(ProviderModel, (p.id, model_id))
        if row is None:
            raise fail(404, "not_found", "The provider doesn't list that model.")
        row.override_tools, row.override_context = body.tools, body.context
        await session.commit()
        return out(p, await models_of(session, p.id))


class Price(BaseModel):
    """USD per million tokens, typed by a person; null: no price (never counted as free)."""

    price_in: float | None = Field(ge=0, le=10_000)
    price_out: float | None = Field(ge=0, le=10_000)


@router.put("/providers/{provider_id}/models/{model_id:path}/price", dependencies=WRITE)
async def set_price(provider_id: str, model_id: str, body: Price, request: Request):
    """Turns from now on are counted at this price; earlier ones keep theirs."""
    async with request.app.state.sessionmaker() as session:
        p = await provider_of(request, session, provider_id, change=True)
        if p.kind == "chatgpt":
            raise fail(409, "no_price", "A ChatGPT plan has no price per token.")
        row = await session.get(ProviderModel, (p.id, model_id))
        if row is None:
            raise fail(404, "not_found", "The provider doesn't list that model.")

        async def work():
            row.price_in, row.price_out = body.price_in, body.price_out
            await session.commit()

        await audited(request, "assistant_price_change", "provider", audit_name(p),
                      {"model": model_id, **body.model_dump()}, work)  # fmt: skip
        return out(p, await models_of(session, p.id))


class Consent(BaseModel):
    given: bool


@router.put("/providers/{provider_id}/consent", dependencies=WRITE)
async def set_consent(provider_id: str, body: Consent, request: Request):
    me = identity_of(request)  # a personal provider's owner consents; a team one needs an admin
    async with request.app.state.sessionmaker() as session:
        p = await provider_of(request, session, provider_id, change=True)

        async def work():
            rest = [a for a in p.data_allow if a not in consent.SENSITIVE]
            if body.given:
                p.data_allow = [*rest, *consent.SENSITIVE]
                p.mail_consent_by, p.mail_consent_at = me.actor, now()
            else:
                p.data_allow, p.mail_consent_by, p.mail_consent_at = rest, None, None
            await session.commit()

        await audited(request, "assistant_consent_change", "provider", audit_name(p),
                      {"given": body.given}, work)  # fmt: skip
        return out(p, await models_of(session, p.id))


@router.get("/usage")
async def my_usage(request: Request):
    me, state = identity_of(request), request.app.state
    month = usage.month_of(state.clock())
    async with state.sessionmaker() as session:
        rows = (await session.execute(
            select(Usage).where(Usage.person == me.person, Usage.month == month)
        )).scalars()  # fmt: skip
        return {"month": month, "usage": [
            {"provider_id": u.provider_id, "tokens": u.tokens, "estimated": u.estimated,
             "cost_micros": u.cost_micros, "unpriced_tokens": u.unpriced_tokens}
            for u in rows]}  # fmt: skip


@router.get("/usage/all")
async def all_usage(request: Request):
    admin(request)
    state = request.app.state
    month = usage.month_of(state.clock())
    async with state.sessionmaker() as session:
        rows = (
            await session.execute(select(Usage).where(Usage.month == month).limit(5000))
        ).scalars()
        return {"month": month, "usage": [
            {"provider_id": u.provider_id, "person": u.person, "tokens": u.tokens,
             "estimated": u.estimated, "cost_micros": u.cost_micros,
             "unpriced_tokens": u.unpriced_tokens} for u in rows]}  # fmt: skip


TEAM_INSTRUCTIONS = 4000
MY_INSTRUCTIONS = 2000
RETENTION_DAYS = 30


async def setting(session, key: str, default):
    row = await session.get(Setting, key)
    return default if row is None else row.value.get("v", default)


async def put_setting(session, key: str, value) -> None:
    row = await session.get(Setting, key)
    if row is None:
        session.add(Setting(key=key, value={"v": value}))
    else:
        row.value = {"v": value}


async def settings_of(session) -> dict:
    # The settings page asks before a shorter time deletes something; no count, only the age.
    oldest = await session.scalar(select(func.min(Conversation.updated_at)))
    return {
        "oldest_chat": f"{oldest.isoformat()}Z" if oldest else None,
        "personal_keys": await personal_keys_on(session),
        "team_instructions": (team := await setting(session, "team_instructions", "")),
        "version": stamp(team),
        "retention_days": await setting(session, "retention_days", RETENTION_DAYS),
    }


class Settings(BaseModel):
    personal_keys: bool | None = None
    team_instructions: str | None = Field(default=None, max_length=TEAM_INSTRUCTIONS)
    retention_days: int | None = Field(default=None, ge=0, le=365)  # 0: nothing kept
    version: str | None = None  # the team instructions text the form was opened with


@router.get("/settings")
async def get_settings(request: Request):
    admin(request)
    async with request.app.state.sessionmaker() as session:
        return await settings_of(session)


@router.put("/settings", dependencies=WRITE)
async def put_settings(body: Settings, request: Request):
    admin(request)
    given = body.model_dump(exclude_none=True, exclude={"version"})
    async with guard("assistant_settings"), request.app.state.sessionmaker() as session:
        if "team_instructions" in given:  # a text: stamped; the separate values are not
            check(body.version, stamp(await setting(session, "team_instructions", "")))

        async def work():
            for key, value in given.items():
                if key == "personal_keys":
                    row = await session.get(Setting, key)
                    if row is None:
                        session.add(Setting(key=key, value={"on": value}))
                    else:
                        row.value = {"on": value}
                else:
                    await put_setting(session, key, value)
            await session.commit()

        details = {k: (len(v) if k == "team_instructions" else v) for k, v in given.items()}
        await audited(request, "assistant_setting_change", "setting", ",".join(sorted(given)),
                      details, work)  # fmt: skip
        return await settings_of(session)


class Mine(BaseModel):
    instructions: str = Field(max_length=MY_INSTRUCTIONS)


@router.get("/me")
async def my_settings(request: Request):
    async with request.app.state.sessionmaker() as session:
        key = f"instructions:{identity_of(request).person}"
        return {"instructions": await setting(session, key, "")}


@router.put("/me", dependencies=WRITE)
async def put_my_settings(body: Mine, request: Request):
    """A person's own instructions: their own words for their own turns, so no audit record."""
    async with request.app.state.sessionmaker() as session:
        await put_setting(session, f"instructions:{identity_of(request).person}", body.instructions)
        await session.commit()
        return {"instructions": body.instructions}


# --- sign in with ChatGPT (X164) -----------------------------------------------------------


class ChatGPTStart(BaseModel):
    provider_id: str | None = None  # "Sign in again" on this row


class ChatGPTFinish(BaseModel):
    """What OpenAI sent the browser back with; the window takes it out of the address bar."""

    code: str | None = Field(default=None, max_length=2000)
    state: str = Field(max_length=2000)
    client_id: str | None = Field(default=None, max_length=200)
    error: str | None = Field(default=None, max_length=200)


def loopback_host(request: Request) -> tuple[str, int]:
    """(host, port) the person's browser used, only when it is this computer; else 403."""
    try:
        parts = urlsplit("//" + request.headers.get("host", ""))
        host, port = parts.hostname, parts.port or 80
    except ValueError:
        host = port = None
    if host not in chatgpt.PREFIX:
        raise fail(
            403, "not_local",
            "Signing in with ChatGPT works when OmniKrux runs on your own computer and you open "
            "it there. On a shared server, use an API key.",
        )  # fmt: skip
    return host, port


async def own_chatgpt_rows(session, person: str) -> list[Provider]:
    rows = await session.execute(
        select(Provider).where(Provider.kind == "chatgpt", Provider.owner == person)
    )
    return list(rows.scalars())


@router.post("/chatgpt/start")
async def chatgpt_start(body: ChatGPTStart, request: Request):
    host, port = loopback_host(request)
    me, state = identity_of(request), request.app.state
    async with state.writing, state.sessionmaker() as session:
        if not await personal_keys_on(session):
            raise fail(403, "personal_keys_off", "An admin turned personal keys off.")
        if body.provider_id is not None:
            p = await provider_of(request, session, body.provider_id, change=True)
            if p.kind != "chatgpt":
                raise fail(404, "not_found", "No such provider.")
        saved = await setting(session, "chatgpt", {})
        if "host_id" not in saved:
            saved["host_id"] = f"urn:uuid:{uuid.uuid4()}"
            await put_setting(session, "chatgpt", saved)
            await session.commit()
        # OpenAI issues a client id per registration: reuse this person's own, else ask for a new one
        mine = [r for r in await own_chatgpt_rows(session, me.person)
                if body.provider_id in (None, r.id)]  # fmt: skip
        client_id = next((b["client_id"] for r in mine if (b := chatgpt.bundle_of(state, r.key_enc))),
                         chatgpt.DYNAMIC)  # fmt: skip
    url = state.signins.start(state.wire, me.person, host, port, client_id, saved["host_id"],
                              body.provider_id)  # fmt: skip
    return {"authorize_url": url}


@router.post("/chatgpt/finish")
async def chatgpt_finish(body: ChatGPTFinish, request: Request):
    me, state = identity_of(request), request.app.state
    pending = state.signins.take(body.state, me.person)
    if pending is None:
        raise fail(400, "sign_in_expired", "This sign-in is no longer valid. Start it again.")
    if body.error or not body.code:
        raise fail(
            400, "sign_in_cancelled", "The sign-in with ChatGPT was not finished. Try again."
        )
    # A pinned id must come back unchanged; a new registration has to name its issued id.
    client_id = body.client_id if pending.client_id == chatgpt.DYNAMIC else pending.client_id
    if not client_id or client_id == chatgpt.DYNAMIC or body.client_id not in (None, client_id):
        raise fail(400, "sign_in_failed", "OpenAI did not accept this sign-in. Start again.")
    try:
        bundle = await chatgpt.sign_in(state, pending, body.code, client_id)
    except chatgpt.SignInError as exc:
        raise fail(400, "sign_in_failed", str(exc.args[0])) from None
    name = f"ChatGPT plan ({bundle['email']})" if bundle["email"] else "ChatGPT plan"
    p = Provider(id=new_id(), kind="chatgpt", name=name, base_url=state.wire.api, scope="personal",
                 owner=me.person, roles=None, local=False, on_network=state.wire.on_network,
                 data_allow=checked_allow(None), enabled=True, created_by=me.actor,
                 key_enc=chatgpt.seal(state, bundle))  # fmt: skip
    result = await probed(request, p, bundle["access"])
    try:
        return await _store_signin(request, pending, bundle, p, result)
    except HTTPException:  # refused after OpenAI issued it: do not leave the grant alive
        await chatgpt.revoke(state, bundle)
        raise


async def _store_signin(request, pending, bundle, p, result):
    me, state = identity_of(request), request.app.state
    async with state.writing, state.sessionmaker() as session:
        if not await personal_keys_on(session):
            raise fail(403, "personal_keys_off", "An admin turned personal keys off.")
        rows = await own_chatgpt_rows(session, me.person)
        if pending.provider_id is not None:  # "Sign in again" must be the same account
            row = next((r for r in rows if r.id == pending.provider_id), None)
            if row is None:
                raise fail(404, "not_found", "No such provider.")
            if chatgpt.sub_of(state, row.key_enc) not in (
                None,
                bundle["sub"],
            ):  # unreadable: nothing to compare
                raise fail(409, "other_account",
                           "That is a different ChatGPT account. Nothing was changed.")  # fmt: skip
        else:
            row = next(
                (r for r in rows if chatgpt.sub_of(state, r.key_enc) == bundle["sub"]),
                None,
            )
        created = row is None

        async def work():
            nonlocal row
            if row is None:
                row = p
                session.add(p)
            else:
                row.key_enc, row.name, row.check_error = p.key_enc, p.name, None
            await store_probe(session, row, (fingerprint(row), result[1]))
            await session.commit()

        action = "assistant_provider_add" if created else "assistant_provider_change"
        await audited(request, action, "provider", "ChatGPT plan",
                      {"kind": "chatgpt", "via": "sign in with ChatGPT"}, work)  # fmt: skip
        return {**out(row, await models_of(session, row.id)), "created": created}
