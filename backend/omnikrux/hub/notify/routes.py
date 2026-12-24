"""Channels and the bell in the browser (Settings, the shell), and delivery for apps on the
internal port."""

from datetime import UTC, datetime
from typing import Annotated, Any, Literal

import aiohttp
import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from omnikrux.audit.store import actor_of
from omnikrux.hub.accounts.routes import fail
from omnikrux.hub.address import public_address, remember_origin
from omnikrux.hub.api import audited_change
from omnikrux.hub.notify.channels import (
    BUILTIN,
    Channel,
    ChannelInvalid,
    ChannelStore,
    checked,
)
from omnikrux.hub.notify.notifier import Notifier, NotifyRequest
from omnikrux.hub.notify.senders import Outgoing
from omnikrux.joinkey import caller
from omnikrux.security.identity import identity_of
from omnikrux.stamp import guard

router = APIRouter(dependencies=[Depends(remember_origin)])
internal = APIRouter(prefix="/internal", include_in_schema=False)

AppId = Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{0,31}$")]
ChannelKind = Literal["email", "slack", "teams", "ntfy", "webhook"]
Strings = dict[Annotated[str, Field(max_length=40)], Annotated[str, Field(max_length=2000)]]
TEST_TITLE = "Test notification from OmniKrux"


def _notifier(request: Request) -> Notifier:
    return request.app.state.notifier


def _store(request: Request) -> ChannelStore:
    return _notifier(request).channels


async def _channel(request: Request, channel_id: str) -> tuple[Channel, dict]:
    found = await _store(request).get(channel_id)
    if found is None:
        raise fail(404, "channel_not_found", "This channel doesn't exist any more.")
    return found


async def _valid(
    request: Request, kind: str, name: str, settings: dict, secrets: dict, stored=None
):
    try:
        name, clean, secret = checked(kind, name, settings, secrets, stored)
    except ChannelInvalid as exc:
        raise fail(422, exc.code, exc.message) from None
    if kind == "email":
        accounts = request.app.state.accounts
        account = await accounts.store.get(clean["account_id"])
        person = await accounts.person(request)
        # only an account the person may use: sending from it is using it
        if account is None or not account.usable_by(person) or "mail.send" not in account.needs:
            raise fail(422, "bad_account", "Pick a connected account that can send mail.")
    return name, clean, secret


def _token_again(kind: str, old: dict, new: dict, sent: dict) -> None:
    """A saved token is not sent on to a new address: it is entered again."""
    address, token = {"webhook": ("url", "bearer_token"), "ntfy": ("server", "token")}.get(
        kind, ("", "")
    )
    if token not in old or token in sent:
        return
    was, now = (httpx.URL(v[address]) for v in (old, new))
    if (was.scheme, was.host, was.port) != (now.scheme, now.host, now.port):
        raise fail(422, "secret_needed", "Changing the address needs the token entered again.")


async def _maker(request: Request, kind: str) -> str | None:
    """Whose use of the mail account an email channel rests on: the signed-in person."""
    return (await request.app.state.accounts.person(request)).id if kind == "email" else None


async def _list(request: Request) -> dict[str, Any]:
    store = _store(request)
    return {
        "channels": [c.out() for c in await store.list()],
        "default_id": await store.default_id(),
    }


def _test_out() -> Outgoing:
    now = datetime.now(UTC)
    return Outgoing("hub", TEST_TITLE, None, None, "info", False, now)


# --- channels ------------------------------------------------------------------------------


class ChannelIn(BaseModel):
    kind: ChannelKind
    name: str = Field(max_length=200)
    settings: Strings = Field(default_factory=dict)
    secrets: Strings = Field(default_factory=dict)


