"""The alive call: the hub calls one outside address every minute, so a service on another machine
(Healthchecks, an Uptime Kuma push monitor) can warn when the calls stop. The address is a secret
(these services put a key in the path): stored encrypted, only its host is ever shown."""

import asyncio
import logging
from datetime import UTC, datetime
from typing import Any

import httpx
from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from omnikrux.hub.accounts.routes import fail
from omnikrux.hub.api import audited_change
from omnikrux.hub.models import HubSetting
from omnikrux.hub.notify.channels import ChannelInvalid, _web
from omnikrux.hub.notify.notices import iso
from omnikrux.hub.notify.senders import SEND_SECONDS, DeliveryFailed, _post
from omnikrux.security.secrets import SecretBox, SecretError

log = logging.getLogger(__name__)
KEY = "alive_url"
EVERY_SECONDS = 60
UNREADABLE = "The saved address can't be read. Enter it again."

router = APIRouter()


class Alive:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        box: SecretBox,
        http: httpx.AsyncClient,
    ) -> None:
        self._sessionmaker, self._box, self._http = sessionmaker, box, http
        self.last_ok_at: datetime | None = None  # in memory only: a restart starts clean
        self.last_message: str | None = None

    async def url(self) -> str | None:
        async with self._sessionmaker() as session:
            row = await session.get(HubSetting, KEY)
        return self._box.decrypt(row.value.encode()).decode() if row else None

    async def save(self, url: str | None) -> None:
        async with self._sessionmaker() as session:
            if url is None:
                await session.execute(delete(HubSetting).where(HubSetting.key == KEY))
            else:
                value = self._box.encrypt(url.encode()).decode()
                await session.merge(HubSetting(key=KEY, value=value))
            await session.commit()
        self.last_ok_at = self.last_message = None

    async def call_once(self) -> None:
        url = await self.url()
        if url is None:
            return
        ok, message = None, None
        try:  # httpx times each read, not the whole call: a trickling answer needs this limit
            await asyncio.wait_for(_post(self._http, url, "GET"), SEND_SECONDS)
            ok = datetime.now(UTC)
        except TimeoutError:
            message = "Timed out"
        except DeliveryFailed as exc:  # its reason never carries the address
            message = exc.reason
        if await self.url() == url:  # not an old address's answer shown for a new one
            self.last_ok_at, self.last_message = ok, message

    async def run(self) -> None:
        while True:
            try:
                await self.call_once()
            except Exception as exc:  # noqa: BLE001 (the loop goes on; the type only, no address)
                log.warning("The alive call failed (%s)", type(exc).__name__)
            await asyncio.sleep(EVERY_SECONDS)


async def _out(alive: Alive) -> dict[str, Any]:
    try:
        url = await alive.url()
    except SecretError:  # the key changed: say so, and let the card replace or remove it
        return {"set": True, "host": None, "last_ok_at": None, "last_message": UNREADABLE}
    return {
        "set": url is not None,
        "host": httpx.URL(url).host if url else None,
        "last_ok_at": iso(alive.last_ok_at),
        "last_message": alive.last_message,
    }


@router.get("/api/hub/alive")
async def get_alive(request: Request) -> dict[str, Any]:
    return await _out(request.app.state.alive)


class AliveIn(BaseModel):
    url: str | None = Field(max_length=500)


@router.put("/api/hub/alive")
async def put_alive(body: AliveIn, request: Request) -> dict[str, Any]:
    alive: Alive = request.app.state.alive
    try:
        url = (
            _web(body.url, "bad_url", "Use the https:// address the service gave you.")
            if body.url and body.url.strip()
            else None
        )
    except ChannelInvalid as exc:
        raise fail(422, exc.code, exc.message) from None
    async with audited_change(request, "alive_change", "Setting", "Alive call", {"set": bool(url)}):
        await alive.save(url)
    return await _out(alive)
