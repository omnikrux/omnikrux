"""A Wazuh that was already running (X159): Security finds it through Kubernetes, links it with one
press for an administrator only, tests it before saving, and keeps its logins out of every answer."""

import pytest

from omnikrux.kubernetes.wazuh import certs
from omnikrux.secops.models import SiemLink
from tests.secops.test_siem import agent, alert

CA = certs.make_certs("wazuh")["root-ca.pem"]
FOUND = {
    "cluster_id": "c1",
    "cluster": "kind",
    "namespace": "found",
    "manager_service": "wazuh",
    "indexer_service": "indexer-api-svc",
}
LOGINS = {
    "api": "api-pw-7f3a",
    "indexer": "idx-pw-9c1d",
    "api_user": "wazuh-wui",
    "indexer_user": "idx-user-5b2e",
}
READ = {
    "logins": LOGINS,
    "ca_pem": CA,
    "read": ["indexer-cred", "wazuh-api-cred"],
    "missing": [],
    "cluster": "kind",
}
PAIR = {"cluster_id": "c1", "namespace": "found"}


@pytest.fixture
def served(sec):
    sec.hub.clusters = [{"id": "c1", "name": "kind", "environment": "development"}]
    sec.hub.wazuh = {
        "find": {"items": [FOUND], "not_checked": []},
        "credentials": READ,
        "state": {"installed": True, "version": "4.14.11", "agent_address": None},
        "alerts": {"items": [alert("001", "5710", 13)]},
        "agents": {"total": 1, "items": [agent("001", "web-1", "10.0.0.2")]},
        "source-counts": {"counts": {}},
    }
    return sec


def no_secret(*texts: str) -> None:
    for text in texts:
        for value in (
            LOGINS["api"],
            LOGINS["indexer"],
            LOGINS["api_user"],
            LOGINS["indexer_user"],
            CA[:60],
        ):
            assert value not in text


async def test_found_lists_what_kubernetes_found_and_what_it_could_not_look_at(served, app_for):
    served.hub.wazuh["find"] = {
        "items": [FOUND],
        "not_checked": [
            {"cluster_id": "c2", "cluster": "old", "reason": "It did not answer in time."}
        ],
    }
    got = (await (await app_for("viewer")).get("/api/secops/siem/found")).json()
    assert got["items"] == [FOUND] and got["not_checked"][0]["cluster"] == "old"


async def test_one_press_links_it_and_nothing_secret_is_sent_back_or_stored_plain(served, app_for):
    admin = await app_for("admin")
    got = await admin.post("/api/secops/siem/link/found", json=PAIR)
    assert got.status_code == 200, got.text
    out = got.json()
    assert out["linked"] is True and out["link"]["mode"] == "found"
    no_secret(
        got.text,
        (await admin.get("/api/secops/siem")).text,
        (await admin.get("/api/secops/siem/link")).text,
    )
    async with served.app.state.sessionmaker() as session:
        row = await session.get(SiemLink, "wazuh")
    assert row.mode == "found" and row.place["namespace"] == "found"
    assert (
        LOGINS["api"].encode() not in row.manager_password
    )  # stored encrypted, like the typed ones
    assert served.app.state.box.decrypt(row.manager_password).decode() == LOGINS["api"]
    assert served.hub.events[0] == "audit:secops_siem_link"  # the record came first
    record = next(r for r in served.hub.audit if r["action"] == "secops_siem_link")
    assert record["details"]["secrets_read"] == READ["read"]
    no_secret(str(served.hub.audit), str(served.hub.finished))
    top = (await admin.get("/api/secops/siem")).json()
    assert top["mode"] == "found" and top["coverage"] is not None
    # every read afterwards goes to the Kubernetes app with where to look, never a typed address
    assert served.hub.calls[-1]["body"]["target"]["namespace"] == "found"


async def test_an_operator_of_security_cannot_link_it(served, app_for):
    for role in ("viewer", "operator"):
        got = await (await app_for(role)).post("/api/secops/siem/link/found", json=PAIR)
        assert got.status_code == 403
    assert not any(c["path"] == "wazuh/credentials" for c in served.hub.calls)


async def test_a_missing_part_asks_only_for_that_part_and_saves_nothing(served, app_for):
    served.hub.wazuh["credentials"] = READ | {
        "logins": {k: v for k, v in LOGINS.items() if k != "api"},
        "missing": ["the manager password"],
    }
    admin = await app_for("admin")
    out = (await admin.post("/api/secops/siem/link/found", json=PAIR)).json()
    assert out["linked"] is False and out["missing"] == ["the manager password"]
    assert out["known"]["cluster"] == "kind" and "indexer_user" not in out["known"]
    no_secret(str(out))
    async with served.app.state.sessionmaker() as session:
        assert await session.get(SiemLink, "wazuh") is None
    again = (
        await admin.post(
            "/api/secops/siem/link/found", json=PAIR | {"manager_password": "typed-pw-1"}
        )
    ).json()
    assert again["linked"] is True


async def test_a_failed_test_saves_nothing_and_says_why(served, app_for):
    served.hub.wazuh["state"] = {"error": "The manager did not accept the login."}
    out = (await (await app_for("admin")).post("/api/secops/siem/link/found", json=PAIR)).json()
    assert out["linked"] is False and "login" in out["problem"]
    async with served.app.state.sessionmaker() as session:
        assert await session.get(SiemLink, "wazuh") is None


async def test_a_wazuh_that_is_no_longer_found_is_not_linked(served, app_for):
    served.hub.wazuh["find"] = {"items": [], "not_checked": []}
    got = await (await app_for("admin")).post("/api/secops/siem/link/found", json=PAIR)
    assert got.status_code == 404
    assert not any(c["path"] == "wazuh/credentials" for c in served.hub.calls)