class ChannelPatch(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    settings: Strings | None = None
    secrets: Strings = Field(default_factory=dict)


@router.get("/api/hub/channels")
async def list_channels(request: Request) -> dict[str, Any]:
    return await _list(request)


@router.post("/api/hub/channels", status_code=201)
async def add_channel(body: ChannelIn, request: Request) -> dict[str, Any]:
    name, settings, secret = await _valid(
        request, body.kind, body.name, body.settings, body.secrets
    )
    async with audited_change(request, "channel_add", "Channel", name, {"kind": body.kind}):
        by = await _maker(request, body.kind)
        channel = await _store(request).add(body.kind, name, settings, secret, by)
    return channel.out()


@router.patch("/api/hub/channels/{channel_id}")
async def change_channel(channel_id: str, body: ChannelPatch, request: Request) -> dict[str, Any]:
    """Separate values: only the settings sent change (an empty one clears it); the rest, and any
    secret not sent, stay as saved."""
    async with guard(f"channel:{channel_id}"):
        channel, stored = await _channel(request, channel_id)
        if channel.kind == "omnikrux":
            raise fail(409, "builtin_channel", "The OmniKrux channel can't be changed or removed.")
        name, settings, secret = await _valid(
            request,
            channel.kind,
            channel.name if body.name is None else body.name,
            channel.settings | (body.settings or {}),
            body.secrets,
            stored,
        )
        _token_again(channel.kind, stored | channel.settings, secret | settings, body.secrets)
        details = {"kind": channel.kind}
        async with audited_change(request, "channel_change", "Channel", name, details):
            by = await _maker(request, channel.kind)
            changed = await _store(request).change(channel_id, name, settings, secret, by)
    return changed.out()


STRICT_CHANNEL = "Compliance mode is on: security events go to the default channel."


async def _security_channel(request: Request, channel_id: str) -> bool:
    """Setting 9, while on: the default channel carries security events."""
    state = request.app.state
    return await state.people.strict() and await _store(request).default_id() == channel_id


@router.delete("/api/hub/channels/{channel_id}", status_code=204)
async def remove_channel(channel_id: str, request: Request) -> Response:
    channel, _ = await _channel(request, channel_id)
    if channel.kind == "omnikrux":
        raise fail(409, "builtin_channel", "The OmniKrux channel can't be changed or removed.")
    if await _security_channel(request, channel_id):
        raise fail(
            409, "security_channel", f"{STRICT_CHANNEL} Make another channel the default first."
        )
    details = {"kind": channel.kind}
    async with audited_change(request, "channel_remove", "Channel", channel.name, details):
        await _store(request).remove(channel_id)
    return Response(status_code=204)


@router.post("/api/hub/channels/{channel_id}/default")
async def set_default(channel_id: str, request: Request) -> dict[str, str]:
    channel, _ = await _channel(request, channel_id)
    if channel.kind == "omnikrux" and await request.app.state.people.strict():
        raise fail(409, "security_channel", f"{STRICT_CHANNEL} Choose a channel outside OmniKrux.")
    details = {"kind": channel.kind}
    async with audited_change(request, "channel_default", "Channel", channel.name, details):
        await _store(request).set_default(channel_id)
    return {"default_id": channel_id}


@router.post("/api/hub/channels/test")
async def test_unsaved(body: ChannelIn, request: Request) -> dict[str, Any]:
    name, settings, secret = await _valid(
        request, body.kind, body.name, body.settings, body.secrets
    )
    by = await _maker(request, body.kind)
    unsaved = Channel("", body.kind, name, settings, False, {}, None, None, None, by)
    reason = await _notifier(request).send(unsaved, secret, _test_out(), actor_of(request))
    return {"ok": reason is None, "message": reason}


@router.post("/api/hub/channels/{channel_id}/test")
async def test_channel(channel_id: str, request: Request) -> dict[str, Any]:
    channel, secret = await _channel(request, channel_id)
    notifier = _notifier(request)
    await notifier.notices.add("hub", TEST_TITLE, None, None, "info")
    reason = await notifier.send(channel, secret, _test_out(), actor_of(request))
    sent, _ = await notifier.channels.record(channel_id, reason is None, reason)
    return {"ok": reason is None, "message": reason, "sent_at": sent.strftime("%Y-%m-%dT%H:%M:%SZ")}


# --- notices (the bell) --------------------------------------------------------------------


async def _reader(request: Request):
    """The caller and the personal accounts they may use: what decides which notices are theirs."""
    mine = [a.id for a in await request.app.state.accounts.usable(request)]
    return identity_of(request), mine


@router.get("/api/hub/notices")
async def list_notices(request: Request, after: Annotated[int | None, Query(ge=0)] = None):
    who, mine = await _reader(request)
    return {"notices": await _notifier(request).notices.list(who, after=after, accounts=mine)}


@router.post("/api/hub/notices/read-all", status_code=204)
async def read_all(request: Request) -> Response:
    await _notifier(request).notices.mark_read(*await _reader(request))
    return Response(status_code=204)


@router.post("/api/hub/notices/{notice_id}/read", status_code=204)
async def read_one(notice_id: int, request: Request) -> Response:
    await _notifier(request).notices.mark_read(*await _reader(request), notice_id)
    return Response(status_code=204)


@router.post("/api/hub/notices/clear-read", status_code=204)
async def clear_read(request: Request) -> Response:
    await _notifier(request).notices.dismiss(*await _reader(request))
    return Response(status_code=204)


@router.delete("/api/hub/notices/{notice_id}", status_code=204)
async def dismiss(notice_id: int, request: Request) -> Response:
    # Already gone (another tab) or not theirs to see is what was asked for, so no 404.
    await _notifier(request).notices.dismiss(*await _reader(request), notice_id)
    return Response(status_code=204)


# --- delivery for apps (internal port) -----------------------------------------------------


class NotifyIn(BaseModel):
    app: AppId | None = None  # the caller's key decides; a different app here is refused
    title: str = Field(min_length=1, max_length=200)
    when: datetime | None = None
    link: str | None = Field(default=None, max_length=500, pattern=r"^/#/")
    level: Literal["info", "warning", "critical"] = "info"
    channels: list[Annotated[str, Field(max_length=40)]] | None = Field(default=None, max_length=20)
    late: bool = False
    bell_only: bool = False
    account: str | None = Field(default=None, max_length=100)  # a personal account's notice
    # Where it happened: only people whose grant covers it see it in the bell
    cluster: str | None = Field(default=None, max_length=253)
    namespace: str | None = Field(default=None, max_length=253)
    environment: str | None = Field(default=None, max_length=100)
    # X196: the Calendar person on call, for Monitoring's incidents. The hub reads their address
    # itself, so no app sends to an address it names and Monitoring never sees one.
    on_call_person: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,64}$")


