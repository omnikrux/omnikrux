"""Password accounts (IMAP and SMTP, CalDAV): the hub signs in once before it stores them."""

import hashlib
import socket
import socketserver
import ssl
import threading
from contextlib import contextmanager

import httpx
from sqlalchemy import select

from omnikrux.config import Settings
from omnikrux.hub.models import AccountRecord
from tests.monitoring.fake_receivers import serve_fake_smtp
from tests.monitoring.fakes import _server_ssl, make_tls_material


class _Imap(socketserver.StreamRequestHandler):
    """Just enough IMAP4rev1 for a sign-in check: greeting, CAPABILITY, LOGIN, LOGOUT."""

    def handle(self) -> None:
        self.wfile.write(b"* OK fake IMAP ready\r\n")
        while line := self.rfile.readline():
            tag, _, rest = line.decode().strip().partition(" ")
            verb, _, args = rest.partition(" ")
            verb = verb.upper()
            if verb == "CAPABILITY":
                more = " STARTTLS" if self.server.tls else ""
                self.wfile.write(
                    f"* CAPABILITY IMAP4rev1{more} AUTH=PLAIN\r\n{tag} OK done\r\n".encode()
                )
            elif verb == "STARTTLS":
                self.wfile.write(f"{tag} OK go ahead\r\n".encode())
                secured = self.server.tls.wrap_socket(self.request, server_side=True)
                self.rfile, self.wfile = secured.makefile("rb"), secured.makefile("wb", 0)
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
def fake_imap(tls=None):
    server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _Imap)
    server.daemon_threads = True
    server.logins = []
    server.tls = tls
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
    detail = answer.json()["detail"]
    assert detail["code"] == "auth_failed"
    assert detail["message"].startswith("The server refused the user name or password.")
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
        "message": f"Couldn't connect to 127.0.0.1:{port}. Check the address and the port.",
    }
    assert _rows(hub) == []


def test_unreachable_loopback_in_a_container_says_what_to_type(hub, monkeypatch):
    # X101 work-R3: in a container 127.0.0.1 is OmniKrux itself, not the person's computer
    monkeypatch.setattr("omnikrux.config.get_settings", lambda: Settings(in_container=True))
    port = _closed_port()
    answer = hub.post("/api/hub/accounts/password/test", json=_imap_body(port, port))
    assert answer.json()["receiving"]["message"] == (
        f"Couldn't connect to 127.0.0.1:{port}. Check the address and the port. 127.0.0.1 is OmniKrux's own container, not this computer: to reach this computer, use host.docker.internal."
    )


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


TLS = make_tls_material()
PIN = hashlib.sha256(ssl.PEM_cert_to_DER_cert(TLS.server_cert_pem)).hexdigest()


def _bridge_body(imap_port: int, smtp_port: int, **extra) -> dict:
    body = _imap_body(imap_port, smtp_port, **extra)
    body["imap"]["security"] = body["smtp"]["security"] = "starttls"
    return body


@contextmanager
def _bridge(hub):
    """A Bridge look-alike: IMAP and SMTP behind one self-signed certificate."""
    with (
        _server_ssl(TLS, require_client_cert=False) as context,
        fake_imap(context) as imap,
        hub.portal.wrap_async_context_manager(serve_fake_smtp(TLS)) as smtp,
    ):
        smtp.user, smtp.password = "ana", "right-pass"
        yield imap, smtp


def test_the_hub_shows_the_certificate_a_server_presents(hub):
    with _bridge(hub) as (imap, _):
        server = {"host": "127.0.0.1", "port": imap.server_address[1], "security": "starttls"}
        answer = hub.post(
            "/api/hub/accounts/cert-fingerprint", json={"protocol": "imap", "server": server}
        )
    assert answer.json() == {"sha256": PIN}
    plain = hub.post(
        "/api/hub/accounts/cert-fingerprint",
        json={"protocol": "imap", "server": server | {"security": "none"}},
    )
    assert plain.status_code == 422


def test_a_confirmed_certificate_connects_and_is_kept_encrypted(hub):
    with _bridge(hub) as (imap, smtp):
        body = _bridge_body(imap.server_address[1], smtp.port, cert_sha256=PIN.upper())
        answer = hub.post("/api/hub/accounts/password", json=body)
        assert answer.status_code == 201, answer.text
    assert answer.json()["server"]["pinned"] is True and PIN not in answer.text
    (row,) = _rows(hub)
    assert PIN.encode() not in row.secret_enc
    secret = hub.run(hub.app.state.accounts.store.secret(row.id))
    assert secret["cert_sha256"] == PIN
    lent = hub.run(hub.app.state.accounts.lend(row.id, "hub", "mail.send"))
    assert lent["smtp"]["fingerprint"] == PIN and lent["imap"]["fingerprint"] == PIN
    assert "cert_sha256" not in lent


def test_a_different_certificate_is_refused_and_nothing_is_stored(hub):
    with _bridge(hub) as (imap, smtp):
        body = _bridge_body(imap.server_address[1], smtp.port, cert_sha256="0" * 64)
        answer = hub.post("/api/hub/accounts/password", json=body)
    assert answer.status_code == 422
    assert answer.json()["detail"]["code"] == "cert_changed"
    assert "certificate changed" in answer.json()["detail"]["message"]
    assert _rows(hub) == []


