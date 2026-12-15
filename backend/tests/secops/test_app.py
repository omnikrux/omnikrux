"""Who may do what, and the token: write-only, encrypted, never in an answer or a record."""

from sqlalchemy import select

from omnikrux.secops.models import Connection
from tests.secops.conftest import connect
from tests.secops.fakes import TOKEN


async def test_heartbeat_says_who_it_is(sec):
    beat = sec.hub.heartbeats[0]
    assert (beat["id"], beat["title"], beat["prefixes"]) == ("secops", "Security", ["/api/secops"])
    assert beat["needs"] == []
    assert beat["ui_entry"] == "/apps/secops/entry.js"


async def test_roles_and_other_sites(sec, app_for):
    assert (await (await app_for("member")).get("/api/secops/findings")).status_code == 403
    viewer = await app_for("viewer")
    assert (await viewer.get("/api/secops/findings")).status_code == 200
    assert (await viewer.post("/api/secops/scans", json={})).status_code == 403
    other = await viewer.get("/api/secops/repos", headers={"Origin": "https://evil.example"})
    assert other.status_code == 403
    operator = await app_for("operator")
    body = {"kind": "github", "name": "Acme", "token": TOKEN}
    assert (await operator.post("/api/secops/connections", json=body)).status_code == 403
    assert (await operator.post("/api/secops/checks/off", json={"check": "x"})).status_code == 403
    assert (await operator.post("/api/secops/scans", json={})).status_code == 409  # none yet


async def test_token_is_write_only_and_encrypted(sec, app_for):
    sec.platform.files = {"acme/web": {}}
    admin = await app_for("admin")
    conn = await connect(admin)
    assert "token" not in conn and conn["token_set"] is True
    listed = await admin.get("/api/secops/connections")
    assert TOKEN not in listed.text
    assert sec.platform.tokens == [TOKEN]  # the platform got it
    async with sec.state.sessionmaker() as session:
        stored = (await session.scalars(select(Connection))).one()
    assert TOKEN.encode() not in stored.token
    assert sec.state.box.decrypt(stored.token) == TOKEN.encode()

    changed = await admin.patch(f"/api/secops/connections/{conn['id']}",
                                json={"token": "glpat-new-token-0000", "name": "Acme 2"})  # fmt: skip
    assert changed.status_code == 200 and changed.json()["name"] == "Acme 2"
    actions = [(a["action"], a["details"]) for a in sec.hub.audit]
    assert actions[0][0] == "secops_connection_add"
    assert actions[1] == ("secops_connection_change", {"fields": ["name", "token"]})
    assert TOKEN not in str(sec.hub.audit) and "glpat-new" not in str(sec.hub.audit)

    # A new address without the token again would send the stored token to that host.
    moved = await admin.patch(f"/api/secops/connections/{conn['id']}",
                              json={"base_url": "https://git.example"})  # fmt: skip
    assert moved.status_code == 422 and moved.json()["detail"]["code"] == "token_needed"


async def test_addresses_are_checked_and_not_echoed(sec, app_for):
    admin = await app_for("admin")
    for base_url, code in (("http://evil.example", "base_url_invalid"),
                           ("https://user:pw@git.example", "base_url_invalid"),
                           ("https://git.example:99999", "base_url_invalid"),
                           (None, "base_url_needed")):  # fmt: skip
        body = {"kind": "azure" if base_url is None else "gitlab", "name": "X", "token": TOKEN,
                "base_url": base_url}  # fmt: skip
        answer = await admin.post("/api/secops/connections", json=body)
        assert answer.status_code == 422 and answer.json()["detail"]["code"] == code
        assert "evil" not in answer.text and "pw@" not in answer.text
    bad = await admin.post("/api/secops/connections", json={"kind": "github", "name": "X",
                                                            "token": ""})  # fmt: skip
    assert bad.status_code == 422
    local = {"kind": "gitlab", "name": "L", "token": TOKEN, "base_url": "http://127.0.0.1:9/"}
    assert (await admin.post("/api/secops/connections", json=local)).status_code == 201


async def test_remove_takes_everything_with_it(sec, app_for):
    sec.platform.files = {"acme/web": {"Dockerfile": "FROM node:latest\n"}}
    admin = await app_for("admin")
    conn = await connect(admin)
    assert len((await admin.get("/api/secops/findings")).json()["findings"]) == 1
    assert (await admin.delete(f"/api/secops/connections/{conn['id']}")).status_code == 204
    assert (await admin.get("/api/secops/findings?status=all")).json()["findings"] == []
    assert (await admin.get("/api/secops/repos")).json()["repos"] == []
    assert sec.hub.audit[-1]["action"] == "secops_connection_remove"
