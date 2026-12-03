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
    assert ("It has no login" in caplog.text) is warns
