"""The hub and its apps as separate servers on loopback ports, in the test's event loop."""

import asyncio
import json
import socket
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field

import uvicorn
from fastapi import FastAPI

from omnikrux.agents.app import create_app as create_agents
from omnikrux.assistant.app import create_app as create_assistant
from omnikrux.calendar.app import create_app as create_calendar
from omnikrux.compliance.app import create_app as create_compliance
from omnikrux.config import Settings
from omnikrux.email.app import create_app as create_email
from omnikrux.hub.main import create_app as create_hub
from omnikrux.infra.app import create_app as create_infra
from omnikrux.kubernetes.main import create_app as create_kubernetes
from omnikrux.monitoring.app import create_app as create_monitoring
from omnikrux.secops.app import create_app as create_secops
from tests.signin import SignedIn, session_for

# Each app's own join key, as the hub knows them (OMNIKRUX_JOIN_KEY_<APP>).
KEYS = {
    "kubernetes": "k" * 40,
    "monitoring": "m" * 40,
    "email": "e" * 40,
    "calendar": "c" * 40,
    "infra": "i" * 40,
    "compliance": "g" * 40,
    "secops": "s" * 40,
    "assistant": "a" * 40,
    "agents": "n" * 40,
}
KEY = KEYS["kubernetes"]
HUB_KEYS = {f"join_key_{app}": key for app, key in KEYS.items()}


def bind() -> socket.socket:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    return sock


@asynccontextmanager
async def serving(app: FastAPI, sockets: list[socket.socket]):
    server = uvicorn.Server(
        uvicorn.Config(app, log_level="warning", lifespan="on", log_config=None)
    )
    task = asyncio.create_task(server.serve(sockets=sockets))
    while not server.started:
        if task.done():
            task.result()
        await asyncio.sleep(0.02)
    try:
        yield server
    finally:
        server.should_exit = True
        await task


@dataclass
class Split:
    hub: FastAPI
    public: str
    internal: str
    apps: dict[str, str] = field(default_factory=dict)
    servers: dict[str, uvicorn.Server] = field(default_factory=dict)
    session: str | None = None  # the signed-in browser's session secret


@asynccontextmanager
async def split(
    tmp_path,
    kubeconfig: dict | None = None,
    apps=("kubernetes", "monitoring"),
    signed_in: bool = True,
    ui_root=None,
):
    """`signed_in`: requests to the public port without a cookie or bearer carry the session
    of a break-glass administrator, like a signed-in browser."""
    async with AsyncExitStack() as stack:
        config = ""
        if kubeconfig is not None:
            path = tmp_path / "kubeconfig"
            path.write_text(json.dumps(kubeconfig))
            config = str(path)
        public, internal = bind(), bind()
        hub_url = f"http://127.0.0.1:{internal.getsockname()[1]}"
        hub_settings = (
            Settings(data_dir=tmp_path / "hub", kubeconfig=config, in_container=False, **HUB_KEYS)
            if ui_root is None
            else Settings(
                data_dir=tmp_path / "hub",
                kubeconfig=config,
                in_container=False,
                ui_root=ui_root,
                **HUB_KEYS,
            )
        )
        hub = create_hub(hub_settings, internal_port=internal.getsockname()[1])
        browser = SignedIn(hub, public.getsockname()[1])
        await stack.enter_async_context(serving(browser, [public, internal]))
        out = Split(hub, f"http://127.0.0.1:{public.getsockname()[1]}", hub_url)
        if signed_in:
            out.session = browser.secret = await session_for(hub.state.people)
        makers = {
            "kubernetes": create_kubernetes,
            "monitoring": create_monitoring,
            "email": create_email,
            "calendar": create_calendar,
            "infra": create_infra,
            "compliance": create_compliance,
            "secops": create_secops,
            "assistant": create_assistant,
            "agents": create_agents,
        }
        for app_id in apps:
            sock = bind()
            port = sock.getsockname()[1]
            settings = Settings(
                data_dir=tmp_path / app_id,
                kubeconfig="",
                in_container=False,
                join_key=KEYS[app_id],
                hub_url=hub_url,
                app_url=f"http://127.0.0.1:{port}",
                alert_engine=False,
            )
            app = makers[app_id](settings, port=port)
            out.servers[app_id] = await stack.enter_async_context(serving(app, [sock]))
            out.apps[app_id] = f"http://127.0.0.1:{port}"
        for _ in range(200):  # each app's first heartbeat
            if all(hub.state.directory.get(a) is not None for a in apps):
                break
            await asyncio.sleep(0.02)
        yield out
