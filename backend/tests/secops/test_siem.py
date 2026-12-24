"""The SIEM (S6c): the link, the readers, hosts and coverage, log sources, findings and the plan
requests forwarded to Kubernetes and Cloud."""

from contextlib import AsyncExitStack
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI, Request
from sqlalchemy import select

from omnikrux.secops.models import Finding, Scan, SiemState
from omnikrux.secops.rules import siem as rules
from omnikrux.secops.siem import hosts, plans, scan
from omnikrux.secops.siem.wazuh import SiemError
from tests.hub.split import bind, serving
from tests.secops.conftest import connect
from tests.secops.test_clusters import scan_all

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)


def ago(**kw) -> str:
    return (NOW - timedelta(**kw)).isoformat()


def agent(i, name, ip, status="active", seen=None):
    return {"id": i, "name": name, "ip": ip, "status": status, "os": "Ubuntu", "version": "4.14.11",
            "group": "default", "last_keep_alive": seen or ago(minutes=1)}  # fmt: skip


def alert(agent_id, rule, level, when=None, name="web-1"):
    return {"id": f"{agent_id}-{rule}", "timestamp": when or ago(hours=1), "level": level, "rule_id": rule,
            "description": f"rule {rule}", "agent": {"id": agent_id, "name": name, "ip": "10.0.0.5"},
            "location": "journald"}  # fmt: skip


def vm(i, name, ip):
    return {"id": i, "account_id": "123", "account_name": "prod", "provider": "aws", "name": name,
            "region": "eu-west-1", "state": "running", "private_ips": [ip], "public_ips": [],
            "os": "linux", "os_detail": "", "one_click": True, "why_not": None}  # fmt: skip


# --- pure rules -------------------------------------------------------------------------------


def test_levels():
    assert [rules.level_name(n) for n in (3, 7, 11, 12, 14, 15)] == [
        "low", "medium", "medium", "high", "high", "critical"]  # fmt: skip


def test_one_alert_finding_per_agent_and_rule():
    got = rules.check_alerts([alert("001", "5710", 12), alert("001", "5710", 15), alert("001", "5710", 3),
                              alert("002", "5710", 12), alert("001", "100", 9)])  # fmt: skip
    assert sorted(h.path for h in got) == ["001:5710", "002:5710"]
    assert {h.path: h.severity for h in got} == {"001:5710": "critical", "002:5710": "high"}


def test_agents_and_uncovered_wait_a_day():
    def parse(t):
        return datetime.fromisoformat(t)

    old, new = (
        agent("1", "a", "1.1.1.1", "disconnected", ago(hours=30)),
        agent("2", "b", "1.1.1.2", "disconnected", ago(hours=2)),
    )
    assert [h.path for h in rules.check_agents([old, new], NOW, parse)] == ["1"]
    rows = [
        {"key": "vm:1:a", "name": "a", "provider": "aws"},
        {"key": "vm:1:b", "name": "b", "provider": "aws"},
    ]
    seen = {"vm:1:a": NOW - timedelta(hours=25), "vm:1:b": NOW - timedelta(hours=1)}
    assert [h.path for h in rules.check_uncovered(rows, seen, NOW)] == ["vm:1:a"]
    silent = [{"id": "s1", "name": "n", "place": "p", "state": "silent", "last_event": "x"},
              {"id": "s2", "name": "n", "place": "p", "state": "waiting", "last_event": None}]  # fmt: skip
    assert [h.path for h in rules.check_sources(silent)] == ["s1"]


def test_matching_prefers_the_address_then_the_short_name():
    machines = [{"key": "k1", "name": "web-1.corp", "ips": ["10.0.0.5"]}, {"key": "k2", "name": "db-1", "ips": []},
                {"key": "k3", "name": "none", "ips": []}]  # fmt: skip
    agents = [agent("001", "other", "10.0.0.5"), agent("002", "DB-1.local", "any")]
    got = {m["key"]: (a or {}).get("id") for m, a in hosts.match(machines, agents)}
    assert got == {"k1": "001", "k2": "002", "k3": None}


