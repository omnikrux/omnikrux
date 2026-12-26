"""The hub's public address, and the needs an app sends in its heartbeat."""

from omnikrux.audit.models import AuditRecord
from omnikrux.hub import HUB_VERSION
from tests.hub.conftest import beat


def test_address_defaults_to_request_origin(hub):
    answer = hub.get("/api/hub/address", headers={"Host": "127.0.0.1:9000"})
    assert answer.status_code == 200
    assert answer.json() == {
        "address": None,
        "effective": "http://127.0.0.1:9000",
        "needs_https": False,
    }


def test_address_saved_and_validated(hub):
    saved = hub.put("/api/hub/address", json={"address": "https://OmniKrux.example.com/"})
    assert saved.status_code == 200, saved.text
    assert saved.json()["address"] == "https://omnikrux.example.com"
    assert saved.json()["effective"] == "https://omnikrux.example.com"
    refused = hub.put("/api/hub/address", json={"address": "http://omnikrux.example.com"})
    assert refused.status_code == 422
    assert refused.json()["detail"] == {
        "code": "needs_https",
        "message": "Use https:// for any address other than localhost.",
    }
    for bad in (
        "ftp://x",
        "https://x.example.com/path",
        "https://x.example.com?q=1",
        "https://ana:pw@x.example.com",
    ):
        answer = hub.put("/api/hub/address", json={"address": bad})
        assert answer.status_code == 422, bad
        assert answer.json()["detail"]["code"] == "bad_address"
    assert (
        hub.put("/api/hub/address", json={"address": "http://omnikrux.localhost:8080"}).status_code
        == 200
    )
    cleared = hub.put("/api/hub/address", json={"address": None})
    assert cleared.json()["address"] is None
    assert cleared.json()["effective"] == "http://testserver"


def test_address_change_is_audited(hub):
    hub.put("/api/hub/address", json={"address": "https://omnikrux.example.com"})

    async def rows():
        from sqlalchemy import select

        async with hub.app.state.sessionmaker() as session:
            return (
                (
                    await session.execute(
                        select(AuditRecord).where(AuditRecord.action == "address_change")
                    )
                )
                .scalars()
                .all()
            )

    [row] = hub.run(rows())
    assert (row.action, row.app, row.outcome) == ("address_change", "hub", "succeeded")


def test_internal_public_address(hub):
    assert hub.internal("GET", "/internal/public-address").json() == {
        "address": "http://127.0.0.1:8080",
        "saved": False,
        "ping": True,
        "servers": True,
    }
    hub.get("/api/hub/address")  # the browser's origin is remembered
    assert hub.internal("GET", "/internal/public-address").json()["address"] == "http://testserver"
    hub.put("/api/hub/address", json={"address": "https://omnikrux.example.com"})
    assert hub.internal("GET", "/internal/public-address").json() == {
        "address": "https://omnikrux.example.com",
        "saved": True,
        "ping": True,
        "servers": True,
    }
    assert hub.internal("GET", "/internal/public-address", key=None).status_code == 401


def test_heartbeat_keeps_needs(hub):
    hub.register("calendar", ["calendar"])
    hub.register("kubernetes")  # an app that asks nothing of accounts
    directory = hub.app.state.directory
    assert directory.get("calendar").needs == ("calendar",)
    assert directory.get("kubernetes").needs == ()
    assert hub.get("/api/hub/apps").json()["hub"]["version"] == HUB_VERSION
    bad = hub.internal("POST", "/internal/apps/heartbeat", json=beat("x", needs=["mail.delete"]))
    assert bad.status_code == 422
