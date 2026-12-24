"""Sending (S6d): destinations, events, the queue and the five senders against fake receivers."""

import asyncio
import datetime as dt
import json
import ssl
from contextlib import AsyncExitStack
from dataclasses import dataclass, field

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from fastapi import FastAPI, Request
from sqlalchemy import select

from omnikrux.appkit import HubAnswered
from omnikrux.secops.models import Finding, SiemDestination, SiemLink, SiemQueued
from omnikrux.secops.siem import sending
from omnikrux.secops.siem.senders import sentinel
from tests.hub.split import bind, serving
from tests.secops import fakes
from tests.secops.test_siem import link, wazuh  # noqa: F401 (fixture)

NOW = dt.datetime(2026, 12, 15, 12, 0, tzinfo=dt.UTC)


@dataclass
class Receiver:
    """One fake SIEM: records every request, answers with `status`."""

    got: list[dict] = field(default_factory=list)
    status: int = 200
    base: str = ""

    def app(self) -> FastAPI:
        api = FastAPI()
        rec = self

        @api.post("/{path:path}")
        async def take(path: str, request: Request):
            raw = (await request.body()).decode()
            rec.got.append({"path": path, "auth": request.headers.get("authorization"), "body": raw,
                            "query": dict(request.query_params)})  # fmt: skip
            if rec.status >= 300:
                return __import__("fastapi").Response(status_code=rec.status)
            if path.endswith("oauth2/v2.0/token"):
                return {"access_token": "tok-1"}
            return {"errors": False}

        return api


@pytest.fixture
async def receiver():
    rec = Receiver()
    async with AsyncExitStack() as stack:
        sock = bind()
        rec.base = f"http://127.0.0.1:{sock.getsockname()[1]}"
        await stack.enter_async_context(serving(rec.app(), [sock]))
        yield rec


def finding(i="f1", status="open", severity="high") -> Finding:
    return Finding(id=i, repo_id="r", check_id="x.y", area="images", system="s", severity=severity,
                   title="A finding", path=i, why="w", evidence="e", edits=[], steps="s", status=status,
                   first_seen=NOW, last_seen=NOW, place="web")  # fmt: skip


async def add(client, kind, config, secret, **extra):
    got = await client.post(
        "/api/secops/siem/destinations",
        json={"kind": kind, "name": f"{kind} one", "config": config, "secret": secret, **extra},
    )
    assert got.status_code == 200, got.text
    return got.json()


def splunk(rec):
    return (
        "splunk",
        {"url": rec.base, "sourcetype": "omnikrux:event", "index": "sec"},
        {"token": "sp-secret-1"},
    )


async def queue_of(state, dest_id):
    async with state.sessionmaker() as session:
        return list(await session.scalars(select(SiemQueued).where(SiemQueued.destination_id == dest_id)
                                          .order_by(SiemQueued.id)))  # fmt: skip


class NoHub:
    """Stands in for the hub client: an audit feed and a Wazuh index route."""

    def __init__(self, items=()):
        self.items, self.calls = list(items), []

    async def call(self, method, path, body=None):
        self.calls.append((method, path, body))
        if path.startswith("/internal/secops/audit"):
            after = int(path.split("after=")[1].split("&")[0])
            new = [i for i in self.items if i["id"] > after]
            return {"items": new, "next_after": new[-1]["id"] if new else after}
        if path.endswith("wazuh/index"):
            return {"written": len(body["events"]), "errors": False}
        raise HubAnswered(404, {})


# --- what is typed -----------------------------------------------------------------------------