def test_install_command_and_its_checks():
    deb = plans.install_command("linux-deb", "siem.example.com", "web", True)
    assert (
        "https://packages.wazuh.com/" in deb
        and "4.14.11" in deb
        and "WAZUH_MANAGER='siem.example.com'" in deb
    )
    assert "<enrollment password>" in deb
    assert "msiexec" in plans.install_command("windows", "10.0.0.1", "default", False)
    for bad in ("a;rm -rf /", "x y", "", None):
        with pytest.raises(Exception):  # noqa: B017 (an HTTPException)
            plans.checked_address(bad)


# --- a Wazuh on loopback ----------------------------------------------------------------------


def wazuh_app(w: dict) -> FastAPI:
    api = FastAPI()

    @api.post("/security/user/authenticate")
    async def auth(request: Request):
        from fastapi.responses import PlainTextResponse

        if not w.get("login_ok", True):
            from fastapi import HTTPException

            raise HTTPException(401)
        return PlainTextResponse("jwt-token")

    @api.get("/")
    async def root():
        return {"data": {"api_version": "4.14.11"}}

    @api.get("/agents")
    async def agents():
        items = [{"id": a["id"], "name": a["name"], "ip": a["ip"], "status": a["status"], "os": {"name": a["os"]},
                  "version": a["version"], "group": [a["group"]], "lastKeepAlive": a["last_keep_alive"]}
                 for a in w["agents"]]  # fmt: skip
        return {"data": {"affected_items": items, "total_affected_items": len(items)}}

    @api.post("/wazuh-alerts-*/_search")
    async def search(request: Request):
        body = await request.json()
        if body["size"] == 0:
            return {"aggregations": w.get("aggs", {})}
        floor = body["query"]["bool"]["must"][1]["range"]["rule.level"]["gte"]
        agent_term = next(
            (m["term"]["agent.id"] for m in body["query"]["bool"]["must"] if "term" in m), None
        )
        hits = [{"_id": a["id"], "_source": {"timestamp": a["timestamp"], "rule": {"id": a["rule_id"], "level": a["level"],
                 "description": a["description"]}, "agent": a["agent"], "location": a["location"],
                 "full_log": "SECRET LOG TEXT", "data": {"x": 1}}}
                for a in w["alerts"] if a["level"] >= floor and agent_term in (None, a["agent"]["id"])]  # fmt: skip
        return {"hits": {"hits": hits}}

    return api


@pytest.fixture
async def wazuh():
    w: dict = {"agents": [], "alerts": [], "aggs": {}}
    async with AsyncExitStack() as stack:
        sock = bind()
        await stack.enter_async_context(serving(wazuh_app(w), [sock]))
        w["url"] = f"http://127.0.0.1:{sock.getsockname()[1]}"
        yield w


def body(w, **extra):
    return {"manager_url": w["url"], "manager_user": "wazuh-wui", "manager_password": "m-pass-1",
            "indexer_url": w["url"], "indexer_user": "admin", "indexer_password": "i-pass-1", **extra}  # fmt: skip


async def link(client, w, **extra):
    got = await client.put("/api/secops/siem/link", json=body(w, **extra))
    assert got.status_code == 200, got.text
    return got.json()


async def scan_row(state):
    async with state.sessionmaker() as session:
        session.add(
            Scan(id="s1", connection_id="", started_at=NOW, started_by="t", state="running")
        )
        await session.commit()


# --- the link ---------------------------------------------------------------------------------


async def test_no_siem_shows_no_numbers(sec, app_for):
    client = await app_for("viewer")
    got = (await client.get("/api/secops/siem")).json()
    assert got == {
        "mode": "none",
        "wazuh": None,
        "agent_address": None,
        "coverage": None,
        "sources": None,
    }
    assert (await client.get("/api/secops/siem/hosts")).json()["items"] == []


