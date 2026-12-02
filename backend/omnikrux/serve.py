"""Run one OmniKrux process with uvicorn on one or two ports (the hub has a public and an
internal one); `python -m omnikrux.hub`, `python -m omnikrux.kubernetes`, ...."""

import asyncio
import os
import socket

import uvicorn
from fastapi import FastAPI


def _listen(host: str, port: int) -> socket.socket:
    sock = socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((host, port))
    sock.listen(2048)
    sock.set_inheritable(True)
    return sock


def serve(app: FastAPI, ports: list[int]) -> None:
    host = os.environ.get("OMNIKRUX_LISTEN", "0.0.0.0")
    config = uvicorn.Config(app)  # the same defaults as the uvicorn command
    server = uvicorn.Server(config)
    sockets = [_listen(host, port) for port in ports]
    asyncio.run(server.serve(sockets=sockets))