ADDRESS_SECONDS = 4.0


async def _oncall_address(request: Request, person_id: str) -> str | None:
    """The mail address Calendar holds for that person; None when there is none or Calendar is
    not there to answer (the message then goes to the channel and names the person)."""
    directory = request.app.state.directory
    app = directory.get("calendar")
    if app is None or app.state(directory.now()) != "running":
        return None
    try:
        status, body = await directory.relay(
            app, "GET", f"/internal/hub/oncall-address/{person_id}", None, ADDRESS_SECONDS
        )
    except (aiohttp.ClientError, TimeoutError, ValueError):
        return None
    email = body.get("email") if status == 200 and isinstance(body, dict) else None
    if not isinstance(email, str) or "@" not in email or len(email) > 320:
        return None
    return None if any(c in email for c in "\r\n,;") else email.strip()


@internal.get("/channels")
async def internal_channels(request: Request) -> dict[str, Any]:
    store = _store(request)
    return {
        "channels": [
            {"id": c.id, "kind": c.kind, "name": c.name, "is_default": c.is_default}
            for c in await store.list()
        ],
        "default_id": await store.default_id(),
    }


@internal.post("/notify")
async def notify(body: NotifyIn, request: Request) -> dict[str, Any]:
    app = caller(request)
    if body.app not in (None, app):
        raise HTTPException(
            status_code=403,
            detail={"code": "not_your_app", "message": "An app notifies only as itself."},
        )
    to = None
    if body.on_call_person is not None:
        if app != "monitoring":
            raise HTTPException(
                status_code=403,
                detail={
                    "code": "not_your_app",
                    "message": "Only Monitoring tells the person on call.",
                },
            )
        to = await _oncall_address(request, body.on_call_person)
    when = body.when if body.when is None or body.when.tzinfo else body.when.replace(tzinfo=UTC)
    req = NotifyRequest(
        app,
        body.title,
        when,
        body.link,
        body.level,
        body.channels,
        body.late,
        body.bell_only,
        body.account,
        body.cluster,
        body.namespace,
        body.environment,
    )
    out = await _notifier(request).notify(
        req, base=await public_address(request.app.state), actor=app, to=to
    )
    if body.on_call_person is not None:
        mailed = to is not None and any(r["kind"] == "email" for r in out["results"])
        out["told"] = "person" if mailed else "channel"
        for r in out["results"]:  # a mail server's reason may quote the address
            if to and r["message"]:
                r["message"] = r["message"].replace(to, "the person's address")
    return out


__all__ = ["BUILTIN", "internal", "router"]