async def test_looking_for_wazuh_names_the_missing_app(sec, app_for):
    sec.hub.wazuh = None
    got = await (await app_for("admin")).get("/api/secops/siem/found")
    assert got.status_code == 409
    assert got.json()["detail"]["message"] == "The Kubernetes app is not installed."


async def test_logins_are_write_only_and_admin_only(sec, app_for, wazuh):
    admin = await app_for("admin")
    out = await link(admin, wazuh, enrollment_password="enroll-1", ca_pem=None)
    assert (
        out["manager_password_set"]
        and out["indexer_password_set"]
        and out["enrollment_password_set"]
    )
    for text in (
        (await admin.get("/api/secops/siem/link")).text,
        (await admin.get("/api/secops/siem")).text,
        str(out),
    ):
        assert "m-pass-1" not in text and "i-pass-1" not in text and "enroll-1" not in text
    assert sec.hub.events[0] == "audit:secops_siem_link"  # the record came first
    for role in ("viewer", "operator"):
        other = await app_for(role)
        assert (await other.put("/api/secops/siem/link", json=body(wazuh))).status_code == 403
        assert (await other.get("/api/secops/siem")).status_code == 200


async def test_an_empty_password_keeps_the_stored_one(sec, app_for, wazuh):
    admin = await app_for("admin")
    await link(admin, wazuh)
    second = body(wazuh, manager_user="other")
    del second["manager_password"], second["indexer_password"]
    assert (await admin.put("/api/secops/siem/link", json=second)).status_code == 200
    assert (await admin.post("/api/secops/siem/link/test", json={})).json()["ok"] is True


async def test_addresses_are_checked(sec, app_for, wazuh):
    admin = await app_for("admin")
    for url in ("https://169.254.169.254", "http://example.com", "ftp://x"):
        got = await admin.put("/api/secops/siem/link", json=body(wazuh, manager_url=url))
        assert got.status_code == 422, url
    assert (
        await admin.put("/api/secops/siem/link", json=body(wazuh, ca_pem="not a certificate"))
    ).status_code == 422
    assert (await admin.get("/api/secops/siem/link")).json()["link"] is None


async def test_no_audit_means_no_change(sec, app_for, wazuh):
    sec.hub.audit_down = True
    admin = await app_for("admin")
    assert (await admin.put("/api/secops/siem/link", json=body(wazuh))).status_code == 503
    assert (await admin.get("/api/secops/siem/link")).json()["link"] is None


async def test_test_says_which_part_failed(sec, app_for, wazuh):
    admin = await app_for("admin")
    wazuh["login_ok"] = False
    got = (await admin.post("/api/secops/siem/link/test", json=body(wazuh))).json()
    assert got["ok"] is False and got["manager"]["ok"] is False and got["indexer"]["ok"] is True
    assert "refused the login" in got["manager"]["error"] and "m-pass-1" not in str(got)
    wazuh["login_ok"] = True
    got = (await admin.post("/api/secops/siem/link/test", json=body(wazuh))).json()
    assert got["ok"] and got["manager"]["version"] == "4.14.11"


# --- reading, hosts, findings -----------------------------------------------------------------


async def read_all(sec, client):
    await connect(client)
    await scan_all(client)


