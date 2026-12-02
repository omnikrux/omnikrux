"""Password accounts (IMAP and SMTP, CalDAV): the hub signs in once before it stores them."""

import socket
import socketserver
import threading
from contextlib import contextmanager

import httpx
from sqlalchemy import select

from omnikrux.hub.models import AccountRecord
from tests.monitoring.fake_receivers import serve_fake_smtp


class _Imap(socketserver.StreamRequestHandler):
    """Just enough IMAP4rev1 for a sign-in check: greeting, CAPABILITY, LOGIN, LOGOUT."""

    def handle(self) -> None:
        self.wfile.write(b"* OK fake IMAP ready\r\n")
        for line in self.rfile:
            tag, _, rest = line.decode().strip().partition(" ")
            verb, _, args = rest.partition(" ")
            verb = verb.upper()
            if verb == "CAPABILITY":
                self.wfile.write(f"* CAPABILITY IMAP4rev1 AUTH=PLAIN\r\n{tag} OK done\r\n".encode())
            elif verb == "LOGIN":
                user, password = (part.strip('"') for part in args.split(" ", 1))
                self.server.logins.append(user)
                ok = (user, password) == ("ana", "right-pass")
                self.wfile.write(f"{tag} {'OK' if ok else 'NO'} login\r\n".encode())
            elif verb == "LOGOUT":
                self.wfile.write(f"* BYE\r\n{tag} OK bye\r\n".encode())
                return
            else:
                self.wfile.write(f"{tag} BAD unknown\r\n".encode())


@contextmanager
def fake_imap():
    server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _Imap)
    server.daemon_threads = True
    server.logins = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()


def _closed_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _imap_body(imap_port: int, smtp_port: int, password="right-pass", **extra) -> dict:
    return {
        "provider": "imap",
        "address": "ana@example.com",
        "name": "Home",
        "username": "ana",
        "password": password,
        "imap": {"host": "127.0.0.1", "port": imap_port, "security": "none"},
        "smtp": {"host": "127.0.0.1", "port": smtp_port, "security": "none"},
        **extra,
    }


def _rows(hub):
    async def read():
        async with hub.app.state.sessionmaker() as session:
            return (await session.execute(select(AccountRecord))).scalars().all()

    return hub.run(read())


@contextmanager
def _smtp(hub):
    with hub.portal.wrap_async_context_manager(serve_fake_smtp()) as smtp:
        smtp.user, smtp.password = "ana", "right-pass"
        yield smtp


def test_imap_account_checked_then_stored(hub):
    with fake_imap() as imap, _smtp(hub) as smtp:
        answer = hub.post(
            "/api/hub/accounts/password", json=_imap_body(imap.server_address[1], smtp.port)
        )
    assert answer.status_code == 201, answer.text
    account = answer.json()
    assert account["provider"] == "imap" and account["name"] == "Home"
    assert account["needs"] == ["mail.read", "mail.send"]
    assert account["server"]["imap"] == {
        "host": "127.0.0.1",
        "port": imap.server_address[1],
        "security": "none",
    }
    assert account["server"]["username"] == "ana"
    assert imap.logins == ["ana"]
    assert "right-pass" not in answer.text
    (row,) = _rows(hub)
    assert b"right-pass" not in row.secret_enc
    assert "right-pass" not in hub.get("/api/hub/accounts").text


def test_wrong_password_not_stored(hub):
    with fake_imap() as imap, _smtp(hub) as smtp:
        answer = hub.post(
            "/api/hub/accounts/password",
            json=_imap_body(imap.server_address[1], smtp.port, password="wrong"),
        )
    assert answer.status_code == 422
    assert answer.json()["detail"] == {
        "code": "auth_failed",
        "message": "The server refused the user name or password.",
    }
    assert _rows(hub) == []


def test_smtp_refused_not_stored(hub):
    with fake_imap() as imap, _smtp(hub) as smtp:
        smtp.reject_auth = True
        answer = hub.post(
            "/api/hub/accounts/password", json=_imap_body(imap.server_address[1], smtp.port)
        )
    assert answer.json()["detail"]["code"] == "auth_failed"
    assert _rows(hub) == []


def test_unreachable_server(hub):
    port = _closed_port()
    answer = hub.post("/api/hub/accounts/password", json=_imap_body(port, port))
    assert answer.status_code == 422
    assert answer.json()["detail"] == {
        "code": "unreachable",
        "message": f"Couldn't reach 127.0.0.1:{port}.",
    }
    assert _rows(hub) == []


def test_caldav_checked(hub):
    url = "https://dav.example.com/cal/ana/"
    seen = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        good = (
            request.headers.get("authorization")
            == httpx.BasicAuth("ana", "right-pass")._auth_header
        )
        return httpx.Response(207 if good else 401)

    hub.outside.on("PROPFIND", url, answer)
    body = {
        "provider": "caldav",
        "address": "ana@example.com",
        "username": "ana",
        "caldav": {"url": url},
    }
    refused = hub.post("/api/hub/accounts/password", json=body | {"password": "nope"})
    assert refused.status_code == 422 and refused.json()["detail"]["code"] == "auth_failed"
    created = hub.post("/api/hub/accounts/password", json=body | {"password": "right-pass"})
    assert created.status_code == 201, created.text
    assert created.json()["needs"] == ["calendar"]
    assert created.json()["name"] == "ana@example.com"
    assert seen[-1].headers["depth"] == "0"
    plain = hub.post(
        "/api/hub/accounts/password",
        json=body | {"password": "x", "caldav": {"url": "http://dav.example.com/"}},
    )
    assert plain.json()["detail"]["code"] == "bad_server"
    # The same address again updates the one account.
    hub.post("/api/hub/accounts/password", json=body | {"password": "right-pass", "name": "Cal"})
    (row,) = _rows(hub)
    assert row.name == "Cal"


def test_microsoft_imap_refused(hub):
    for host in ("imap.outlook.com", "outlook.office365.com", "smtp-mail.outlook.com"):
        body = _imap_body(993, 587)
        body["imap"]["host"] = host
        answer = hub.post("/api/hub/accounts/password", json=body)
        assert answer.status_code == 422
        assert answer.json()["detail"] == {
            "code": "use_microsoft_sign_in",
            "message": "Microsoft accounts sign in with Microsoft.",
        }
    assert _rows(hub) == []


def test_imap_needs_both_servers(hub):
    body = _imap_body(993, 587)
    del body["smtp"]
    answer = hub.post("/api/hub/accounts/password", json=body)
    assert answer.json()["detail"]["code"] == "bad_server"


def test_caldav_url_checked(hub):
    body = {"provider": "caldav", "address": "ana@example.com", "username": "ana", "password": "p"}
    inline = hub.post(
        "/api/hub/accounts/password",
        json=body | {"caldav": {"url": "https://ana:secret@dav.example.com/"}},
    )
    assert inline.json()["detail"]["code"] == "bad_server"
    assert "secret" not in inline.text
    url = "https://dav.example.com/moved/"
    hub.outside.on(
        "PROPFIND", url, lambda r: httpx.Response(301, headers={"location": "http://10.0.0.1/"})
    )
    moved = hub.post("/api/hub/accounts/password", json=body | {"caldav": {"url": url}})
    assert moved.json()["detail"]["code"] == "bad_server"
    assert [str(c.url) for c in hub.outside.calls] == [url]  # the redirect was not followed