def test_clean_checks_the_fields():
    cfg, sec = sending.clean("splunk", {"url": "https://s.example:8088/"}, {"token": "t"})
    assert cfg == {"url": "https://s.example:8088", "sourcetype": "omnikrux:event"} and sec == {
        "token": "t"
    }
    for kind, config, secret in [
        ("splunk", {"url": "http://s.example"}, {"token": "t"}),  # plain http to another machine
        ("splunk", {"url": "https://s.example", "x": 1}, {"token": "t"}),  # unknown field
        ("splunk", {"url": "https://s.example"}, {}),  # no token
        ("splunk", {"url": "https://s.example"}, {"token": "a\nb"}),  # a header injection
        (
            "sentinel",
            {
                "tenant_id": "../x",
                "client_id": "c",
                "dce_url": "https://d.example",
                "dcr_immutable_id": "d",
                "stream": "s",
            },
            {"client_secret": "s"},
        ),
        ("syslog", {"host": "h.example", "port": 70000}, {}),
        ("syslog", {"host": "h.example"}, {"client_cert": "c"}),  # a cert with no key
        ("nope", {}, {}),
    ]:
        with pytest.raises(sending.Invalid):
            sending.clean(kind, config, secret)


async def test_destinations_are_admin_only_and_secrets_write_only(sec, app_for, receiver):
    admin = await app_for("admin")
    kind, config, secret = splunk(receiver)
    made = await add(admin, kind, config, secret)
    assert made["secret_set"] is True and "sp-secret-1" not in json.dumps(made)
    assert sec.hub.events[0] == "audit:secops_siem_destination_add"  # the record came first
    for role in ("viewer", "operator"):
        other = await app_for(role)
        assert (await other.get("/api/secops/siem/destinations")).status_code == 200
        assert (
            await other.post("/api/secops/siem/destinations", json={"kind": "wazuh", "name": "w"})
        ).status_code == 403
        assert (
            await other.delete(f"/api/secops/siem/destinations/{made['id']}")
        ).status_code == 403
        assert (
            await other.post(f"/api/secops/siem/destinations/{made['id']}/test")
        ).status_code == 403
    assert "sp-secret-1" not in (await admin.get("/api/secops/siem/destinations")).text
    changed = await admin.patch(
        f"/api/secops/siem/destinations/{made['id']}",
        json={"name": "Renamed", "config": {"index": "other"}},
    )
    assert changed.json()["name"] == "Renamed" and changed.json()["config"]["index"] == "other"
    async with sec.state.sessionmaker() as session:  # the secret kept, still encrypted
        row = await session.get(SiemDestination, made["id"])
        assert (
            sending.unseal(sec.state, row) == {"token": "sp-secret-1"}
            and b"sp-secret-1" not in row.secret
        )
    assert (await admin.delete(f"/api/secops/siem/destinations/{made['id']}")).status_code == 200
    assert (await admin.get("/api/secops/siem/destinations")).json()["items"] == []


async def test_no_audit_means_no_destination(sec, app_for, receiver):
    sec.hub.audit_down = True
    admin = await app_for("admin")
    kind, config, secret = splunk(receiver)
    got = await admin.post(
        "/api/secops/siem/destinations",
        json={"kind": kind, "name": "n", "config": config, "secret": secret},
    )
    assert got.status_code == 503
    assert (await admin.get("/api/secops/siem/destinations")).json()["items"] == []


# --- the senders -------------------------------------------------------------------------------


async def test_splunk_test_event(sec, app_for, receiver):
    admin = await app_for("admin")
    made = await add(admin, *splunk(receiver))
    got = (await admin.post(f"/api/secops/siem/destinations/{made['id']}/test")).json()
    assert got == {"ok": True, "error": None}
    hit = receiver.got[0]
    row = json.loads(hit["body"])
    assert hit["path"] == "services/collector/event" and hit["auth"] == "Splunk sp-secret-1"
    assert (
        row["index"] == "sec"
        and row["event"]["type"] == "test"
        and row["sourcetype"] == "omnikrux:event"
    )