async def test_hosts_coverage_and_findings(sec, app_for, wazuh):
    sec.hub.machines = {"items": [vm("i-1", "web-1", "10.0.0.5"), vm("i-2", "db-1", "10.0.0.6"),
                                  vm("i-3", "old-1", "10.0.0.7")], "truncated": False}  # fmt: skip
    wazuh["agents"] = [agent("001", "web-1", "10.0.0.5"), agent("002", "db-1", "10.0.0.6", "disconnected", ago(hours=30)),
                       agent("003", "stray", "10.9.9.9")]  # fmt: skip
    wazuh["alerts"] = [alert("001", "5710", 13), alert("001", "5710", 13), alert("001", "100", 5)]
    admin = await app_for("admin")
    await link(admin, wazuh)
    await read_all(sec, admin)
    top = (await admin.get("/api/secops/siem")).json()
    assert (
        top["mode"] == "linked"
        and top["wazuh"]["version"] == "4.14.11"
        and top["wazuh"]["status"] == "ok"
    )
    assert top["coverage"] == {
        "machines": 3,
        "covered": 1,
        "no_agent": 1,
        "disconnected": 1,
    }
    got = (await admin.get("/api/secops/siem/hosts")).json()
    by = {h["name"]: h for h in got["items"]}
    assert by["web-1"]["coverage"] == "covered" and by["web-1"]["alerts_24h"]["high"] == 2
    assert by["old-1"]["coverage"] == "no_agent" and by["stray"]["kind"] == "agent"
    found = (await admin.get("/api/secops/findings", params={"area": "siem"})).json()["findings"]
    assert {f["check"] for f in found} == {
        "siem.alert",
        "siem.agent-disconnected",
    }  # no-agent waits a day
    assert found[0]["severity"] == "high" and by["web-1"]["findings"] == 1
    # a day later the silent agent and the uncovered machine are findings
    sec.app.state.clock = lambda: datetime.now(UTC) + timedelta(hours=26)
    await scan_all(admin)
    found = (
        await admin.get("/api/secops/findings", params={"area": "siem", "status": "open"})
    ).json()["findings"]
    assert {f["check"] for f in found} >= {"siem.alert", "siem.agent-disconnected", "siem.no-agent"}


async def test_alert_alerts_never_carry_log_text(sec, app_for, wazuh):
    sec.hub.machines = {"items": [vm("i-1", "web-1", "10.0.0.5")], "truncated": False}
    wazuh["agents"] = [agent("001", "web-1", "10.0.0.5")]
    wazuh["alerts"] = [alert("001", "5710", 13)]
    admin = await app_for("admin")
    await link(admin, wazuh)
    await read_all(sec, admin)
    key = next(
        h["key"]
        for h in (await admin.get("/api/secops/siem/hosts")).json()["items"]
        if h["name"] == "web-1"
    )
    got = await admin.get(f"/api/secops/siem/hosts/{key}/alerts")
    assert got.status_code == 200 and got.json()["items"][0]["rule_id"] == "5710"
    assert "SECRET LOG TEXT" not in got.text and "full_log" not in got.text
    assert (await admin.get("/api/secops/siem/hosts/vm:9:nope/alerts")).status_code == 404


async def test_a_failed_read_keeps_the_last_good_one_and_says_so(sec, app_for, wazuh):
    sec.hub.machines = {"items": [vm("i-1", "web-1", "10.0.0.5")], "truncated": False}
    wazuh["agents"] = [agent("001", "web-1", "10.0.0.5")]
    admin = await app_for("admin")
    await link(admin, wazuh)
    await read_all(sec, admin)
    good = (await admin.get("/api/secops/siem")).json()["wazuh"]["last_read"]
    wazuh["login_ok"] = False
    got = (await admin.post("/api/secops/siem/read")).json()
    assert got["wazuh"]["status"] == "error" and got["wazuh"]["last_read"] == good
    assert (await admin.get("/api/secops/siem/hosts")).json()["stale"] is True


async def test_alert_findings_close_after_a_quiet_week(sec, app_for, wazuh):
    sec.hub.machines = {"items": [vm("i-1", "web-1", "10.0.0.5")], "truncated": False}
    wazuh["agents"] = [agent("001", "web-1", "10.0.0.5")]
    wazuh["alerts"] = [alert("001", "5710", 13)]
    admin = await app_for("admin")
    await link(admin, wazuh)
    await read_all(sec, admin)
    wazuh["alerts"] = []  # the rule did not fire in the last 7 days
    await scan_all(admin)
    found = (
        await admin.get("/api/secops/findings", params={"area": "siem", "status": "all"})
    ).json()["findings"]
    assert [f["status"] for f in found] == ["fixed"]


