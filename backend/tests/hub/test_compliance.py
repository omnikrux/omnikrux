"""X49 compliance mode: off by default (the authenticator is optional), turned on only by the
Compliance app through the internal port after a clean scan, then settings 2 to 12 of the G0
report hold; an admin turns it off with a typed confirmation and a reason."""

import asyncio
import json
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from urllib.parse import quote

import httpx
import pytest
from fastapi import HTTPException

from omnikrux.audit.api import keep_floor, keep_setting
from omnikrux.audit.store import AppAuditEntry, AuditEntry, ChainStatus
from omnikrux.clusters.kubeconfig import plain_cluster
from omnikrux.config import Settings
from omnikrux.hub.address import save_address
from omnikrux.hub.compliance import watch_once
from omnikrux.hub.main import create_app
from omnikrux.hub.models import HubSetting
from omnikrux.hub.people.credentials import _code, new_totp_key
from omnikrux.hub.people.gate import SESSION_COOKIE, needs
from omnikrux.hub.people.reset import compliance_off, main
from omnikrux.hub.people.routes import GrantIn
from omnikrux.joinkey import HEADER
from omnikrux.security.identity import HEADER as PERSON
from omnikrux.security.identity import SATISFIES, Grant, Identity
from tests.hub.conftest import INTERNAL, FakeOutside, HubClient
from tests.hub.split import HUB_KEYS
from tests.signin import PASSWORD, PASSWORD_HASH, TOTP_KEY, USERNAME, sign_in

KEY = "g" * 40  # the Compliance app's join key
OFF = {"confirm": "turn off", "reason": "Moving the install to a new cluster"}
VIEWER = [{"role": "viewer", "app": "omnikrux"}]
ADMIN = [{"role": "admin", "app": "omnikrux"}]


def start(tmp_path, base="https://testserver", **extra):
    settings = Settings(
        data_dir=tmp_path,
        kubeconfig="",
        in_container=False,
        **(HUB_KEYS | {"join_key_compliance": KEY}),
        **extra,
    )
    outside = httpx.AsyncClient(transport=httpx.MockTransport(FakeOutside().handle))
    return HubClient(create_app(settings, internal_port=8081, outside_http=outside), base_url=base)


@pytest.fixture
def hub(tmp_path):
    """Signed in as the break-glass administrator, who has an authenticator."""
    with start(tmp_path) as client:
        client.secret = sign_in(client)
        yield client


@pytest.fixture
def plain_hub(tmp_path):
    """Set up through the browser without an authenticator (allowed while off)."""
    with start(tmp_path) as client:
        form = {"code": client.app.state.setup_code, "username": USERNAME, "password": PASSWORD}
        assert client.post("/api/hub/setup", json=form).status_code == 200
        client.secret = client.cookies.get(SESSION_COOKIE)
        yield client


def person(hub, secret: str, ref: str | None = None) -> str:
    """The identity header the hub sends the Compliance app for this session, as it sends it back."""
    people = hub.app.state.people
    identity = hub.run(people.session_identity(secret))
    told = replace(identity.for_app("compliance"), ref=ref or people.ref_of(identity.credential))
    return told.encode()


def turn_on(hub, who: str | None = None, **body):
    """As an install served over HTTPS (here or by a trusted proxy) turns it on."""
    hub.run(save_address(hub.app.state.sessionmaker, "https://omnikrux.example.com"))
    form = {"scan_id": "scan-1", "open_blockers": 0} | body
    headers = {HEADER: KEY, PERSON: who or person(hub, hub.secret)}
    return hub.request("POST", INTERNAL + "/internal/compliance/on", headers=headers, json=form)


def records(hub, action: str) -> list:
    return hub.run(hub.app.state.audit.list(action=action)).records


def titles(hub, secret: str | None = None) -> list[str]:
    cookie = {"cookie": f"{SESSION_COOKIE}={secret or hub.secret}"}
    return [n["title"] for n in hub.get("/api/hub/notices", headers=cookie).json()["notices"]]


