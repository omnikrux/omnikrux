"""Run one OmniKrux process with uvicorn on one or two ports (the hub has a public and an
internal one); `python -m omnikrux.hub`, `python -m omnikrux.kubernetes`, ...."""

import asyncio
import ipaddress
import logging
import os
import socket
from collections.abc import Mapping

import uvicorn
from fastapi import FastAPI

log = logging.getLogger(__name__)
# A stop gives open requests (log and event streams never end on their own) this long, then
# cancels them so the lifespan shutdown still runs before Docker's 10 s SIGKILL.
GRACE_SECONDS = 8


def _listen(host: str, port: int) -> socket.socket:
    sock = socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((host, port))
    sock.listen(2048)
    sock.set_inheritable(True)
    return sock


def listen_host(environ: Mapping[str, str]) -> str:
    """OMNIKRUX_LISTEN, else every interface in a container (its ports are published on
    purpose) and only this machine outside one."""
    default = "0.0.0.0" if environ.get("OMNIKRUX_IN_CONTAINER") else "127.0.0.1"
    return environ.get("OMNIKRUX_LISTEN") or default


def is_loopback(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host.casefold() == "localhost"


CALLBACKS = ("/auth/callback", "/api/hub/signin/callback", "/api/hub/oauth/callback")


class HideCallback(logging.Filter):
    """The ChatGPT sign-in's callback and the sign-in callbacks carry a one-use code in their query, and the audit log's
    filters name people: the access log keeps neither."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) > 2:
            path = str(args[2]).split("?")[0]
            if path.startswith("/ping/"):  # a job's address is a secret
                record.args = (*args[:2], "/ping/...", *args[3:])
            elif path.startswith(("/calendar-feed/", "/shared-board/")):  # so are these links
                record.args = (*args[:2], path[: path.index("/", 1)] + "/...", *args[3:])
            elif path.startswith(CALLBACKS) or path == "/api/audit":
                record.args = (*args[:2], path, *args[3:])
        return True


HIDE_CALLBACK = HideCallback()


def serve(app: FastAPI, ports: list[int]) -> None:
    host = listen_host(os.environ)
    if not is_loopback(host):
        log.warning(
            "OmniKrux listens on %s, port %s. Anyone who can reach these ports can try to sign "
            "in. Publish only the hub's public port, and use HTTPS for any address other than "
            "localhost.",
            host,
            ", ".join(map(str, ports)),
        )
    server = uvicorn.Server(server_config(app))
    sockets = [_listen(host, port) for port in ports]
    asyncio.run(server.serve(sockets=sockets))


def server_config(app: FastAPI) -> uvicorn.Config:
    """The uvicorn command's defaults, with a limit on how long a stop waits for requests.
    No proxy headers here: the hub honours them only from OMNIKRUX_TRUSTED_PROXIES."""
    config = uvicorn.Config(app, timeout_graceful_shutdown=GRACE_SECONDS, proxy_headers=False)
    logging.getLogger("uvicorn.access").addFilter(HIDE_CALLBACK)
    return config