async def test_not_checked_names_a_part_that_could_not_be_read(sec, app_for, wazuh):
    sec.hub.machines = None  # Cloud is not installed: nothing to say about it
    wazuh["agents"] = [agent("001", "web-1", "10.0.0.5")]
    admin = await app_for("admin")
    await link(admin, wazuh)
    await read_all(sec, admin)
    assert (await admin.get("/api/secops/siem/hosts")).json()["not_checked"] == []


async def test_removing_the_link_forgets_everything(sec, app_for, wazuh):
    sec.hub.machines = {"items": [vm("i-1", "web-1", "10.0.0.5")], "truncated": False}
    wazuh["agents"] = [agent("001", "web-1", "10.0.0.5")]
    wazuh["alerts"] = [alert("001", "5710", 13)]
    admin = await app_for("admin")
    await link(admin, wazuh)
    await read_all(sec, admin)
    assert (await admin.delete("/api/secops/siem/link")).status_code == 200
    assert (await admin.get("/api/secops/siem")).json()["mode"] == "none"
    found = (await admin.get("/api/secops/findings", params={"area": "siem"})).json()["findings"]
    assert all(f["status"] != "open" for f in found)


# --- log sources ------------------------------------------------------------------------------


async def test_sources_states(sec, app_for, wazuh):
    sec.hub.identity = {"accounts": [{"account_id": "123", "provider": "aws", "name": "prod"}]}
    wazuh["agents"] = []
    wazuh["aggs"] = {"aws": {"buckets": [{"key": "cloudtrail", "doc_count": 4,
                                          "last": {"value_as_string": ago(hours=1)}}]}}  # fmt: skip
    admin = await app_for("admin")
    await link(admin, wazuh)
    await read_all(sec, admin)
    items = {s["id"]: s for s in (await admin.get("/api/secops/siem/sources")).json()["items"]}
    assert (
        items["aws:123:cloudtrail"]["state"] == "reporting"
        and items["aws:123:guardduty"]["state"] == "not_set_up"
    )
    assert all(
        s["can_add"] is False for s in items.values()
    )  # a linked Wazuh is configured by hand
    top = (await admin.get("/api/secops/siem")).json()["sources"]
    assert top["reporting"] == 1 and top["total"] == len(items)
    wazuh["aggs"] = {}  # it reported before and now has no event in 24 hours
    await scan_all(admin)
    items = {s["id"]: s for s in (await admin.get("/api/secops/siem/sources")).json()["items"]}
    assert items["aws:123:cloudtrail"]["state"] == "silent"
    found = (await admin.get("/api/secops/findings", params={"area": "siem"})).json()["findings"]
    assert "siem.source-silent" in {f["check"] for f in found}


# --- plans forwarded to the owning apps -------------------------------------------------------


async def test_a_vm_plan_goes_to_cloud_with_the_person_and_the_password_stays_server_side(
    sec, app_for, wazuh
):
    sec.hub.agents_plan = {"plan_id": "p1", "approval": "needed", "machines": [], "skipped": []}
    admin = await app_for("admin", "u-ada")
    await link(admin, wazuh, enrollment_password="enroll-1", agent_address="siem.example.com")
    got = await admin.post(
        "/api/secops/siem/agents/plan", json={"machine_ids": ["i-1"], "agent_group": "web"}
    )
    assert got.status_code == 200 and got.json()["plan_id"] == "p1" and "enroll-1" not in got.text
    call = sec.hub.calls[-1]
    assert call["path"] == "infra/agents/plan" and call["person"]  # the person is forwarded
    assert call["body"] == {"machine_ids": ["i-1"], "manager_address": "siem.example.com", "agent_group": "web",
                            "enrollment_password": "enroll-1"}  # fmt: skip
    assert "audit:secops_siem_agents" in sec.hub.events
    assert (
        await (await app_for("operator")).post(
            "/api/secops/siem/agents/plan", json={"machine_ids": ["i-1"]}
        )
    ).status_code == 403