async def test_elastic_and_sentinel_test_events(sec, app_for, receiver, monkeypatch):
    admin = await app_for("admin")
    e = await add(
        admin,
        "elastic",
        {"url": receiver.base, "data_stream": "logs-omnikrux-default"},
        {"api_key": "es-key"},
    )
    assert (await admin.post(f"/api/secops/siem/destinations/{e['id']}/test")).json()["ok"] is True
    hit = receiver.got[-1]
    lines = [json.loads(x) for x in hit["body"].splitlines()]
    assert hit["path"] == "logs-omnikrux-default/_bulk" and hit["auth"] == "ApiKey es-key"
    assert list(lines[0]["create"]) == ["_id"] and len(lines[0]["create"]["_id"]) == 64
    assert lines[1]["observer"]["vendor"] == "OmniKrux"
    monkeypatch.setattr(sentinel, "LOGIN", receiver.base)
    s = await add(
        admin,
        "sentinel",
        {
            "tenant_id": "t-1",
            "client_id": "c-1",
            "dce_url": receiver.base,
            "dcr_immutable_id": "dcr-1",
            "stream": "Custom-Omnikrux_CL",
        },
        {"client_secret": "cs-1"},
    )
    assert (await admin.post(f"/api/secops/siem/destinations/{s['id']}/test")).json()["ok"] is True
    token, push = receiver.got[-2:]
    assert "client_secret=cs-1" in token["body"] and token["path"] == "t-1/oauth2/v2.0/token"
    assert push["path"] == "dataCollectionRules/dcr-1/streams/Custom-Omnikrux_CL"
    assert push["auth"] == "Bearer tok-1" and json.loads(push["body"])[0]["Type"] == "test"


async def test_an_error_is_a_plain_sentence(sec, app_for, receiver):
    admin = await app_for("admin")
    made = await add(admin, *splunk(receiver))
    receiver.status = 403
    got = (await admin.post(f"/api/secops/siem/destinations/{made['id']}/test")).json()
    assert got == {"ok": False, "error": "The Splunk refused the login."}
    assert sec.hub.finished[-1]["outcome"] == "failed"  # the audit record says it failed
    receiver.status = 500
    assert (
        "status 500"
        in (await admin.post(f"/api/secops/siem/destinations/{made['id']}/test")).json()["error"]
    )