def now_code(key: str, ahead: int = 0) -> str:
    return _code(key, int(time.time() // 30) + ahead)


def compliance(hub) -> dict:
    answer = hub.get("/api/hub/compliance")
    assert answer.status_code == 200, answer.text
    return answer.json()


def setting(hub, setting_id: str) -> dict:
    return next(s for s in compliance(hub)["settings"] if s["id"] == setting_id)


def token(hub, name: str, days: int, grants=VIEWER):
    return hub.post(
        "/api/hub/tokens", json={"name": name, "expires_in_days": days, "grants": grants}
    )


def recorder(hub, monkeypatch) -> list:
    """What goes to the default channel: (title, level) of each notify call."""
    sent = []

    async def notify(req, **kwargs):
        sent.append((req.title, req.level))

    monkeypatch.setattr(hub.app.state.notifier, "notify", notify)
    return sent


# Off by default


def test_off_by_default_with_an_optional_authenticator(hub):
    found = compliance(hub)
    assert found["on"] is False
    assert setting(hub, "totp")["value"] == "optional"
    text = json.dumps(found).lower()
    assert "certified" not in text and " compliant" not in text
    assert hub.internal("GET", "/internal/compliance", app="email").json() == {"on": False}
    # The Compliance app reads the facts for the person running a scan: Viewer on OmniKrux.
    headers = {HEADER: KEY, PERSON: person(hub, hub.secret)}
    facts = hub.get(INTERNAL + "/internal/compliance", headers=headers).json()
    assert facts["settings"] == found["settings"] and facts["on"] is False
    checks = {c["id"]: c["value"] for c in facts["checks"]}
    assert checks["request"] == "the internal port" and checks["trusted_proxies"] is False
    assert checks["keep_source"] == "default" and checks["public_address"]
    forged = {HEADER: KEY, PERSON: person(hub, hub.secret, ref="not a ref")}
    assert hub.get(INTERNAL + "/internal/compliance", headers=forged).status_code == 403
    other = hub.internal(
        "GET", "/internal/compliance", app="email", headers={PERSON: headers[PERSON]}
    )
    assert other.json() == {"on": False}  # any other app reads only the switch


def test_setup_and_sign_in_work_with_a_password_only_while_off(plain_hub):
    assert plain_hub.get("/api/hub/people").status_code == 200
    plain_hub.cookies.clear()
    form = {"username": USERNAME, "password": PASSWORD}
    assert plain_hub.post("/api/hub/signin/break-glass", json=form).json() == {"ok": True}
    assert plain_hub.get("/api/hub/me").json()["user"]["totp"] is False


def test_setup_takes_a_key_and_a_code_together_or_neither(tmp_path):
    with start(tmp_path) as client:
        form = {"code": client.app.state.setup_code, "username": USERNAME, "password": PASSWORD}
        answer = client.post("/api/hub/setup", json=form | {"totp_key": new_totp_key()})
        assert answer.status_code == 422


def test_enrolling_an_authenticator_in_settings(plain_hub):
    new = plain_hub.post("/api/hub/me/totp/new").json()
    assert new["otpauth"].startswith("otpauth://totp/")
    wrong = {"totp_key": new["totp_key"], "code": "000000"}
    assert plain_hub.put("/api/hub/me/totp", json=wrong).status_code == 422
    body = {"totp_key": new["totp_key"], "code": now_code(new["totp_key"])}
    assert plain_hub.put("/api/hub/me/totp", json=body).status_code == 200
    assert plain_hub.get("/api/hub/me").json()["user"]["totp"] is True
    # A second one replaces it, and that takes the password again.
    assert plain_hub.put("/api/hub/me/totp", json=body).status_code == 401
    assert [r.outcome for r in records(plain_hub, "totp_enrol")] == ["succeeded"]
    plain_hub.cookies.clear()
    form = {"username": USERNAME, "password": PASSWORD}
    assert plain_hub.post("/api/hub/signin/break-glass", json=form).status_code == 401


# Turning on


def test_only_the_compliance_app_turns_it_on_after_a_clean_scan(hub):
    form = {"scan_id": "scan-1", "open_blockers": 0}
    who = {PERSON: person(hub, hub.secret)}
    other = hub.internal("POST", "/internal/compliance/on", app="email", json=form, headers=who)
    assert other.status_code == 403
    alone = hub.request(
        "POST", INTERNAL + "/internal/compliance/on", headers={HEADER: KEY}, json=form
    )
    assert alone.status_code == 403
    assert turn_on(hub, open_blockers=2).status_code == 409
    assert turn_on(hub, scan_id="").status_code == 422
    assert turn_on(hub, person(hub, hub.secret, ref="not a ref")).status_code == 403
    assert hub.post("/api/hub/compliance/on", json=form).status_code in (404, 405)
    assert compliance(hub)["on"] is False
    answer = turn_on(hub)
    assert answer.status_code == 200, answer.text
    found = compliance(hub)
    assert found["on"] is True and found["scan_id"] == "scan-1"
    assert found["changed_by"] == f"{USERNAME} (break-glass)"
    [record] = records(hub, "compliance_on")
    assert record.actor == f"{USERNAME} (break-glass)" and record.outcome == "succeeded"
    assert record.details["scan_id"] == "scan-1"
    assert turn_on(hub).status_code == 409
    assert "Compliance mode is on (scan scan-1)" in titles(hub)


def test_the_compliance_app_reads_the_facts_alone_for_its_daily_rescan(hub):
    people = hub.app.state.people
    ana = hub.run(people.sso_user("https://idp", "ana", "ana@example.com", "Ana", ["ops"]))
    hub.run(people.add_grant("group", "ops", Grant("admin", "omnikrux")))
    assert token(hub, "ci", 30).status_code == 201
    facts = hub.get(INTERNAL + "/internal/compliance", headers={HEADER: KEY}).json()
    assert {"settings", "checks", "plain_connections", "access"} <= set(facts)
    assert facts["directory"] is None  # no directory read set up
    access = facts["access"]
    assert [(g["subject_kind"], g["subject"], g["role"]) for g in access["grants"]] == [
        ("group", "ops", "admin")
    ]
    [made] = access["tokens"]
    assert made["name"] == "ci" and made["created_by"] and "hash" not in made
    assert ana.id in access["not_seen_90_days"]  # never signed in
    assert access["default_channel_set"] is False
    # Any other app reads only the switch, with a person or without; nobody turns it on alone.
    assert hub.internal("GET", "/internal/compliance", app="email").json() == {"on": False}
    who = {PERSON: person(hub, hub.secret)}
    with_person = hub.internal("GET", "/internal/compliance", app="kubernetes", headers=who)
    assert with_person.json() == {"on": False}
    form = {"scan_id": "scan-1", "open_blockers": 0}
    alone = hub.request(
        "POST", INTERNAL + "/internal/compliance/on", headers={HEADER: KEY}, json=form
    )
    assert alone.status_code == 403


def test_a_service_token_behind_the_scan_cannot_turn_it_on(hub):
    answer = token(hub, "ci", 30, grants=ADMIN)
    assert answer.status_code == 201, answer.text
    people = hub.app.state.people
    identity = hub.run(people.token_identity(answer.json()["token"]))
    ref = people.ref_of(identity.credential)
    told = replace(identity.for_app("compliance"), ref=ref).encode()
    # The person behind the token travels with it: a second approver must be someone else.
    assert identity.owner and Identity.decode(told).owner == identity.owner
    assert turn_on(hub, told).status_code == 403


def test_the_hub_hands_the_compliance_app_a_sealed_ref():
    from types import SimpleNamespace

    from starlette.requests import Request

    from omnikrux.hub.proxy import _forward_headers
    from omnikrux.security.identity import HEADER as TOLD
    from omnikrux.security.identity import SCOPE_KEY, Identity

    caller = Identity("user", "u1", "Ana", "ana", "sso", (), None, ("session", "s1"))
    state = SimpleNamespace(people=SimpleNamespace(ref_of=lambda credential: "sealed"))
    scope = {"type": "http", "headers": [], SCOPE_KEY: caller, "app": SimpleNamespace(state=state)}
    told = {"compliance": "sealed", "calendar": "sealed", "monitoring": "sealed", "infra": None}
    for app_id, ref in told.items():
        headers = dict(
            _forward_headers(Request(scope), SimpleNamespace(id=app_id), "k", skip=set())
        )
        assert Identity.decode(headers[TOLD]).ref == ref


def test_turning_on_needs_an_admin_behind_the_scan(hub):
    people = hub.app.state.people
    user = hub.run(people.sso_user("https://idp", "ana", "ana@example.com", "Ana", []))
    hub.run(people.add_grant("user", user.id, Grant("viewer", "omnikrux")))
    secret = hub.run(people.start_session(user.id, "sso"))
    assert turn_on(hub, person(hub, secret)).status_code == 403


def test_turning_on_caps_long_lived_tokens_to_90_days(hub):
    assert token(hub, "ci", 366).status_code == token(hub, "bot", 30).status_code == 201
    assert turn_on(hub).status_code == 200
    ends = {
        t["name"]: datetime.fromisoformat(t["expires_at"])
        for t in hub.get("/api/hub/tokens").json()
    }
    assert ends["ci"] <= datetime.now(UTC) + timedelta(days=90, minutes=1)
    assert ends["bot"] < ends["ci"]
    [record] = records(hub, "compliance_on")
    assert record.details["tokens_capped"] == ["ci"]


# On: settings 2 to 5


def test_on_an_account_without_an_authenticator_enrols_at_its_next_sign_in(plain_hub):
    assert turn_on(plain_hub).status_code == 200
    assert plain_hub.get("/api/hub/people").status_code == 401  # its session no longer counts
    plain_hub.cookies.clear()
    form = {"username": USERNAME, "password": PASSWORD}
    enrol = plain_hub.post("/api/hub/signin/break-glass", json=form)
    assert enrol.status_code == 200 and SESSION_COOKIE not in enrol.cookies
    key = enrol.json()["enrol"]["totp_key"]
    assert enrol.json()["enrol"]["otpauth"].startswith("otpauth://totp/")
    bad = form | {"totp_key": key, "code": "123456"}
    assert plain_hub.post("/api/hub/signin/break-glass", json=bad).status_code == 401
    good = form | {"totp_key": key, "code": now_code(key)}
    assert plain_hub.post("/api/hub/signin/break-glass", json=good).json() == {"ok": True}
    assert plain_hub.get("/api/hub/people").status_code == 200
    assert [r.outcome for r in records(plain_hub, "totp_enrol")] == ["succeeded"]


def test_on_a_wrong_password_gets_no_enrolment(plain_hub):
    assert turn_on(plain_hub).status_code == 200
    plain_hub.cookies.clear()
    form = {"username": USERNAME, "password": "wrong password!!"}
    assert plain_hub.post("/api/hub/signin/break-glass", json=form).status_code == 401


def test_on_the_session_ceilings_hold(hub):
    assert hub.get("/api/hub/session-settings").json()["idle_minutes"] == 60
    assert turn_on(hub).status_code == 200
    assert hub.get("/api/hub/session-settings").json() == {
        "idle_minutes": 30,
        "absolute_hours": 12,
        "max_idle_minutes": 30,
        "max_absolute_hours": 12,
    }
    for idle, hours in ((60, 12), (30, 13)):
        form = {"idle_minutes": idle, "absolute_hours": hours}
        assert hub.put("/api/hub/session-settings", json=form).status_code == 422
    ok = hub.put("/api/hub/session-settings", json={"idle_minutes": 15, "absolute_hours": 8})
    assert ok.status_code == 200
    hub.app.state.people._clock = lambda: datetime.now(UTC) + timedelta(minutes=16)
    assert hub.get("/api/hub/people").status_code == 401


def test_on_tokens_live_at_most_90_days(hub):
    assert turn_on(hub).status_code == 200
    assert token(hub, "ci", 91).status_code == 422
    assert token(hub, "ci", 90).status_code == 201


# On: settings 6 to 9


def test_on_retention_is_for_ever_or_at_least_400_days(hub):
    state = hub.app.state
    assert hub.put("/api/audit/keep", json={"days": 100}).status_code == 200
    assert turn_on(hub).status_code == 200
    assert hub.get("/api/audit/size").json()["keep_days"] == 400
    assert hub.put("/api/audit/keep", json={"days": 399}).status_code == 422
    assert hub.put("/api/audit/keep", json={"days": 0}).status_code == 200
    env = state.settings.model_copy(update={"audit_keep_days": 120})
    assert hub.run(keep_setting(env, state.sessionmaker)) == (400, "environment")


def test_an_environment_retention_under_the_floor_gets_a_notice_on_turning_on(tmp_path):
    with start(tmp_path, audit_keep_days=120) as client:
        client.secret = sign_in(client)
        assert turn_on(client).status_code == 200
        assert any("kept 400 days" in t for t in titles(client))


def test_on_every_audit_event_is_also_a_json_line_on_stdout(hub, capsys):
    capsys.readouterr()
    hub.put("/api/audit/keep", json={"days": 500})
    assert capsys.readouterr().out == ""  # off: nothing
    assert turn_on(hub).status_code == 200
    on = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line]
    assert [
        e["audit"]["event"] for e in on if e.get("audit", {}).get("action") == "compliance_on"
    ] == [
        "begin",
        "end",
    ]
    hub.put("/api/audit/keep", json={"days": 600})
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line]
    events = [line["audit"] for line in lines if "audit" in line]
    keep = [e for e in events if e["action"] == "audit_keep_change"]
    assert [e["event"] for e in keep] == ["begin", "end"]
    assert all(e["hash"] for e in events)
    assert keep[1]["end_seq"] == keep[0]["seq"] + 1