def test_no_fingerprint_keeps_normal_verification(hub):
    with _bridge(hub) as (imap, smtp):
        answer = hub.post(
            "/api/hub/accounts/password", json=_bridge_body(imap.server_address[1], smtp.port)
        )
    assert answer.json()["detail"]["code"] == "tls_failed"
    assert _rows(hub) == []


def test_a_malformed_fingerprint_is_refused(hub):
    answer = hub.post(
        "/api/hub/accounts/password", json=_imap_body(1, 1, cert_sha256="not-a-fingerprint")
    )
    assert answer.json()["detail"]["code"] == "bad_fingerprint"


def test_mx_hosts_come_from_the_hubs_own_lookup(hub):
    asked = []

    async def fake(domain):
        asked.append(domain)
        return ["aspmx.l.google.com"]

    hub.app.state.mx_lookup = fake
    answer = hub.get("/api/hub/accounts/mx", params={"domain": "Example.ORG"})
    assert answer.json() == {"hosts": ["aspmx.l.google.com"]} and asked == ["example.org"]
    assert hub.get("/api/hub/accounts/mx", params={"domain": "not a domain"}).status_code == 422


def test_test_reports_receiving_and_sending_apart_and_stores_nothing(hub):
    with fake_imap() as imap, _smtp(hub) as smtp:
        smtp.reject_auth = True
        answer = hub.post(
            "/api/hub/accounts/password/test", json=_imap_body(imap.server_address[1], smtp.port)
        )
    body = answer.json()
    assert body["receiving"] == {"ok": True, "message": None}
    assert body["sending"]["ok"] is False
    assert body["sending"]["message"].startswith("The server refused the user name or password.")
    assert _rows(hub) == []


def test_a_pin_never_goes_with_an_unencrypted_connection(hub):
    body = _imap_body(1, 1, cert_sha256=PIN)
    for route in ("/api/hub/accounts/password", "/api/hub/accounts/password/test"):
        answer = hub.post(route, json=body)
        assert answer.status_code == 422 and answer.json()["detail"]["code"] == "bad_server"


def test_a_refusal_keeps_the_servers_short_reason_but_no_addresses():
    from omnikrux.hub.accounts.checks import _refused

    assert (
        "ana@example.com"
        not in _refused(b"[AUTHENTICATIONFAILED] ana@example.com bad\nmore").message
    )
    assert _refused(b"[AUTHENTICATIONFAILED] Invalid credentials").message.endswith(
        "AUTHENTICATIONFAILED] Invalid credentials"
    )
    assert _refused(b"").message == "The server refused the user name or password."


def test_a_server_with_no_sign_in_is_accepted_and_says_so(hub):
    with fake_imap() as imap, _smtp(hub) as smtp:
        smtp.offer_auth = False
        body = _imap_body(imap.server_address[1], smtp.port)
        tested = hub.post("/api/hub/accounts/password/test", json=body).json()
        created = hub.post("/api/hub/accounts/password", json=body)
    assert tested["sending"] == {"ok": True, "message": "This server sends without sign-in."}
    assert created.status_code == 201, created.text


def test_http_is_allowed_only_for_the_hubs_own_machine(hub):
    body = {
        "provider": "caldav",
        "address": "ana@example.com",
        "username": "ana",
        "password": "x",
    }
    hub.outside.on("PROPFIND", "http://host.docker.internal:5232/", lambda r: httpx.Response(207))
    ok = hub.post(
        "/api/hub/accounts/password/test",
        json=body | {"caldav": {"url": "http://host.docker.internal:5232/"}},
    )
    assert ok.json()["calendar"]["ok"] is True
    lan = hub.post(
        "/api/hub/accounts/password/test",
        json=body | {"caldav": {"url": "http://192.168.1.5:5232/"}},
    )
    assert lan.status_code == 422 and "host.docker.internal" in lan.json()["detail"]["message"]


def test_a_browser_opening_an_apps_address_lands_in_the_shell(hub):
    html = {"accept": "text/html"}
    for app_id in ("email", "monitoring"):
        answer = hub.get(f"/apps/{app_id}/", headers=html, follow_redirects=False)
        assert answer.status_code == 307 and answer.headers["location"] == f"/#/{app_id}"


def test_metadata_address_is_bad_server(hub):
    body = _imap_body(993, 465)
    body["imap"]["host"] = "169.254.169.254"
    answer = hub.post("/api/hub/accounts/password", json=body)
    assert answer.status_code == 422
    assert answer.json()["detail"]["code"] == "bad_server"
    assert _rows(hub) == []


def test_refused_and_timeout_read_the_same(hub, monkeypatch):
    from omnikrux.hub.accounts import checks

    answers = set()
    for error in (ConnectionRefusedError(), TimeoutError(), OSError("no route")):
        failed = checks._connection_failed(error, "mail.example", 993)
        answers.add((failed.code, failed.message))
    assert answers == {
        ("unreachable", "Couldn't connect to mail.example:993. Check the address and the port.")
    }
