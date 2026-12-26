"""Cloud's served app against a fake hub and fake cloud readers: no cloud is ever reached."""

import asyncio
import shutil
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI, HTTPException

from omnikrux.cloud.http import CloudError
from omnikrux.config import Settings
from omnikrux.infra.app import create_app
from omnikrux.infra.providers import aws_debug
from omnikrux.infra.providers.base import Collected, Detail, Found
from omnikrux.security.identity import HEADER, Grant, Identity
from tests.hub.split import KEY, bind, serving

NOW = datetime(2026, 12, 7, 10, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def lean_tofu_folders(tmp_path):
    """Real `tofu init` copies whole providers into `.terraform` (up to 6 GB a test): drop
    them when the test ends, pass or fail."""
    yield
    for found in tmp_path.rglob(".terraform"):
        shutil.rmtree(found, ignore_errors=True)


@pytest.fixture(autouse=True)
def fresh_pace():
    aws_debug._trail_slot.clear()  # the pace is kept per account id, so tests would share it
    yield
    aws_debug._trail_slot.clear()


def signed_in(*grants: tuple[str, str | None]) -> dict:
    """The header the hub sends: these (role, environment id) grants on Cloud."""
    held = tuple(Grant(role, "infra", environment=env) for role, env in grants)
    return {HEADER: Identity("user", "u", "Tester", "tester", "sso", held).encode()}


@dataclass
class FakeHub:
    accounts: list[dict] = field(default_factory=list)
    refused: set[str] = field(default_factory=set)
    lent: list[str] = field(default_factory=list)
    heartbeats: list[dict] = field(default_factory=list)
    lend: dict[str, dict] = field(default_factory=dict)  # what /credentials answers per account
    audit: list[dict] = field(default_factory=list)  # each record with its `outcome`
    audit_down: bool = False
    notices: list[dict] = field(default_factory=list)  # bell notices sent
    changes: list[dict] = field(default_factory=list)  # reports to the change timeline
    changes_down: bool = False
    changes_fail: set[str] = field(default_factory=set)  # place ids answered with a 500
    session: Callable[[str], Awaitable[dict]] | None = None  # what /session answers (OCI runs)
    state_keys: dict[str, dict] = field(default_factory=dict)  # what /state-key lends (OCI state)
    compliance: bool | None = False  # the hub switch; None: the hub can't answer
    # /people/check `ids`: grants by user or token id as the hub has them now (unlisted: Cloud
    # operator; None: gone); "down": the hub can't answer. `asked`: the ids it was asked about.
    people: dict | str = field(default_factory=dict)
    asked: list[dict] = field(default_factory=list)

    def app(self) -> FastAPI:
        api, hub = FastAPI(), self

        @api.post("/internal/apps/heartbeat")
        async def beat() -> dict:
            hub.heartbeats.append({})
            return {"hub_version": "0.2.0", "state": "running"}

        @api.get("/internal/cloud/accounts")
        async def accounts() -> list[dict]:
            return hub.accounts

        @api.post("/internal/cloud/accounts/{account_id}/sign")
        async def sign(account_id: str) -> dict:  # what the fake cloud's OCI reads accept
            return {"headers": {"authorization": "Signature fake-hub"}}

        @api.post("/internal/cloud/accounts/{account_id}/session")
        async def session(account_id: str) -> dict:
            if hub.session is None:
                raise HTTPException(400, {"code": "not_oci", "message": "Not an Oracle login."})
            hub.lent.append(account_id)
            try:
                return await hub.session(account_id)
            except CloudError as exc:  # as the hub answers it
                detail = {"code": "cloud_login", "message": exc.message, "status": exc.status}
                raise HTTPException(409, detail) from None

        @api.post("/internal/cloud/accounts/{account_id}/state-key")
        async def state_key(account_id: str) -> dict:
            if account_id not in hub.state_keys:
                detail = {"code": "no_state_key", "message": "No Customer Secret Key."}
                raise HTTPException(409, detail)
            hub.lent.append(account_id)
            return hub.state_keys[account_id]

        @api.post("/internal/cloud/accounts/{account_id}/credentials")
        async def credentials(account_id: str) -> dict:
            if account_id in hub.refused:
                detail = {"code": "cloud_login", "message": "The login expired.", "status": 401}
                raise HTTPException(409, detail)
            hub.lent.append(account_id)
            plain = {"kind": "bearer", "token": "t", "expires_at": "2099-01-01T00:00:00+00:00"}
            return hub.lend.get(account_id, plain)

        @api.get("/internal/compliance")
        async def compliance() -> dict:
            if hub.compliance is None:
                raise HTTPException(503, {"reason": "down"})
            return {"on": hub.compliance}

        @api.post("/internal/people/check")
        async def check_people(body: dict) -> dict:
            hub.asked.extend(body["ids"])
            if hub.people == "down":
                raise HTTPException(503, {"reason": "down"})
            operator = [asdict(Grant("operator", "infra"))]
            return {"grants": {}, "by_id": {i: hub.people.get(i, operator) for i in body["ids"]}}

        @api.post("/internal/notify")
        async def notify(body: dict) -> dict:
            hub.notices.append(body)
            return {"sent": True}

        @api.post("/internal/changes")
        async def seen(body: dict) -> dict:
            if hub.changes_down:
                raise HTTPException(404)
            if body["place"]["id"] in hub.changes_fail:
                raise HTTPException(500)
            hub.changes.append(body)
            return {"stored": len(body["changes"])}

        @api.post("/internal/audit")
        async def begin(body: dict) -> dict:
            if hub.audit_down:
                raise HTTPException(503, {"reason": "the audit store is full"})
            hub.audit.append(body | {"outcome": "started", "message": None})
            return {"id": len(hub.audit)}

        @api.post("/internal/audit/{record_id}/finish")
        async def finish(record_id: int, body: dict) -> dict:
            hub.audit[record_id - 1] |= {"outcome": body["outcome"], "message": body["message"]}
            return {"finished": True}

        return api


@dataclass
class FakeReader:
    """One cloud. `resources` is what the next sync finds; `fail` raises instead; `gate` holds
    a sync until set."""

    resources: list[Found] = field(default_factory=list)
    fail: Exception | None = None
    gate: asyncio.Event | None = None
    detail_answer: Detail | Exception = field(
        default_factory=lambda: Detail([("Size", "Standard_B2s")], facts={"public": True})
    )
    collects: int = 0
    coverage: list[dict] = field(default_factory=list)  # each row also reported as a step
    unread: set = field(default_factory=set)
    unread_regions: set = field(default_factory=set)
    only_read: frozenset | None = None
    regions: list = field(default_factory=list)

    async def collect(self, ctx) -> Collected:
        self.collects += 1
        await ctx.creds()
        ctx.phase("Reading resources")
        for c in self.coverage:
            ctx.step(c["service"], c["region"], "reading", None)
        if self.gate is not None:
            await self.gate.wait()
        if self.fail is not None:
            raise self.fail
        for c in self.coverage:
            ctx.step(c["service"], c["region"], "done", c["count"])
        return Collected(
            list(self.resources),
            scopes=1,
            coverage=list(self.coverage),
            unread=set(self.unread),
            unread_regions=set(self.unread_regions),
            only_read=self.only_read,
            regions=list(self.regions),
        )

    async def detail(self, ctx, stored) -> Detail:
        await ctx.creds()
        if isinstance(self.detail_answer, Exception):
            raise self.detail_answer
        return self.detail_answer


def found(native_id: str, kind="vm", tags=None, state="running", **extra) -> Found:
    return Found(native_id, native_id.rsplit("/", 1)[-1], f"type.{kind}", kind, "sub-1",
                 "westeurope", state, tags or {}, **extra)  # fmt: skip


@dataclass
class Infra:
    client: httpx.AsyncClient
    hub: FakeHub
    app: FastAPI
    readers: dict[str, FakeReader]
    base: str

    async def synced(self, account_id: str | None = None, seconds: float = 5) -> None:
        answer = await self.client.post("/api/infra/refresh", json={"account_id": account_id})
        assert answer.status_code == 202, answer.text
        await self.settle(seconds)

    async def settle(self, seconds: float = 5) -> None:
        for _ in range(int(seconds * 100)):
            if not self.app.state.syncer.running:
                return
            await asyncio.sleep(0.01)
        raise AssertionError("a sync never ended")


@pytest_asyncio.fixture
async def infra(tmp_path) -> AsyncIterator[Infra]:
    async with served(
        tmp_path,
        {
            p: FakeReader()
            for p in (
                "aws",
                "azure",
                "gcp",
                "hetzner",
                "oci",
                "digitalocean",
                "cloudflare",
                "proxmox",
                "vsphere",
            )
        },
    ) as it:
        yield it


@asynccontextmanager
async def served(tmp_path, readers: dict | None, **more) -> AsyncIterator[Infra]:
    """The app on a fake hub; `readers=None` is the real ones."""
    async with AsyncExitStack() as stack:
        hub = FakeHub(
            accounts=[{"id": "az1", "provider": "azure", "name": "Contoso", "scope": "t"}]
        )
        hub_sock = bind()
        await stack.enter_async_context(serving(hub.app(), [hub_sock]))
        sock = bind()
        port = sock.getsockname()[1]
        settings = Settings(
            data_dir=tmp_path / "infra",
            kubeconfig="",
            in_container=False,
            join_key=KEY,
            hub_url=f"http://127.0.0.1:{hub_sock.getsockname()[1]}",
            app_url=f"http://127.0.0.1:{port}",
            **more,
        )
        app = create_app(settings, port=port, readers=readers, sync_loop=False)
        await stack.enter_async_context(serving(app, [sock]))
        base = f"http://127.0.0.1:{port}"
        client = httpx.AsyncClient(
            base_url=base,
            headers={"X-OmniKrux-Join-Key": KEY, "Origin": base, **signed_in(("admin", None))},
            timeout=30,
        )
        stack.push_async_callback(client.aclose)
        app.state.clock = lambda: NOW
        yield Infra(client, hub, app, readers, base)