async def test_the_copy_command_needs_an_address(sec, app_for, wazuh):
    admin = await app_for("admin")
    await link(admin, wazuh)
    got = (await admin.get("/api/secops/siem/agents/command", params={"os": "linux-rpm"})).json()
    assert "rpm -ihv" in got["command"] and "127.0.0.1" in got["command"]
    assert (
        await admin.get("/api/secops/siem/agents/command", params={"os": "bsd"})
    ).status_code == 422


# --- installed through Kubernetes -------------------------------------------------------------


async def test_install_then_read_through_the_relay(sec, app_for):
    sec.hub.clusters = [{"id": "c1", "name": "kind", "environment": "development"}]
    sec.hub.wazuh = {"plan": {"plan_id": "k1", "approval": "needed"},
                     "state": {"installed": False, "manager_ready": False, "indexer_ready": False, "nodes": []}}  # fmt: skip
    admin = await app_for("admin")
    got = await admin.post(
        "/api/secops/siem/install/plan", json={"cluster_id": "c1", "namespace": "wazuh"}
    )
    assert got.status_code == 200 and got.json()["plan_id"] == "k1"
    assert sec.hub.calls[-1]["body"]["kind"] == "install" and sec.hub.calls[-1]["person"]
    top = (await admin.get("/api/secops/siem")).json()
    assert (
        top["mode"] == "installing"
        and top["wazuh"]["status"] == "installing"
        and top["coverage"] is None
    )
    sec.hub.wazuh |= {"state": {"installed": True, "manager_ready": True, "indexer_ready": True, "version": "4.14.11",
                                "nodes": [{"name": "kind-control-plane", "ips": ["172.18.0.2"]}]},
                      "agents": {"total": 1, "items": [agent("001", "kind-control-plane", "172.18.0.2")]},
                      "alerts": {"items": [alert("001", "5710", 13)]}, "source-counts": {"counts": {}}}  # fmt: skip
    got = (await admin.post("/api/secops/siem/read")).json()
    assert (
        got["mode"] == "installed"
        and got["coverage"]["covered"] == 1
        and got["wazuh"]["version"] == "4.14.11"
    )
    items = (await admin.get("/api/secops/siem/hosts")).json()["items"]
    assert items[0]["kind"] == "node" and items[0]["coverage"] == "covered"
    assert (
        await admin.put("/api/secops/siem/link", json={})
    ).status_code == 409  # installed: no link over it


async def test_a_source_plan_goes_to_kubernetes_without_markers_and_needs_its_secrets(sec, app_for):
    sec.hub.clusters = [{"id": "c1", "name": "kind", "environment": "development"}]
    sec.hub.identity = {"accounts": [{"account_id": "123", "provider": "aws", "name": "prod"}]}
    sec.hub.wazuh = {"plan": {"plan_id": "k2", "approval": "needed"},
                     "state": {"installed": True, "manager_ready": True, "indexer_ready": True, "version": "4.14.11", "nodes": []},
                     "agents": {"total": 0, "items": []}, "alerts": {"items": []}, "source-counts": {"counts": {}}}  # fmt: skip
    admin = await app_for("admin")
    await admin.post("/api/secops/siem/install/plan", json={"cluster_id": "c1"})
    await admin.post("/api/secops/siem/read")
    path = "/api/secops/siem/sources/aws:123:cloudtrail/plan"
    assert (await admin.post(path, json={"secrets": {}})).status_code == 422
    got = await admin.post(
        path, json={"secrets": {"aws_access_key_id": "AKIA1", "aws_secret_access_key": "s3cr3t"}}
    )
    assert got.status_code == 200 and "s3cr3t" not in got.text
    ask = sec.hub.calls[-1]["body"]
    assert ask["kind"] == "config" and ask["cluster_id"] == "c1" and "omnikrux:" not in ask["block"]
    assert (
        "s3cr3t" in ask["secret_files"]["aws:123:cloudtrail".replace(":", "_") + ".aws-credentials"]
    )