def test_the_chain_watch_prints_the_head_and_raises_a_break(hub, capsys, monkeypatch):
    state = hub.app.state
    sent = recorder(hub, monkeypatch)
    capsys.readouterr()
    hub.run(watch_once(state, full=True))
    assert sent == [] and capsys.readouterr().out == ""  # off: the watch rests
    assert turn_on(hub).status_code == 200
    capsys.readouterr()
    sent.clear()
    hub.run(watch_once(state, full=False))
    heads = [json.loads(x) for x in capsys.readouterr().out.splitlines() if "chain_head" in x]
    assert heads[0]["chain_head"]["seq"] > 0 and heads[0]["chain_head"]["hash"]
    assert sent == []

    async def check():
        return ChainStatus(intact=False, broken_id=7, checked_at=datetime.now(UTC), good_through=6)

    monkeypatch.setattr(state.audit, "check", check)
    hub.run(watch_once(state, full=True))
    assert sent == [("The audit chain is broken at record 7", "danger")]


def test_on_security_events_go_to_the_default_channel(hub, monkeypatch):
    sent = recorder(hub, monkeypatch)
    assert turn_on(hub).status_code == 200
    token(hub, "root", 30, ADMIN)
    token(hub, "reader", 30)
    hub.put("/api/audit/keep", json={"days": 0})
    hub.cookies.clear()
    form = {"username": USERNAME, "password": PASSWORD, "code": now_code(TOTP_KEY, 1)}
    assert hub.post("/api/hub/signin/break-glass", json=form).status_code == 200
    assert [title for title, _ in sent] == [
        "Compliance mode is on (scan scan-1)",
        "Token root was made with Admin",
        "Audit retention changed to for ever",
        f"Break-glass sign-in by {USERNAME} from testclient",
    ]


