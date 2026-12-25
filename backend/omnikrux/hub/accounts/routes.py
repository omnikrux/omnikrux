"""Accounts in the browser (Settings) and on the internal port (lending to apps)."""

import asyncio
import contextlib
import logging
from typing import Annotated, Any, Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from omnikrux import tlspin
from omnikrux.hub.accounts import nextcloud
from omnikrux.hub.accounts.checks import (
    NO_SIGN_IN,
    CheckFailed,
    check_caldav,
    check_imap,
    check_smtp,
    fetch_fingerprint,
    is_microsoft,
)
from omnikrux.hub.accounts.mx import mx_hosts
from omnikrux.hub.accounts.oauth import OAuthError, address_of, exchange
from omnikrux.hub.accounts.providers import (
    GOOGLE_REVOKE,
    GRANTABLE,
    OAUTH_PROVIDERS,
    TITLES,
    needs_granted,
    ordered,
)
from omnikrux.hub.accounts.service import AccountService, LendError
from omnikrux.hub.accounts.store import Account, AccountTaken
from omnikrux.hub.address import is_local, public_address, remember_origin
from omnikrux.hub.api import audited, audited_change
from omnikrux.hub.compliance import plain_mail
from omnikrux.hub.people.gate import opens_accounts
from omnikrux.joinkey import caller
from omnikrux.stamp import check, guard, stamp

log = logging.getLogger(__name__)
router = APIRouter(dependencies=[Depends(remember_origin)])
internal = APIRouter(prefix="/internal", include_in_schema=False)

CALLBACK = "/api/hub/oauth/callback"
BACK = "/#/settings/mail-accounts"
FORGET_SECONDS = 3
Need = Literal["mail.read", "mail.send", "calendar"]
OAuthProvider = Literal["microsoft", "google"]
AccountId = Annotated[str, Field(pattern=r"^acc_[0-9a-f]{12}$")]


def _service(request: Request) -> AccountService:
    return request.app.state.accounts