def pki(tmp_path):
    """A CA and a server certificate for 127.0.0.1."""
    import ipaddress

    now = dt.datetime.now(dt.UTC)

    def name(cn):
        return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])

    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca = (
        x509.CertificateBuilder()
        .subject_name(name("ca"))
        .issuer_name(name("ca"))
        .public_key(ca_key.public_key())
        .serial_number(1)
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), True)
        .sign(ca_key, hashes.SHA256())
    )
    key = ec.generate_private_key(ec.SECP256R1())
    cert = (
        x509.CertificateBuilder()
        .subject_name(name("srv"))
        .issuer_name(name("ca"))
        .public_key(key.public_key())
        .serial_number(2)
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), False
        )
        .sign(ca_key, hashes.SHA256())
    )
    pem = serialization.Encoding.PEM
    (tmp_path / "srv.pem").write_bytes(cert.public_bytes(pem))
    (tmp_path / "srv.key").write_bytes(
        key.private_bytes(pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    return ca.public_bytes(pem).decode()


async def test_syslog_over_tls_with_octet_counting(sec, app_for, tmp_path):
    ca = pki(tmp_path)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(tmp_path / "srv.pem", tmp_path / "srv.key")
    received = []

    async def handle(r, w):
        received.append(await r.read())
        w.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0, ssl=ctx)
    port = server.sockets[0].getsockname()[1]
    admin = await app_for("admin")
    made = await add(admin, "syslog", {"host": "127.0.0.1", "port": port, "ca_pem": ca}, {})
    got = (await admin.post(f"/api/secops/siem/destinations/{made['id']}/test")).json()
    assert got == {"ok": True, "error": None}
    for _ in range(100):
        if received:
            break
        await asyncio.sleep(0.02)
    server.close()
    size, _, msg = received[0].partition(b" ")
    assert int(size) == len(msg) and msg.startswith(b"<110>1 ") and b'"type":"test"' in msg
    # without the CA the server is not trusted, and nothing is skipped
    bad = await add(admin, "syslog", {"host": "127.0.0.1", "port": port}, {})
    server = await asyncio.start_server(handle, "127.0.0.1", port, ssl=ctx)
    err = (await admin.post(f"/api/secops/siem/destinations/{bad['id']}/test")).json()
    server.close()
    assert err["ok"] is False and "not trusted" in err["error"]


async def test_wazuh_linked_writes_to_the_indexer_installed_goes_through_kubernetes(
    sec, app_for, receiver
):
    admin = await app_for("admin")
    made = await add(admin, "wazuh", {}, {})
    assert (
        "no Wazuh"
        in (await admin.post(f"/api/secops/siem/destinations/{made['id']}/test")).json()["error"]
    )
    async with sec.state.sessionmaker() as session:
        session.add(
            SiemLink(
                id="wazuh",
                mode="linked",
                manager_url=receiver.base,
                manager_user="u",
                manager_password=sec.state.box.encrypt(b"p"),
                indexer_url=receiver.base,
                indexer_user="admin",
                indexer_password=sec.state.box.encrypt(b"ipass"),
                created_by="t",
            )
        )
        await session.commit()
    assert (await admin.post(f"/api/secops/siem/destinations/{made['id']}/test")).json()[
        "ok"
    ] is True
    hit = receiver.got[-1]
    head = json.loads(hit["body"].splitlines()[0])
    assert hit["path"] == "_bulk" and head["create"]["_index"].startswith("omnikrux-events-")
    assert len(head["create"]["_id"]) == 64
    async with sec.state.sessionmaker() as session:
        link = await session.get(SiemLink, "wazuh")
        link.mode, link.cluster_id = "installed", "c1"
        await session.commit()
    sec.state.hub = hub = NoHub()
    assert (await admin.post(f"/api/secops/siem/destinations/{made['id']}/test")).json()[
        "ok"
    ] is True
    assert hub.calls[-1][1].endswith("wazuh/index") and hub.calls[-1][2]["cluster_id"] == "c1"


# --- events and the queue ----------------------------------------------------------------------


async def test_with_no_destination_findings_are_read_once_a_minute(sec, monkeypatch):
    reads = []
    real = sending.finding_events

    async def counted(state, session):
        reads.append(1)
        return await real(state, session)

    monkeypatch.setattr(sending, "finding_events", counted)
    await sending.cycle(sec.state)
    await sending.cycle(sec.state)
    assert len(reads) == 1


async def test_only_changes_are_sent(sec, app_for, receiver):
    admin = await app_for("admin")
    made = await add(admin, *splunk(receiver), send={"findings": True, "audit": False})
    state = sec.state
    async with state.sessionmaker() as session:
        session.add(finding("old"))
        await session.commit()
    await sending.cycle(state)  # the first pass only remembers what is there
    assert receiver.got == []
    async with state.sessionmaker() as session:
        session.add(finding("f1"))
        await session.commit()
    await sending.cycle(state)
    events = [json.loads(x)["event"] for x in receiver.got[-1]["body"].splitlines()]
    assert [(e["id"], e["change"], e["type"]) for e in events] == [("f1", "new", "finding")]
    assert events[0]["url"] == "/api/secops/findings/f1" and events[0]["severity"] == "high"
    await sending.cycle(state)  # nothing changed: nothing sent
    assert len(receiver.got) == 1
    for status, change in (("accepted", "accepted"), ("open", "reopened"), ("fixed", "fixed")):
        async with state.sessionmaker() as session:
            (await session.get(Finding, "f1")).status = status
            await session.commit()
        await sending.cycle(state)
        assert json.loads(receiver.got[-1]["body"].splitlines()[0])["event"]["change"] == change
    async with state.sessionmaker() as session:
        (await session.get(Finding, "f1")).severity = "low"
        await session.commit()
    await sending.cycle(state)
    assert json.loads(receiver.got[-1]["body"].splitlines()[0])["event"]["change"] == "changed"
    assert (await admin.get("/api/secops/siem/destinations")).json()["items"][0]["state"][
        "last_sent_at"
    ]
    assert made["state"]["queued"] == 0


async def test_audit_records_arrive_once_and_start_from_now(sec, app_for, receiver):
    admin = await app_for("admin")
    await add(admin, *splunk(receiver), send={"findings": False, "audit": True})
    rec = {
        "at": NOW.isoformat(),
        "app": "kubernetes",
        "actor": "ada",
        "action": "scale",
        "target": {"n": 1},
        "outcome": "succeeded",
        "detail": {},
    }
    sec.state.hub = hub = NoHub([{"id": 1, **rec}, {"id": 2, **rec}])
    writable, call = [], hub.call

    async def watched(method, path, body=None):
        writable.append(fakes.can_write(sec.state))
        return await call(method, path, body)

    hub.call = watched
    await sending.cycle(sec.state)  # no cursor yet: the history is not sent
    assert receiver.got == [] and writable and all(writable)  # the hub is asked with no write open
    hub.items.append({"id": 3, **rec, "action": "restart"})
    await sending.cycle(sec.state)
    sent = [json.loads(x)["event"] for x in receiver.got[-1]["body"].splitlines()]
    assert [(e["id"], e["type"], e["action"]) for e in sent] == [(3, "audit", "restart")]
    await sending.cycle(sec.state)
    assert len(receiver.got) == 1


async def test_a_receiver_that_is_down_keeps_the_queue_and_backs_off(sec, app_for, receiver):
    admin = await app_for("admin")
    made = await add(admin, *splunk(receiver), send={"findings": True, "audit": False})
    state = sec.state
    await sending.cycle(state)
    receiver.status = 500
    async with state.sessionmaker() as session:
        session.add_all([finding("a"), finding("b")])
        await session.commit()
    await sending.cycle(state)
    shown = (await admin.get("/api/secops/siem/destinations")).json()["items"][0]["state"]
    assert (
        shown["queued"] == 2
        and "status 500" in shown["last_error"]
        and shown["last_sent_at"] is None
    )
    async with state.sessionmaker() as session:
        row = await session.get(SiemDestination, made["id"])
        first = sending.utc(row.retry_at) - state.clock()
        assert row.fails == 1 and dt.timedelta(seconds=25) < first <= dt.timedelta(seconds=30)
    calls = len(receiver.got)
    await sending.cycle(state)  # not due yet: no call
    assert len(receiver.got) == calls
    receiver.status = 200
    async with state.sessionmaker() as session:
        (await session.get(SiemDestination, made["id"])).retry_at = None
        await session.commit()
    await sending.cycle(state)
    assert await queue_of(state, made["id"]) == []
    async with state.sessionmaker() as session:
        row = await session.get(SiemDestination, made["id"])
        assert row.fails == 0 and row.last_error is None and row.last_sent_at is not None


async def test_the_queue_keeps_seven_days_or_a_limit_and_counts_what_it_drops(
    sec, app_for, receiver, monkeypatch
):
    admin = await app_for("admin")
    made = await add(admin, *splunk(receiver))
    state = sec.state
    receiver.status = 500
    monkeypatch.setattr(sending, "QUEUE_MAX", 3)
    async with state.sessionmaker() as session:
        for i in range(5):
            session.add(
                SiemQueued(
                    destination_id=made["id"],
                    at=state.clock(),
                    event={"type": "audit", "at": NOW.isoformat(), "n": i},
                )
            )
        session.add(
            SiemQueued(
                destination_id=made["id"],
                at=state.clock() - dt.timedelta(days=8),
                event={"n": "old"},
            )
        )
        await session.commit()
    await sending.cycle(state)
    left = await queue_of(state, made["id"])
    assert [q.event["n"] for q in left] == [2, 3, 4]  # the oldest go first
    shown = (await admin.get("/api/secops/siem/destinations")).json()["items"][0]["state"]
    assert shown["dropped"] == 3 and shown["queued"] == 3


async def test_a_disabled_destination_gets_nothing(sec, app_for, receiver):
    admin = await app_for("admin")
    await add(admin, *splunk(receiver), enabled=False, send={"findings": True, "audit": False})
    await sending.cycle(sec.state)
    async with sec.state.sessionmaker() as session:
        session.add(finding("z"))
        await session.commit()
    await sending.cycle(sec.state)
    assert receiver.got == []


async def test_many_failures_do_not_break_the_backoff(sec, app_for, receiver):
    admin = await app_for("admin")
    made = await add(admin, *splunk(receiver), send={"findings": True, "audit": False})
    state = sec.state
    await sending.cycle(state)
    receiver.status = 500
    async with state.sessionmaker() as session:
        session.add(finding("a"))
        (await session.get(SiemDestination, made["id"])).fails = 50
        await session.commit()
    await sending.cycle(state)
    async with state.sessionmaker() as session:
        row = await session.get(SiemDestination, made["id"])
        wait = sending.utc(row.retry_at) - state.clock()
        assert row.fails == 51 and sending.BACKOFF_MAX - wait < dt.timedelta(seconds=5)


async def test_a_batch_the_receiver_refuses_is_dropped_and_counted(sec, app_for, receiver):
    admin = await app_for("admin")
    made = await add(admin, *splunk(receiver), send={"findings": True, "audit": False})
    state = sec.state
    await sending.cycle(state)
    receiver.status = 422
    async with state.sessionmaker() as session:
        session.add_all([finding("a"), finding("b")])
        await session.commit()
    await sending.cycle(state)
    assert await queue_of(state, made["id"]) == []
    async with state.sessionmaker() as session:
        row = await session.get(SiemDestination, made["id"])
        assert row.dropped == 2 and row.fails == 0 and "refused" in row.last_error


async def test_a_new_address_needs_the_secret_again(sec, app_for, receiver):
    admin = await app_for("admin")
    made = await add(admin, *splunk(receiver))
    url = f"/api/secops/siem/destinations/{made['id']}"
    moved = {"url": "http://127.0.0.1:1"}
    assert (await admin.patch(url, json={"config": moved})).status_code == 422
    ok = await admin.patch(url, json={"config": moved, "secret": {"token": "sp-secret-2"}})
    assert ok.status_code == 200 and ok.json()["config"]["url"] == moved["url"]


async def test_a_refusal_in_the_first_half_of_a_split_batch_still_sends_the_second():
    from omnikrux.secops.siem.senders import Rejected, TooBig

    got: list[int] = []

    async def send(dest, events):
        if len(events) > 2:
            raise TooBig("too big")
        if any(e["n"] == 1 for e in events):
            raise Rejected("wrong field type")
        got.extend(e["n"] for e in events)

    with pytest.raises(Rejected) as caught:
        await sending.push(send, None, [{"n": i} for i in (1, 2, 3, 4)])
    assert got == [3, 4]
    assert caught.value.count == 2 and "wrong field type" in str(caught.value)


def test_an_event_sent_again_is_stored_once_and_a_busy_item_still_retries():
    import json as _json

    from omnikrux.secops.siem.senders import SendError, bulk_check, doc_id

    assert doc_id({"a": 1, "b": 2}) == doc_id({"b": 2, "a": 1}) != doc_id({"a": 1})

    def answer(*codes):
        return _json.dumps({"errors": True, "items": [{"create": {"status": c}} for c in codes]})

    bulk_check(answer(201, 409, 409).encode(), "Elastic")  # the earlier try stored them
    with pytest.raises(SendError) as busy:
        bulk_check(answer(201, 409, 429).encode(), "Elastic")
    assert "busy" in str(busy.value)


async def test_removing_the_wazuh_link_keeps_the_place_of_sending(sec, app_for, receiver, wazuh):  # noqa: F811
    admin = await app_for("admin")
    await add(admin, *splunk(receiver), send={"findings": False, "audit": True})
    await link(admin, wazuh)
    rec = {"at": NOW.isoformat(), "app": "secops", "actor": "ada", "action": "unlink",
           "target": {}, "outcome": "succeeded", "detail": {}}  # fmt: skip
    hub, feed = sec.state.hub, NoHub([{"id": 1, **rec}])
    sec.state.hub = feed
    await sending.cycle(sec.state)  # the cursor moves to record 1
    sec.state.hub = hub
    assert (await admin.delete("/api/secops/siem/link")).status_code == 200
    sec.state.hub = feed
    feed.items.append({"id": 2, **rec})
    await sending.cycle(sec.state)
    assert [json.loads(x)["event"]["id"] for x in receiver.got[-1]["body"].splitlines()] == [2]