def test_off_a_break_glass_sign_in_stays_in_the_bell_only(hub, monkeypatch):
    sent = recorder(hub, monkeypatch)
    hub.cookies.clear()
    form = {"username": USERNAME, "password": PASSWORD, "code": now_code(TOTP_KEY, 1)}
    assert hub.post("/api/hub/signin/break-glass", json=form).status_code == 200
    assert sent == []
    expected = f"Break-glass sign-in by {USERNAME} from testclient"
    assert expected in titles(hub, hub.cookies.get(SESSION_COOKIE))


# On: settings 10 to 12


def test_on_plain_http_refuses_sign_in_and_session_cookies(tmp_path):
    with start(tmp_path, base="http://testserver") as client:
        client.secret = sign_in(client)
        assert turn_on(client).status_code == 200
        assert client.get("/api/hub/people").status_code == 401
        form = {"username": USERNAME, "password": PASSWORD, "code": now_code(TOTP_KEY, 1)}
        refused = client.post("/api/hub/signin/break-glass", json=form)
        assert refused.status_code == 403
        assert refused.json()["detail"]["code"] == "https_required"
        assert "strict-transport-security" not in refused.headers


def test_on_loopback_may_use_plain_http(tmp_path):
    with start(tmp_path, base="http://testserver") as client:
        client.secret = sign_in(client)
        assert turn_on(client).status_code == 200
        client._transport.client = ("127.0.0.1", 50000)  # the same browser, on this machine
        assert client.get("/api/hub/people").status_code == 200


def test_on_plain_http_passes_only_through_a_trusted_proxy_that_says_https(tmp_path):
    with start(tmp_path, base="http://testserver", trusted_proxies=["10.0.0.0/8"]) as client:
        client.secret = sign_in(client)
        assert turn_on(client).status_code == 200
        https = {"x-forwarded-proto": "https"}
        client._transport.client = ("10.1.2.3", 50000)
        assert client.get("/api/hub/people", headers=https).status_code == 200
        assert client.get("/api/hub/people").status_code == 401
        client._transport.client = ("192.0.2.9", 50000)  # not a trusted proxy
        assert client.get("/api/hub/people", headers=https).status_code == 401


def test_a_quoted_true_skips_certificate_checks_too():
    def config(value):
        return {"clusters": [{"cluster": {"insecure-skip-tls-verify": value}}]}

    assert plain_cluster(config("true"), "https://10.0.0.5:6443")
    assert plain_cluster(config(True), "https://far.example")
    assert not plain_cluster(config(False), "https://10.0.0.5:6443")
    assert not plain_cluster(config("true"), "https://127.0.0.1:6443")
    assert plain_cluster(config(False), "http://10.0.0.5:6443")
    assert plain_cluster(config(False), "10.0.0.5:6443")
    assert not plain_cluster(config(False), "http://127.0.0.1:6443")