async def test_a_new_address_needs_its_password_again(sec, app_for, wazuh):
    admin = await app_for("admin")
    await link(admin, wazuh)
    moved = body(wazuh, manager_url="https://attacker.example")
    del moved["manager_password"]
    for route in (admin.put, admin.post):
        got = await route(
            "/api/secops/siem/link" + ("/test" if route == admin.post else ""), json=moved
        )
        assert got.status_code == 422 and got.json()["detail"]["code"] == "password_needed"


@pytest.mark.parametrize("answer", ["ok", "error"])
async def test_a_link_removed_during_a_read_leaves_nothing(
    sec, app_for, wazuh, monkeypatch, answer
):
    wazuh["agents"] = [agent("001", "web-1", "10.0.0.5")]
    wazuh["alerts"] = [alert("001", "5710", 13)]
    admin = await app_for("admin")
    await link(admin, wazuh)
    await scan_row(sec.state)
    real = scan._read_wazuh

    async def removed_meanwhile(state, row, now):
        got = await real(state, row, now)
        assert (await admin.delete("/api/secops/siem/link")).status_code == 200
        if answer == "error":
            raise SiemError("gone")
        return got

    monkeypatch.setattr(scan, "_read_wazuh", removed_meanwhile)
    await scan.read(sec.state, "s1")
    async with sec.state.sessionmaker() as session:
        assert not list(await session.scalars(select(SiemState.key)))
        assert not list(await session.scalars(select(Finding).where(Finding.status == "open")))


async def test_a_cluster_that_fails_sometimes_does_not_restart_the_wait(sec, app_for, wazuh):
    sec.hub.clusters = [{"id": "c1", "name": "kind", "environment": "development"}]
    nodes = {"installed": False, "nodes": [{"name": "node-1", "ips": ["10.1.1.1"]}]}
    admin = await app_for("admin")
    await link(admin, wazuh)
    await scan_row(sec.state)
    for hours, state in ((0, nodes), (12, {"error": "down"}), (25, nodes)):
        sec.hub.wazuh = {"state": state}
        sec.state.clock = lambda at=NOW + timedelta(hours=hours): at
        await scan.read(sec.state, "s1")
    async with sec.state.sessionmaker() as session:
        found = list(
            await session.scalars(select(Finding).where(Finding.check_id == "siem.no-agent"))
        )
    assert [f.status for f in found] == ["open"]


async def test_a_google_key_fits_the_source_plan(sec, app_for):
    sec.hub.clusters = [{"id": "c1", "name": "kind", "environment": "development"}]
    sec.hub.identity = {"accounts": [{"account_id": "p1", "provider": "gcp", "name": "prod"}]}
    sec.hub.wazuh = {"plan": {"plan_id": "k2", "approval": "needed"},
                     "state": {"installed": True, "manager_ready": True, "indexer_ready": True, "version": "4.14.11", "nodes": []},
                     "agents": {"total": 0, "items": []}, "alerts": {"items": []}, "source-counts": {"counts": {}}}  # fmt: skip
    admin = await app_for("admin")
    await admin.post("/api/secops/siem/install/plan", json={"cluster_id": "c1"})
    await admin.post("/api/secops/siem/read")
    key = "k" * 2300
    got = await admin.post(
        "/api/secops/siem/sources/gcp:p1:audit/plan", json={"secrets": {"credentials_json": key}}
    )
    assert got.status_code == 200, got.text
    assert sec.hub.calls[-1]["body"]["secret_files"]["gcp_p1_audit.gcp-credentials.json"] == key