def fail(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


TAKEN = (
    "account_taken",
    "Someone else already connected this account. Ask them to share it with you.",
)


async def _account(request: Request, account_id: str) -> Account:
    """An account the caller owns: only the owner renames, reconnects, shares or removes it."""
    service = _service(request)
    account = await service.store.get(account_id)
    person = await service.person(request)
    if account is None or not account.usable_by(person):
        raise fail(404, "account_not_found", "This account isn't connected any more.")
    if not account.owned_by(person):
        raise fail(403, "not_owner", "Only the account's owner can change it.")
    return account


# --- app registrations ---------------------------------------------------------------------


async def _redirect_url(request: Request) -> str:
    return await public_address(request.app.state, request) + CALLBACK


@router.get("/api/hub/oauth-clients")
async def oauth_clients(request: Request) -> list[dict[str, Any]]:
    clients = await _service(request).store.clients()
    redirect_url = await _redirect_url(request)
    return [
        {
            "provider": provider,
            "client_id": clients.get(provider, (None, False))[0],
            "secret_set": clients.get(provider, (None, False))[1],
            "redirect_url": redirect_url,
        }
        for provider in OAUTH_PROVIDERS
    ]


class ClientIn(BaseModel):
    client_id: str = Field(min_length=1, max_length=300, pattern=r"^\S+$")
    client_secret: str | None = Field(default=None, min_length=1, max_length=1000)


@router.put("/api/hub/oauth-clients/{provider}")
async def set_oauth_client(
    provider: OAuthProvider, body: ClientIn, request: Request
) -> dict[str, Any]:
    details = {"provider": provider, "secret_changed": body.client_secret is not None}
    async with audited_change(request, "oauth_client_change", "Setting", TITLES[provider], details):
        await _service(request).store.set_client(provider, body.client_id, body.client_secret)
    return next(c for c in await oauth_clients(request) if c["provider"] == provider)


# --- OAuth sign-in -------------------------------------------------------------------------


async def _authorize_url(request: Request, provider: str, account: Account | None) -> str:
    service = _service(request)
    client = await service.store.client(provider)
    if client is None or client[1] is None:
        title = TITLES[provider]
        raise fail(
            409,
            "client_not_set",
            f"Add the {title} client ID and secret first. The setup guide shows where to find "
            "them.",
        )
    return service.signins.start(
        provider,
        service.wanted(account),
        await _redirect_url(request),
        account.id if account else None,
        client[0],
        person=(await service.person(request)).id,
    )


class StartIn(BaseModel):
    provider: OAuthProvider
    account_id: AccountId | None = None


@router.post("/api/hub/accounts/oauth/start")
async def oauth_start(body: StartIn, request: Request) -> dict[str, str]:
    account = await _account(request, body.account_id) if body.account_id else None
    provider = account.provider if account else body.provider
    if provider not in OAUTH_PROVIDERS:
        raise _password_form()
    return {"authorize_url": await _authorize_url(request, provider, account)}


def _back(**query: str) -> RedirectResponse:
    key, value = next(iter(query.items()))
    return RedirectResponse(f"{BACK}?{key}={value}", status_code=303)


@router.get(CALLBACK)
async def oauth_callback(
    request: Request,
    state: Annotated[str, Query(max_length=200)] = "",
    code: Annotated[str, Query(max_length=4000)] = "",
    error: Annotated[str, Query(max_length=200)] = "",
) -> RedirectResponse:
    service = _service(request)
    pending = service.signins.take(state) if state else None
    if error:
        return _back(error="access_denied" if error == "access_denied" else "sign_in_failed")
    if pending is None:
        return _back(error="sign_in_expired_try_again")
    if not code:
        return _back(error="sign_in_failed")
    person = await service.person(request)
    if person.id != pending.person:  # the account goes to whoever started the sign-in
        return _back(error="sign_in_failed")
    provider = pending.provider
    client = await service.store.client(provider)
    if client is None or client[1] is None:
        return _back(error="sign_in_failed")
    try:
        tokens = await exchange(
            service.http,
            provider,
            client[0],
            client[1],
            code,
            pending.verifier,
            pending.redirect_url,
        )
    except OAuthError as exc:
        log.info("%s sign-in failed: %s", TITLES[provider], exc.code)
        return _back(
            error="provider_unreachable" if exc.code == "provider_unreachable" else "sign_in_failed"
        )
    address = address_of(provider, tokens.id_claims)
    if address is None:
        return _back(error="no_address")
    needs = needs_granted(provider, tokens.scopes) if tokens.scopes is not None else pending.needs
    if pending.account_id:
        target = await service.store.get(pending.account_id)
        if target is not None and not target.owned_by(person):
            return _back(error="sign_in_failed")
        if target is not None and target.address.lower() != address.lower():
            log.info("%s sign-in again came back as another mailbox", TITLES[provider])
            return _back(error="wrong_account")
    existing = await service.store.find(provider, address)
    if existing is not None and not existing.owned_by(person):
        return _back(error=TAKEN[0])
    if existing is None and not tokens.refresh_token:
        log.info("%s gave no refresh token for a new account", TITLES[provider])
        return _back(error="sign_in_failed")
    try:
        record = await audited(
            request,
            "account_reconnect" if existing else "account_connect",
            "Account",
            address,
            {"provider": provider, "address": address, "needs": ordered(needs)},
        )
    except HTTPException:
        return _back(error="audit_unavailable")
    try:
        # Under the account's lock: a refresh running now would save its old grant over this one.
        async with service.lock(existing.id) if existing else contextlib.nullcontext():
            account = await service.store.upsert_oauth(
                provider, address, list(needs), tokens, person.owner_key
            )
            service.remember(account.id, tokens)
    except AccountTaken:  # connected by someone else since the check above
        await request.app.state.audit.finish(record, "failed", TAKEN[1])
        return _back(error=TAKEN[0])
    except Exception as exc:
        await request.app.state.audit.finish(
            record, "failed", f"Couldn't save the account ({type(exc).__name__})."
        )
        raise
    await request.app.state.audit.finish(record, "succeeded")
    return _back(connected=account.id)


# --- password accounts ---------------------------------------------------------------------


class ServerIn(BaseModel):
    host: str = Field(min_length=1, max_length=253, pattern=r"^[A-Za-z0-9.\-]+$")
    port: int = Field(ge=1, le=65535)
    security: Literal["tls", "starttls", "none"]


class CalDavIn(BaseModel):
    url: str = Field(min_length=1, max_length=2000)


class PasswordIn(BaseModel):
    provider: Literal["imap", "caldav"]
    address: str = Field(min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+$")
    name: str | None = Field(default=None, max_length=60)
    username: str = Field(min_length=1, max_length=254)
    password: str = Field(min_length=1, max_length=1000)
    imap: ServerIn | None = None
    smtp: ServerIn | None = None
    caldav: CalDavIn | None = None
    # The SHA-256 of the one certificate to trust (Proton Mail Bridge); none means normal checks.
    cert_sha256: str | None = Field(default=None, max_length=100)


class FingerprintIn(BaseModel):
    protocol: Literal["imap", "smtp"]
    server: ServerIn


@router.post("/api/hub/accounts/cert-fingerprint")
async def cert_fingerprint(body: FingerprintIn) -> dict[str, str]:
    """What certificate a mail server presents, for the user to confirm. Sends no credentials."""
    if body.server.security == "none":
        raise fail(422, "bad_server", "A connection without encryption has no certificate.")
    try:
        found = await fetch_fingerprint(body.protocol, body.server.model_dump())
    except CheckFailed as exc:
        raise fail(422, exc.code, exc.message) from None
    return {"sha256": found}


@router.get("/api/hub/accounts/mx")
async def mail_hosts(
    request: Request,
    domain: Annotated[
        str, Query(max_length=253, pattern=r"^[A-Za-z0-9][A-Za-z0-9.\-]*\.[A-Za-z]{2,}$")
    ],
) -> dict[str, list[str]]:
    """The MX hosts of a domain, so the form can suggest a provider for a custom domain."""
    lookup = getattr(request.app.state, "mx_lookup", None) or mx_hosts
    return {"hosts": await lookup(domain.lower())}


def _password_form() -> HTTPException:
    return fail(409, "use_password_form", "Enter the password again to sign in to this account.")


def _caldav_url(url: str) -> str:
    try:
        parts = httpx.URL(url.strip())
    except httpx.InvalidURL:
        parts = None
    if parts is None or parts.scheme not in ("http", "https") or not parts.host:
        raise fail(422, "bad_server", "That is not a web address.")
    if parts.userinfo:
        raise fail(422, "bad_server", "Put the user name and password in their own fields.")
    if parts.scheme == "http" and not is_local(parts.host):
        raise fail(
            422,
            "bad_server",
            "Use https:// unless the server runs on this machine (localhost or host.docker.internal), because the password would cross the network in clear.",
        )
    return str(parts)


async def _half(check) -> dict[str, Any]:
    try:
        signed_in = await check
    except CheckFailed as exc:
        return {"ok": False, "message": exc.message}
    return {"ok": True, "message": None if signed_in is not False else NO_SIGN_IN}


def _pin_needs_tls(body: PasswordIn) -> None:
    if "none" in (body.imap.security, body.smtp.security):  # type: ignore[union-attr]
        raise fail(422, "bad_server", "A pinned certificate needs an encrypted connection.")


async def _refuse_plain(request: Request, imap: dict[str, Any], smtp: dict[str, Any]) -> None:
    if await request.app.state.people.strict() and plain_mail({"imap": imap, "smtp": smtp}):
        raise fail(
            422,
            "plain_connection",
            "Compliance mode is on: use an encrypted connection (SSL/TLS or STARTTLS) unless the "
            "server runs on this machine.",
        )


@router.post("/api/hub/accounts/password/test")
async def test_password_account(body: PasswordIn, request: Request) -> dict[str, Any]:
    """Each half apart (receiving, sending, calendar), nothing stored."""
    pin = tlspin.normalize(body.cert_sha256) if body.cert_sha256 else None
    if body.cert_sha256 and (pin is None or body.provider != "imap"):
        raise fail(422, "bad_fingerprint", "That is not a certificate fingerprint.")
    if body.provider == "imap":
        if body.imap is None or body.smtp is None:
            raise fail(422, "bad_server", "Fill in the IMAP and the SMTP server.")
        if pin is not None:
            _pin_needs_tls(body)
        imap, smtp = body.imap.model_dump(), body.smtp.model_dump()
        await _refuse_plain(request, imap, smtp)
        return {
            "receiving": await _half(check_imap(imap, body.username, body.password, pin)),
            "sending": await _half(check_smtp(smtp, body.username, body.password, pin)),
        }
    if body.caldav is None:
        raise fail(422, "bad_server", "Fill in the CalDAV address.")
    url = _caldav_url(body.caldav.url)
    return {
        "calendar": await _half(
            check_caldav(_service(request).http, url, body.username, body.password)
        )
    }


@router.post("/api/hub/accounts/password", status_code=201)
async def add_password_account(body: PasswordIn, request: Request) -> dict[str, Any]:
    service = _service(request)
    server: dict[str, Any] = {"username": body.username}
    pin = tlspin.normalize(body.cert_sha256) if body.cert_sha256 else None
    if body.cert_sha256 and (pin is None or body.provider != "imap"):
        raise fail(422, "bad_fingerprint", "That is not a certificate fingerprint.")
    try:
        if body.provider == "imap":
            if body.imap is None or body.smtp is None:
                raise fail(422, "bad_server", "Fill in the IMAP and the SMTP server.")
            if is_microsoft(body.imap.host) or is_microsoft(body.smtp.host):
                raise fail(
                    422, "use_microsoft_sign_in", "Microsoft accounts sign in with Microsoft."
                )
            server |= {"imap": body.imap.model_dump(), "smtp": body.smtp.model_dump()}
            await _refuse_plain(request, server["imap"], server["smtp"])
            if pin is not None:
                _pin_needs_tls(body)
                server["pinned"] = True
            await check_imap(server["imap"], body.username, body.password, pin)
            await check_smtp(server["smtp"], body.username, body.password, pin)
        else:
            if body.caldav is None:
                raise fail(422, "bad_server", "Fill in the CalDAV address.")
            url = _caldav_url(body.caldav.url)
            if is_microsoft(httpx.URL(url).host):
                raise fail(
                    422, "use_microsoft_sign_in", "Microsoft accounts sign in with Microsoft."
                )
            server["caldav"] = {"url": url}
            await check_caldav(service.http, url, body.username, body.password)
    except CheckFailed as exc:
        raise fail(422, exc.code, exc.message) from None
    address = body.address.strip()
    owner = (await service.person(request)).owner_key
    existing = await service.store.find(body.provider, address)
    if existing is not None and existing.owner_id != owner:
        raise fail(409, *TAKEN)
    record = await audited(
        request,
        "account_reconnect" if existing else "account_connect",
        "Account",
        address,
        {"provider": body.provider, "address": address},
    )
    try:
        account = await service.store.upsert_password(
            body.provider,
            address,
            sorted(GRANTABLE[body.provider]),
            body.password,
            server,
            (body.name or "").strip() or None,
            pin,
            owner,
        )
    except AccountTaken:
        await request.app.state.audit.finish(record, "failed", TAKEN[1])
        raise fail(409, *TAKEN) from None
    except Exception as exc:
        await request.app.state.audit.finish(
            record, "failed", f"Couldn't save the account ({type(exc).__name__})."
        )
        raise
    await request.app.state.audit.finish(record, "succeeded")
    return service.out(account)


# --- Sign in with Nextcloud (Login Flow v2) ------------------------------------------------


def _nextcloud_base(address: str) -> str:
    base = httpx.URL(_caldav_url(address))
    if base.query or base.fragment:
        raise fail(
            422, "bad_server", "Give the server address only, like https://cloud.example.com."
        )
    return str(base.copy_with(path="")).rstrip("/") + base.path.rstrip("/")


def _nextcloud_of(account: Account) -> str | None:
    return ((account.server or {}).get("nextcloud") or {}).get("url")


async def _nextcloud_start(request: Request, base: str, account: Account | None) -> dict[str, str]:
    service = _service(request)
    try:
        waiting = await nextcloud.start(
            service.http, base, account.id if account else None, service.nextcloud.clock()
        )
    except nextcloud.NextcloudError as exc:
        raise fail(422, "nextcloud_failed", exc.message) from None
    waiting.person = (await service.person(request)).id
    return {"sign_in_id": service.nextcloud.add(waiting), "login_url": waiting.login_url}


class NextcloudIn(BaseModel):
    server: str = Field(min_length=1, max_length=2000)


@router.post("/api/hub/accounts/nextcloud/start")
async def nextcloud_start(body: NextcloudIn, request: Request) -> dict[str, str]:
    return await _nextcloud_start(request, _nextcloud_base(body.server), None)


def _nc(status: str, message: str | None = None, **more: Any) -> dict[str, Any]:
    return {"status": status, "message": message} | more


@router.get("/api/hub/accounts/nextcloud/{sign_in_id}")
async def nextcloud_status(sign_in_id: Annotated[str, Field(max_length=100)], request: Request):
    """The browser asks while it waits; the hub asks Nextcloud at most every 2 seconds."""
    service = _service(request)
    signins = service.nextcloud
    waiting = signins.get(sign_in_id)
    if waiting is None or waiting.person != (await service.person(request)).id:
        return _nc("expired", nextcloud.TIMED_OUT)
    async with waiting.lock:
        if signins.get(sign_in_id) is None:
            return _nc("expired", nextcloud.TIMED_OUT)
        now = signins.clock()
        if now - waiting.last_poll < nextcloud.POLL_GAP:
            return _nc("waiting")
        waiting.last_poll = now
        try:
            granted = await nextcloud.poll(service.http, waiting)
        except nextcloud.NextcloudError as exc:
            signins.drop(sign_in_id)
            return _nc("failed", exc.message)
        if granted is None:
            return _nc("waiting")
        cancelled = signins.get(sign_in_id) is None  # cancelled or expired while Nextcloud answered
        signins.drop(sign_in_id)  # a grant is used once
        if cancelled:
            await _discard_nextcloud(service, waiting.base, granted)
            return _nc("expired", nextcloud.TIMED_OUT)
    return await _nextcloud_connect(request, waiting, granted)


@router.delete("/api/hub/accounts/nextcloud/{sign_in_id}")
async def nextcloud_cancel(sign_in_id: Annotated[str, Field(max_length=100)], request: Request):
    service = _service(request)
    waiting = service.nextcloud.get(sign_in_id)
    if waiting is not None and waiting.person == (await service.person(request)).id:
        service.nextcloud.drop(sign_in_id)
    return {"status": "cancelled"}


async def _discard_nextcloud(service, base: str, granted) -> None:
    """A grant we will not keep: take the new app password back off the server (best effort)."""
    try:
        await nextcloud.revoke(service.http, base, granted.login_name, granted.app_password)
    except Exception as exc:  # noqa: BLE001 revoke is best effort, whatever goes wrong
        log.info("Nextcloud didn't take the revoke (%s)", type(exc).__name__)


async def _nextcloud_connect(request: Request, waiting, granted) -> dict[str, Any]:
    service = _service(request)
    base = waiting.base
    owner = (await service.person(request)).owner_key
    if waiting.account_id:
        target = await service.store.get(waiting.account_id)
        if target is None:
            await _discard_nextcloud(service, base, granted)
            return _nc("failed", "This account isn't connected any more.")
        if (target.server or {}).get("username") != granted.login_name:
            await _discard_nextcloud(service, base, granted)
            return _nc(
                "failed",
                "You signed in as a different Nextcloud user. Sign in again with the account "
                "on the card.",
            )
        address = target.address
    else:
        address = f"{granted.login_name}@{httpx.URL(base).netloc.decode()}"
    dav = f"{base}/remote.php/dav"
    try:
        await check_caldav(service.http, dav, granted.login_name, granted.app_password)
    except CheckFailed as exc:
        await _discard_nextcloud(service, base, granted)
        return _nc("failed", exc.message)
    server = {
        "username": granted.login_name,
        "caldav": {"url": dav},
        "signin": "nextcloud",
        "nextcloud": {"url": base},
    }
    record = None
    try:
        existing = await service.store.find("caldav", address)
        if existing is not None and existing.owner_id != owner:
            await _discard_nextcloud(service, base, granted)
            return _nc("failed", TAKEN[1])
        old_secret = (await service.store.secret(existing.id)) if existing else {}
        record = await audited(
            request,
            "account_reconnect" if existing else "account_connect",
            "Account",
            address,
            {"provider": "caldav", "address": address, "signin": "nextcloud"},
        )
        account = await service.store.upsert_password(
            "caldav",
            address,
            sorted(GRANTABLE["caldav"]),
            granted.app_password,
            server,
            None,
            owner=owner,
        )
    except Exception as exc:
        # Nothing keeps the new app password: take it back off the server.
        await _discard_nextcloud(service, base, granted)
        if record is not None:
            await request.app.state.audit.finish(
                record, "failed", f"Couldn't save the account ({type(exc).__name__})."
            )
        raise
    await request.app.state.audit.finish(record, "succeeded")
    old_base = _nextcloud_of(existing) if existing else None
    if old_base and old_secret.get("password") and old_secret["password"] != granted.app_password:
        try:  # the replaced app password would otherwise stay valid on the server
            await nextcloud.revoke(
                service.http,
                old_base,
                (existing.server or {}).get("username", ""),
                old_secret["password"],
            )
        except Exception as exc:  # noqa: BLE001 revoke is best effort, whatever goes wrong
            log.info("Nextcloud didn't take the revoke (%s)", type(exc).__name__)
    return _nc("connected", account=service.out(account))


# --- the list, rename, sign in again, remove ------------------------------------------------


@router.get("/api/hub/accounts")
async def list_accounts(request: Request) -> dict[str, Any]:
    """The caller's accounts and those shared with them; only the owner sees who shares one."""
    service = _service(request)
    person = await service.person(request)
    users = await service.people.users()
    # A missing owner is the break-glass administrator (accounts from before sign-in).
    names = {None if u["kind"] == "break_glass" else u["id"]: u["name"] for u in users}

    def out(account: Account) -> dict[str, Any]:
        mine = account.owned_by(person)
        owner = names.get(account.owner_id, "")
        return service.out(account) | {
            "mine": mine,
            "owner": owner,
            "shared_with": account.shared_with if mine else None,
            "busy_with": account.busy_with if mine else None,
            "version": shares_version(account) if mine else None,
        }

    return {"accounts": [out(a) for a in await service.usable(request)]}


def shares_version(account: Account) -> str:
    """What the sharing form started from: both people lists, in any order."""
    return stamp(
        sorted(f"{s['kind']}:{s['id']}" for s in account.shared_with),
        sorted(f"{s['kind']}:{s['id']}" for s in account.busy_with),
    )


async def _takers(service) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(people who can open Settings, Accounts, every grant). Only they can be handed an
    account: anyone else could never see, share or remove it again."""
    users, grants = await service.people.users(), await service.people.grants()
    reach = [g for g in grants if opens_accounts(g["app"], g["role"], "viewer")]
    takers = [
        u
        for u in users
        if u["kind"] == "break_glass"
        or any(
            (g["subject_kind"] == "user" and g["subject"] == u["id"])
            or (g["subject_kind"] == "group" and g["subject"] in u["groups"])
            for g in reach
        )
    ]
    return takers, grants


@router.get("/api/hub/accounts/people")
async def account_people(request: Request) -> dict[str, Any]:
    """Who an account can be shared with or handed to: people and the SSO groups seen so far."""
    takers, grants = await _takers(_service(request))
    users = await _service(request).people.users()
    groups = {g for u in users for g in u["groups"]} | {
        g["subject"] for g in grants if g["subject_kind"] == "group"
    }
    return {
        "users": [{"id": u["id"], "name": u["name"]} for u in takers],
        "groups": sorted(groups),
        "me": (await _service(request).person(request)).id,
    }


class ShareIn(BaseModel):
    kind: Literal["user", "group"]
    id: str = Field(min_length=1, max_length=200)
    level: Literal["full", "busy"] = "full"


class SharesIn(BaseModel):
    shared_with: list[ShareIn] = Field(max_length=200)
    version: str | None = None


@router.put("/api/hub/accounts/{account_id}/shares")
async def share_account(account_id: str, body: SharesIn, request: Request) -> dict[str, Any]:
    """Replaces who the account is shared with. People must exist; groups are SSO names."""
    service = _service(request)
    account = await _account(request, account_id)
    users = {u["id"] for u in await service.people.users() if u["kind"] != "removed"}
    levels = {(s.kind, s.id): s.level for s in body.shared_with}
    if len(levels) != len({(s.kind, s.id, s.level) for s in body.shared_with}):
        raise fail(422, "twice", "Somebody is listed twice with different choices.")
    shares, busy = (
        [{"kind": k, "id": i} for (k, i), level in levels.items() if level == want]
        for want in ("full", "busy")
    )
    if busy and "calendar" not in GRANTABLE[account.provider]:
        raise fail(422, "no_calendar", "Only an account with a calendar can be shared as busy.")
    unknown = [s["id"] for s in shares + busy if s["kind"] == "user" and s["id"] not in users]
    if unknown:
        raise fail(422, "unknown_person", "That person isn't in OmniKrux.")
    async with guard(f"account_share:{account.id}"):
        account = await _account(request, account_id)  # read again inside the guard
        check(body.version, shares_version(account))
        async with audited_change(
            request,
            "account_share",
            "Account",
            account.address,
            {"shared_with": shares, "busy_with": busy, "full": len(shares), "busy": len(busy)},
        ):
            shared = await service.store.set_people(account.id, shared_with=shares, busy_with=busy)
    return service.out(shared) | {
        "mine": True,
        "shared_with": shared.shared_with,
        "busy_with": shared.busy_with,
        "version": shares_version(shared),
    }


class OwnerIn(BaseModel):
    user_id: str = Field(min_length=1, max_length=200)


@router.put("/api/hub/accounts/{account_id}/owner")
async def hand_over_account(account_id: str, body: OwnerIn, request: Request) -> dict[str, Any]:
    """Gives the account to another person: it leaves the caller's list unless shared back."""
    service = _service(request)
    account = await _account(request, account_id)
    takers, _ = await _takers(service)
    target = next((u for u in takers if u["id"] == body.user_id), None)
    if target is None:
        raise fail(422, "unknown_person", "That person can't open Accounts, so they can't take it.")
    owner = None if target["kind"] == "break_glass" else target["id"]
    async with audited_change(
        request, "account_owner", "Account", account.address, {"to": target["name"]}
    ):
        moved = await service.store.set_people(account.id, target["id"], owner_id=owner)
    return service.out(moved) | {"mine": moved.owner_id == account.owner_id}


class NameIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)


@router.patch("/api/hub/accounts/{account_id}")
async def rename_account(account_id: str, body: NameIn, request: Request) -> dict[str, Any]:
    account = await _account(request, account_id)
    name = body.name.strip()
    if not name:
        raise fail(422, "bad_name", "Give the account a name.")
    async with audited_change(
        request, "account_rename", "Account", account.address, {"from": account.name, "to": name}
    ):
        renamed = await _service(request).store.rename(account.id, name)
    return _service(request).out(renamed)


@router.post("/api/hub/accounts/{account_id}/reconnect")
async def reconnect_account(account_id: str, request: Request) -> dict[str, str]:
    account = await _account(request, account_id)
    if base := _nextcloud_of(account):
        return await _nextcloud_start(request, base, account)
    if account.provider not in OAUTH_PROVIDERS:
        raise _password_form()
    return {"authorize_url": await _authorize_url(request, account.provider, account)}


@router.delete("/api/hub/accounts/{account_id}")
async def remove_account(account_id: str, request: Request) -> dict[str, Any]:
    service = _service(request)
    account = await _account(request, account_id)
    record = await audited(
        request,
        "account_remove",
        "Account",
        account.address,
        {"provider": account.provider, "address": account.address},
    )
    secret: dict = {}
    try:
        if account.provider == "google" or _nextcloud_of(account):
            secret = await service.store.secret(account.id)
        await service.store.remove(account.id)
    except Exception as exc:
        await request.app.state.audit.finish(
            record, "failed", f"Couldn't remove the account ({type(exc).__name__})."
        )
        raise
    service.drop(account.id)
    directory = service.directory
    apps = [app for app in directory.reachable() if app.needs]

    async def forget(app) -> bool:
        try:
            await directory.call(
                app, "POST", f"/internal/accounts/{account.id}/forget", timeout=FORGET_SECONDS
            )
            return True
        except Exception as exc:  # noqa: BLE001 (listed as unanswered)
            log.info("%s didn't forget an account (%s)", app.title, type(exc).__name__)
            return False

    async def revoke() -> None:
        if not secret.get("refresh_token"):
            return
        try:  # best effort: the account is gone from OmniKrux whatever Google answers
            await service.http.post(
                GOOGLE_REVOKE, data={"token": secret["refresh_token"]}, timeout=FORGET_SECONDS
            )
        except Exception as exc:  # noqa: BLE001 revoke is best effort, whatever goes wrong
            log.info("Google didn't take the revoke (%s)", type(exc).__name__)

    async def revoke_nextcloud() -> None:
        base = _nextcloud_of(account)
        if not base or not secret.get("password"):
            return
        try:  # best effort: the account is gone from OmniKrux whatever the server answers
            await nextcloud.revoke(
                service.http, base, (account.server or {}).get("username", ""), secret["password"]
            )
        except Exception as exc:  # noqa: BLE001 revoke is best effort, whatever goes wrong
            log.info("Nextcloud didn't take the revoke (%s)", type(exc).__name__)

    answers, *_ = await asyncio.gather(
        asyncio.gather(*(forget(app) for app in apps)), revoke(), revoke_nextcloud()
    )
    unanswered = [app for app, ok in zip(apps, answers, strict=True) if not ok]
    await request.app.state.audit.finish(
        record,
        "succeeded",
        f"{', '.join(app.title for app in unanswered)} didn't answer." if unanswered else None,
    )
    return {
        "forgotten_by": [
            {"id": app.id, "title": app.title} for app, ok in zip(apps, answers, strict=True) if ok
        ],
        "unanswered": [{"id": app.id, "title": app.title} for app in unanswered],
    }


# --- lending (internal port) ---------------------------------------------------------------


def _as_caller(request: Request, app: str | None) -> str:
    """The calling app, from its join key; naming another app is refused."""
    if app is not None and app != caller(request):
        raise fail(403, "not_your_app", "An app borrows accounts only for itself.")
    return caller(request)


@internal.get("/accounts")
async def internal_accounts(
    request: Request, app: Annotated[str | None, Query(pattern=r"^[a-z][a-z0-9-]{0,31}$")] = None
) -> dict[str, Any]:
    service = _service(request)
    app_id = _as_caller(request, app)
    if service.directory.get(app_id) is None:
        # Its needs are unknown, so the list would be empty, and a starting app drops every
        # account the hub no longer lists.
        raise fail(409, "app_not_registered", "This app hasn't registered with the hub yet.")
    try:
        person = await service.person_for_app(request)
    except LendError as exc:
        raise fail(exc.status, exc.code, exc.message) from None
    return {"accounts": await service.accounts_for(app_id, person)}


@internal.get("/accounts/busy")
async def internal_busy(request: Request) -> dict[str, Any]:
    """For Calendar only: the accounts the person sees as busy times and nothing else."""
    service = _service(request)
    if caller(request) != "calendar":
        raise fail(403, "not_your_app", "Only Calendar asks for busy accounts.")
    try:
        person = await service.person_for_app(request)
    except LendError as exc:
        raise fail(exc.status, exc.code, exc.message) from None
    if person is None:
        return {"accounts": []}
    names = {
        None if u["kind"] == "break_glass" else u["id"]: u["name"]
        for u in await service.people.users()
    }
    return {
        "accounts": [
            {"id": a.id, "name": a.name, "owner_name": names.get(a.owner_id, "")}
            for a in await service.store.list()
            if "calendar" in GRANTABLE[a.provider] and a.busy_for(person)
        ]
    }


class LendIn(BaseModel):
    app: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9-]{0,31}$")  # the caller's own
    need: Need


@internal.post("/accounts/{account_id}/credentials")
async def lend(account_id: str, body: LendIn, request: Request) -> dict[str, Any]:
    app = _as_caller(request, body.app)
    service = _service(request)
    try:
        return await service.lend(account_id, app, body.need, await service.person_for_app(request))
    except LendError as exc:
        raise fail(exc.status, exc.code, exc.message) from None