def test_on_https_answers_carry_hsts(hub):
    assert "strict-transport-security" not in hub.get("/api/hub/me").headers
    assert turn_on(hub).status_code == 200
    assert hub.get("/api/hub/me").headers["strict-transport-security"].startswith("max-age=")


PLAIN_SERVERS = {
    "imap": {"host": "mail.example.com", "port": 143, "security": "none"},
    "smtp": {"host": "mail.example.com", "port": 25, "security": "none"},
}
PLAIN_MAIL = {
    "provider": "imap",
    "address": "ana@example.com",
    "username": "ana",
    "password": "pw",
    **PLAIN_SERVERS,
}
PLAIN_CLUSTER = """
apiVersion: v1
kind: Config
clusters:
- name: far
  cluster: {server: "https://10.0.0.5:6443", insecure-skip-tls-verify: true}
users:
- name: u
  user: {token: abc}
contexts:
- name: far
  context: {cluster: far, user: u}
"""


def test_on_plain_connections_are_refused_for_new_ones_and_listed_for_old_ones(hub):
    store = hub.app.state.accounts.store
    server = {"username": "ana", **PLAIN_SERVERS}
    hub.run(store.upsert_password("imap", "ana@example.com", ["email"], "pw", server, None))
    added = hub.post("/api/clusters/kubeconfig", json={"kubeconfig": PLAIN_CLUSTER})
    assert added.status_code == 200, added.text
    assert turn_on(hub).status_code == 200
    mail = hub.post("/api/hub/accounts/password", json=PLAIN_MAIL)
    assert mail.status_code == 422 and mail.json()["detail"]["code"] == "plain_connection"
    cluster = hub.post("/api/clusters/kubeconfig", json={"kubeconfig": PLAIN_CLUSTER})
    assert cluster.status_code == 422
    assert {(c["kind"], c["name"]) for c in compliance(hub)["plain_connections"]} == {
        ("mail", "ana@example.com"),
        ("cluster", "far"),
    }
    # A Viewer sees only the mail accounts they may use, as /api/hub/accounts shows them.
    people = hub.app.state.people
    bo = hub.run(people.sso_user("https://idp", "bo", "bo@example.com", "Bo", []))
    hub.run(people.add_grant("user", bo.id, Grant("viewer", "omnikrux")))
    cookie = {"cookie": f"{SESSION_COOKIE}={hub.run(people.start_session(bo.id, 'sso'))}"}
    seen = hub.get("/api/hub/compliance", headers=cookie).json()["plain_connections"]
    assert [(c["kind"], c["name"]) for c in seen] == [("cluster", "far")]
    # So does the Compliance app asking for that Viewer; alone, for its re-scan, it sees all.
    secret = cookie["cookie"].split("=", 1)[1]
    asked = {HEADER: KEY, PERSON: person(hub, secret)}
    seen = hub.get(INTERNAL + "/internal/compliance", headers=asked).json()["plain_connections"]
    assert [(c["kind"], c["name"]) for c in seen] == [("cluster", "far")]
    seen = hub.get(INTERNAL + "/internal/compliance", headers={HEADER: KEY}).json()
    assert len(seen["plain_connections"]) == 2


def test_a_local_mail_server_without_encryption_is_not_a_plain_connection(hub):
    assert turn_on(hub).status_code == 200
    local = PLAIN_MAIL | {
        "imap": {"host": "127.0.0.1", "port": 1, "security": "none"},
        "smtp": {"host": "localhost", "port": 1, "security": "none"},
    }
    answer = hub.post("/api/hub/accounts/password/test", json=local)
    assert answer.status_code == 200, answer.text


def test_on_a_key_file_without_an_environment_value_raises_a_notice(tmp_path):
    with start(tmp_path) as client:
        client.secret = sign_in(client)
        assert turn_on(client).status_code == 200
    with start(tmp_path) as client:
        client.secret = sign_in(client)
        assert any("secret key" in t.lower() for t in titles(client))
        assert setting(client, "secret_key")["value"] == "file"


# The compliance read and turning off


def test_the_compliance_read_gives_each_setting_and_the_self_checks(hub):
    assert turn_on(hub).status_code == 200
    found = compliance(hub)
    assert [s["id"] for s in found["settings"]] == [
        "totp",
        "idle_timeout",
        "session_length",
        "token_days",
        "audit_retention",
        "audit_stream",
        "chain_watch",
        "security_events",
        "https",
        "plain_connections",
        "secret_key",
    ]
    assert all(s["title"] and s["on_requires"] for s in found["settings"])
    checks = {c["id"]: c["value"] for c in found["checks"]}
    assert set(checks) == {
        "uid",
        "capabilities",
        "read_only_root",
        "key_source",
        "request",
        "public_address",
        "trusted_proxies",
        "sso",
        "totp",
        "chain",
        "keep_source",
        "last_backup",
        "backup_recent",
        "last_restore_test",
        "restore_test_recent",
    }
    assert checks["request"] == "https" and checks["totp"] is True
    assert checks["sso"] is False and checks["last_backup"] == "none recorded"
    assert checks["chain"] == "intact" and checks["key_source"] == "file"

    async def note_email():
        async with hub.app.state.sessionmaker() as session:
            for action in ("backup", "restore_test"):
                await session.merge(
                    HubSetting(key=f"last_{action}:email", value=recent.isoformat())
                )
            await session.commit()

    async def note():  # as the backup tool notes a finished run (X52)
        async with hub.app.state.sessionmaker() as session:
            session.add(HubSetting(key="last_backup:hub", value=recent.isoformat()))
            session.add(HubSetting(key="last_backup:email", value="2025-01-02T03:04:00+00:00"))
            session.add(HubSetting(key="last_restore_test:hub", value=recent.isoformat()))
            session.add(HubSetting(key="last_backupx:hub", value="not one"))
            session.add(HubSetting(key="last_backup:calendar", value="2025-01-02T03:04:00+00:00"))
            await session.commit()

    assert checks["backup_recent"] is False and checks["restore_test_recent"] is False
    hub.register("email")  # installed, with a database: its backup counts
    hub.register("kubernetes")  # installed, no database of its own: it doesn't
    recent = datetime.now(UTC) - timedelta(days=1)
    hub.run(note())
    checks = {c["id"]: c["value"] for c in compliance(hub)["checks"]}
    assert checks["last_backup"] == f"email 2025-01-02 03:04 UTC, hub {recent:%Y-%m-%d %H:%M} UTC"
    assert checks["backup_recent"] is False  # email's is too old; calendar's is not installed
    assert checks["restore_test_recent"] is False  # email has none
    hub.run(note_email())
    checks = {c["id"]: c["value"] for c in compliance(hub)["checks"]}
    assert checks["backup_recent"] is True and checks["restore_test_recent"] is True


