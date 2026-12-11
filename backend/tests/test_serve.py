"""SA-4: a bare run listens on this machine only; a container on every interface."""

import logging

import pytest

from omnikrux import serve


@pytest.mark.parametrize(
    ("environ", "host"),
    [
        ({}, "127.0.0.1"),
        ({"OMNIKRUX_IN_CONTAINER": "1"}, "0.0.0.0"),
        ({"OMNIKRUX_LISTEN": "192.168.1.5"}, "192.168.1.5"),
        ({"OMNIKRUX_IN_CONTAINER": "1", "OMNIKRUX_LISTEN": "127.0.0.1"}, "127.0.0.1"),
    ],
)
def test_listen_host(environ, host):
    assert serve.listen_host(environ) == host


@pytest.mark.parametrize(
    ("host", "warns"), [("127.0.0.1", False), ("::1", False), ("0.0.0.0", True)]
)
def test_warns_when_not_loopback(monkeypatch, caplog, host, warns):
    monkeypatch.setenv("OMNIKRUX_LISTEN", host)
    monkeypatch.setattr(serve, "_listen", lambda host, port: None)
    monkeypatch.setattr(serve.asyncio, "run", lambda coro: coro.close())
    with caplog.at_level(logging.WARNING):
        serve.serve(serve.FastAPI(), [8080])
    assert ("can try to sign in" in caplog.text) is warns


def test_a_stop_waits_for_open_requests_only_so_long():
    """CA-40: the lifespan shutdown runs well inside Docker's 10 s before SIGKILL."""
    assert 0 < serve.server_config(serve.FastAPI()).timeout_graceful_shutdown <= 8


async def test_stop_ends_open_streams_and_runs_the_shutdown(monkeypatch):
    """CA-40: an open stream must not hold the stop until Docker kills the process (on Windows
    the stream ends with the stop anyway; on Linux it waits for the grace time)."""
    import asyncio
    import socket
    from contextlib import asynccontextmanager

    import httpx
    from fastapi.responses import StreamingResponse

    monkeypatch.setattr(serve, "GRACE_SECONDS", 1)
    shut_down = asyncio.Event()

    @asynccontextmanager
    async def lifespan(app):
        yield
        shut_down.set()

    app = serve.FastAPI(lifespan=lifespan)

    @app.get("/forever")
    async def forever():
        async def lines():
            while True:
                yield b"line\n"
                await asyncio.sleep(0.05)

        return StreamingResponse(lines())

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    server = serve.uvicorn.Server(serve.server_config(app))
    task = asyncio.create_task(server.serve(sockets=[sock]))
    while not server.started:
        await asyncio.sleep(0.02)
    url = f"http://127.0.0.1:{sock.getsockname()[1]}/forever"
    async with httpx.AsyncClient() as http, http.stream("GET", url) as response:
        await anext(response.aiter_lines())
        server.should_exit = True  # what SIGTERM does
        await asyncio.wait_for(asyncio.shield(task), timeout=10)
    assert shut_down.is_set()