def test_the_shell_turns_it_off_when_nobody_can_sign_in(tmp_path, capsys):
    with start(tmp_path, base="http://testserver") as client:
        client.secret = sign_in(client)
        assert turn_on(client).status_code == 200
        client.cookies.clear()
        form = {"username": USERNAME, "password": PASSWORD, "code": now_code(TOTP_KEY, 1)}
        assert client.post("/api/hub/signin/break-glass", json=form).status_code == 403
        settings = client.app.state.settings
        said: list[str] = []

        def answers(*given):
            replies = iter(given)

            def ask(prompt: str) -> str:
                try:
                    return next(replies)
                except StopIteration:
                    raise EOFError from None  # no terminal, or Ctrl-D

            return ask

        assert client.run(compliance_off(settings, answers("", "turn off"), said.append)) == 1
        assert client.run(compliance_off(settings, answers("x", "off"), said.append)) == 1
        assert main(settings, answers(), said.append, command=compliance_off) == 1  # no input
        assert said == ["Say why. Nothing changed.", "Not confirmed. Nothing changed.",
                        "Cancelled. Nothing changed."]  # fmt: skip
        capsys.readouterr()
        given = answers("Served over plain HTTP by mistake", " Turn Off ")
        assert client.run(compliance_off(settings, given, said.append)) == 0
        streamed = [json.loads(x) for x in capsys.readouterr().out.splitlines() if x]
        assert any(x.get("audit", {}).get("action") == "compliance_off" for x in streamed)
        [record] = records(client, "compliance_off")
        assert record.actor == "shell in the hub container" and record.outcome == "succeeded"
        assert record.details == {"reason": "Served over plain HTTP by mistake"}
        assert client.run(compliance_off(settings, answers(), said.append)) == 1  # already off
    with start(tmp_path, base="http://testserver") as client:  # the restart the shell asks for
        assert client.post("/api/hub/signin/break-glass", json=form).status_code == 200
        assert compliance(client)["changed_by"] == "shell in the hub container"


def test_turning_on_needs_an_https_address(hub):
    form = {"scan_id": "scan-1", "open_blockers": 0}
    headers = {HEADER: KEY, PERSON: person(hub, hub.secret)}

    def on():
        return hub.request("POST", INTERNAL + "/internal/compliance/on", headers=headers, json=form)

    for address in (None, "http://127.0.0.1:9998"):  # the default, and a saved plain one
        hub.run(save_address(hub.app.state.sessionmaker, address))
        answer = on()
        assert answer.status_code == 409 and answer.json()["detail"]["code"] == "https_needed"
    assert compliance(hub)["on"] is False
    hub.run(save_address(hub.app.state.sessionmaker, "https://omnikrux.example.com"))
    assert on().status_code == 200


def test_on_the_default_channel_stays_one_outside_omnikrux(hub):
    store = hub.app.state.notifier.channels
    hook = hub.run(store.add("ntfy", "Phones", {"url": "https://ntfy.example.com/x"}, {}))
    assert hub.post(f"/api/hub/channels/{hook.id}/default").status_code == 200
    assert turn_on(hub).status_code == 200
    builtin = hub.post("/api/hub/channels/ch_omnikrux/default")
    assert builtin.status_code == 409 and builtin.json()["detail"]["code"] == "security_channel"
    assert hub.delete(f"/api/hub/channels/{hook.id}").status_code == 409
    other = hub.run(store.add("ntfy", "Desk", {"url": "https://ntfy.example.com/y"}, {}))
    assert hub.post(f"/api/hub/channels/{other.id}/default").status_code == 200
    assert hub.delete(f"/api/hub/channels/{hook.id}").status_code == 204


def test_turning_off_ends_the_stream_and_warns_even_if_its_record_fails(hub, monkeypatch):
    assert turn_on(hub).status_code == 200
    sent = recorder(hub, monkeypatch)
    people = hub.app.state.people
    save = people.save_compliance

    async def saved_then_failed(value, **kwargs):
        await save(value, **kwargs)
        raise RuntimeError("the record failed after the save")

    monkeypatch.setattr(people, "save_compliance", saved_then_failed)
    with pytest.raises(RuntimeError):
        hub.post("/api/hub/compliance/off", json=OFF)
    assert hub.app.state.audit.stream is False
    assert sent == [(f"Compliance mode was turned off by {USERNAME} (break-glass)", "warning")]


def test_two_turn_ons_at_once_turn_it_on_once(hub):
    hub.run(save_address(hub.app.state.sessionmaker, "https://omnikrux.example.com"))
    people = hub.app.state.people
    save = people.save_compliance
    saves = []

    async def slow(value, **kwargs):
        saves.append(value["on"])
        await asyncio.sleep(0.05)  # the other turn-on arrives meanwhile
        await save(value, **kwargs)

    people.save_compliance = slow
    transport = httpx.ASGITransport(app=hub.app, client=("127.0.0.1", 1))
    headers = {HEADER: KEY, PERSON: person(hub, hub.secret)}
    form = {"scan_id": "scan-1", "open_blockers": 0}

    async def both():
        async with httpx.AsyncClient(transport=transport, base_url=INTERNAL) as client:
            one = client.post("/internal/compliance/on", headers=headers, json=form)
            two = client.post("/internal/compliance/on", headers=headers, json=form)
            return sorted(r.status_code for r in await asyncio.gather(one, two))

    assert hub.run(both()) == [200, 409]
    assert saves == [True]


def test_turning_off_takes_an_admin_a_typed_confirmation_and_a_reason(hub, monkeypatch):
    assert hub.post("/api/hub/compliance/off", json=OFF).status_code == 409  # not on
    assert turn_on(hub).status_code == 200
    sent = recorder(hub, monkeypatch)
    assert hub.post("/api/hub/compliance/off", json=OFF | {"confirm": "off"}).status_code == 422
    assert hub.post("/api/hub/compliance/off", json=OFF | {"reason": " "}).status_code == 422
    answer = hub.post("/api/hub/compliance/off", json=OFF | {"confirm": " Turn Off "})
    assert answer.status_code == 200, answer.text
    assert compliance(hub)["on"] is False
    [record] = records(hub, "compliance_off")
    assert record.details == {"reason": OFF["reason"]}
    assert sent == [(f"Compliance mode was turned off by {USERNAME} (break-glass)", "warning")]
    assert hub.get("/api/hub/session-settings").json()["max_idle_minutes"] == 24 * 60
    assert hub.app.state.audit.stream is False


def test_a_service_token_cannot_turn_it_off(hub):
    assert turn_on(hub).status_code == 200
    made = token(hub, "a", 30, ADMIN)
    bearer = {"authorization": f"Bearer {made.json()['token']}"}
    hub.cookies.clear()
    assert hub.post("/api/hub/compliance/off", json=OFF, headers=bearer).status_code == 403


def test_the_switch_survives_a_restart(tmp_path, capsys):
    with start(tmp_path) as client:
        client.secret = sign_in(client)
        assert turn_on(client).status_code == 200
        entry = AppAuditEntry("hub", "hub", "audit_keep_change", "Setting", "cut off")
        cut = client.run(client.app.state.audit.begin_app(entry))
    capsys.readouterr()
    with start(tmp_path) as client:
        # Streamed from the first record of this start: the change the restart cut off ends.
        lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line]
        ends = [x["audit"] for x in lines if x.get("audit", {}).get("event") == "end"]
        assert any(e["id"] == cut and e["outcome"] == "unknown" for e in ends)
        client.secret = sign_in(client)
        assert compliance(client)["on"] is True
        assert client.app.state.audit.stream is True


def test_a_break_glass_reset_still_works_when_on(plain_hub):
    assert turn_on(plain_hub).status_code == 200
    key = new_totp_key()
    plain_hub.run(plain_hub.app.state.people.reset_break_glass(PASSWORD_HASH, key, 0))
    plain_hub.cookies.clear()
    form = {"username": USERNAME, "password": PASSWORD, "code": now_code(key)}
    assert plain_hub.post("/api/hub/signin/break-glass", json=form).json() == {"ok": True}


def hold(hub, start, app="compliance"):
    key = KEY if app == "compliance" else HUB_KEYS[f"join_key_{app}"]
    return hub.request(
        "POST", INTERNAL + "/internal/compliance/audit-hold", headers={HEADER: key},
        json={"start": start},
    )  # fmt: skip


def test_an_open_audit_period_holds_the_retention(hub):
    assert hold(hub, "2000-01-01", app="email").status_code == 403
    assert turn_on(hub).status_code == 200
    floor = lambda: hub.run(keep_floor(hub.app.state.sessionmaker))
    assert floor() == 400
    started = datetime.now(UTC).date() - timedelta(days=499)
    assert hold(hub, started.isoformat()).status_code == 200
    assert floor() == 500
    assert hold(hub, None).status_code == 200
    assert floor() == 400
    hold(hub, started.isoformat())
    off = hub.post("/api/hub/compliance/off", json=OFF)
    assert off.status_code == 200, off.text
    assert floor() == 500


def test_the_compliance_app_reads_a_periods_records_for_an_auditor(hub):
    today = datetime.now(UTC).date().isoformat()
    path = f"{INTERNAL}/internal/compliance/audit?start={today}&end={today}"
    assert hub.get(path, headers={HEADER: KEY}).status_code == 403  # no person
    headers = {HEADER: KEY, PERSON: person(hub, hub.secret)}
    first = hub.get(path, headers=headers).json()
    assert first["records"] and first["next"] is None and "intact" in first["chain"]
    [record] = records(hub, "audit_export")
    assert record.actor == f"{USERNAME} (break-glass)" and record.outcome == "succeeded"


def test_the_periods_records_come_in_pages(hub, monkeypatch):
    monkeypatch.setattr("omnikrux.hub.compliance.AUDIT_PAGE", 1)
    today = datetime.now(UTC).date().isoformat()
    headers = {HEADER: KEY, PERSON: person(hub, hub.secret)}
    seen, after = [], {}
    while True:
        params = {"start": today, "end": today} | after
        page = hub.get(
            INTERNAL + "/internal/compliance/audit", params=params, headers=headers
        ).json()
        seen += [r["id"] for r in page["records"]]
        if page["next"] is None:
            break
        after = {"after": page["next"]}
    assert seen == sorted(set(seen)) and len(seen) > 1
    assert len(records(hub, "audit_export")) == 1


def test_the_compliance_app_reads_a_periods_changes(hub, monkeypatch):
    audit = hub.app.state.audit
    glass = f"{USERNAME} (break-glass)"

    def change(action, actor, details=None, cluster="c1"):
        entry = AuditEntry(actor, action, cluster, "web", "Deployment", "api", details)
        return hub.run(audit.begin(entry))

    change("scale", glass, {"title": "Scale", "approval": "break-glass, no second person"})
    change("edit", "local", {"approved_by": glass, "request": "req-1"})
    change("shell", glass)  # a session: listed apart, never a change
    change("debug_container", "ana")
    change("port_forward", "ana")  # neither
    hub.run(audit.begin_app(AppAuditEntry("ana", "monitoring", "delete", "dashboard", "x")))
    hub.run(audit.begin_app(AppAuditEntry("token ci", "infra", "infra_apply", "environment",
                                          "prod", {"plan": "plan-1", "approved_by": "x@y"})))  # fmt: skip
    hub.run(audit.begin_app(AppAuditEntry(glass, "infra", "infra_plan", "environment", "prod")))
    hub.run(audit.begin_app(AppAuditEntry("ana", "infra", "infra_protect", "environment", "prod",
                                          {"protected": False})))  # fmt: skip
    today = datetime.now(UTC).date().isoformat()
    path = f"{INTERNAL}/internal/compliance/changes?start={today}&end={today}"
    email = HUB_KEYS["join_key_email"]
    assert hub.get(path, headers={HEADER: email}).status_code == 403
    as_glass = hub.get(path, headers={HEADER: KEY, PERSON: person(hub, hub.secret)})
    assert as_glass.status_code == 200  # break-glass holds Auditor on OmniKrux
    read = hub.get(path, headers={HEADER: KEY}).json()
    one, two, three, four = read["changes"]
    assert (one["action"], one["actor_kind"], one["break_glass"]) == ("scale", "break_glass", True)
    assert (one["cluster_id"], one["namespace"], one["name"], one["approver"]) == (
        "c1",
        "web",
        "api",
        None,
    )
    assert (two["actor_kind"], two["approver"]) == ("local", glass)
    assert (two["request"], two["break_glass"]) == ("req-1", True)
    assert (three["app"], three["plan"], three["actor_kind"]) == ("infra", "plan-1", "unknown")
    assert (four["action"], four["protected"], three["protected"]) == ("infra_protect", False, None)
    assert read["truncated"] is False and "diff" not in one and "details" not in one
    assert [(c["action"], c["actor"]) for c in read["sessions"]] == [
        ("shell", glass),
        ("debug_container", "ana"),
    ]
    assert read["next"] is None
    # paged past CHANGES_PAGE records, or past the bytes a page may hold: every one comes once
    for cap, size in ((2, 1_000_000), (1000, 1)):
        monkeypatch.setattr("omnikrux.hub.compliance.CHANGES_PAGE", cap)
        monkeypatch.setattr("omnikrux.hub.compliance.CHANGES_PAGE_BYTES", size)
        seen, after = [], None
        while True:
            page = hub.get(
                path + (f"&after={quote(after)}" if after else ""), headers={HEADER: KEY}
            ).json()
            assert len(page["changes"] + page["sessions"]) <= cap
            assert page["truncated"] is bool(page["next"])  # an app reading one page says it cut
            seen += [c["id"] for c in page["changes"] + page["sessions"]]
            if not (after := page["next"]):
                break
        assert sorted(seen) == sorted(c["id"] for c in read["changes"] + read["sessions"])
        assert len(seen) == len(set(seen)) == 6
    for cursor in ("nope", quote("2026-01-01T00:00:00+00:00,99999999999999999999")):
        assert hub.get(path + f"&after={cursor}", headers={HEADER: KEY}).status_code == 422
    bad = hub.get(f"{INTERNAL}/internal/compliance/changes?start={today}&end=9999-12-31",
                  headers={HEADER: KEY})  # fmt: skip
    assert bad.status_code == 422


def test_only_compliance_paths_admit_a_member():
    owner = SimpleNamespace(id="compliance")
    directory = SimpleNamespace(owner=lambda path: owner)
    assert needs("GET", "/api/compliance/me", directory) == ("compliance", "member")
    owner.id = "email"
    assert needs("GET", "/api/email/x", directory) == ("email", "viewer")
    assert "member" in SATISFIES["viewer"] and "viewer" not in SATISFIES["member"]
    with pytest.raises(HTTPException):
        GrantIn(role="member", app="email").checked()


def test_changing_one_limit_under_the_ceiling_keeps_the_other_as_saved(hub):
    assert hub.put("/api/hub/session-settings", json={"idle_minutes": 120}).status_code == 200
    assert turn_on(hub).status_code == 200
    ok = hub.put("/api/hub/session-settings", json={"absolute_hours": 8})
    assert ok.status_code == 200 and ok.json()["idle_minutes"] == 30
    assert hub.run(hub.app.state.people.saved_timeouts()) == {
        "idle_minutes": 120,
        "absolute_hours": 8,
    }
