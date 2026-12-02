"""The hub's public address, and the needs an app sends in its heartbeat."""

from datetime import UTC, datetime

from omnikrux.audit.models import AuditRecord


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
    for bad in ("ftp://x", "https://x.example.com/path", "https://x.example.com?q=1",
                "https://ana:pw@x.example.com"):
        answer = hub.put("/api/hub/address", json={"address": bad})
        assert answer.status_code == 422, bad
        assert answer.json()["detail"]["code"] == "bad_address"
    assert hub.put("/api/hub/address", json={"address": "http://omnikrux.localhost:8080"}).status_code == 200
    cleared = hub.put("/api/hub/address", json={"address": None})
    assert cleared.json()["address"] is None
    assert cleared.json()["effective"] == "http://testserver"


def test_address_change_is_audited(hub):
    hub.put("/api/hub/address", json={"address": "https://omnikrux.example.com"})

    async def rows():
        from sqlalchemy import select

        async with hub.app.state.sessionmaker() as session:
            return (await session.execute(select(AuditRecord))).scalars().all()

    [row] = hub.run(rows())
    assert (row.action, row.app, row.outcome) == ("address_change", "hub", "succeeded")


def test_internal_public_address(hub):
    assert hub.internal("GET", "/internal/public-address").json() == {
        "address": "http://127.0.0.1:8080"
    }
    hub.get("/api/hub/address")  # the browser's origin is remembered
    assert hub.internal("GET", "/internal/public-address").json()["address"] == "http://testserver"
    hub.put("/api/hub/address", json={"address": "https://omnikrux.example.com"})
    assert hub.internal("GET", "/internal/public-address").json() == {
        "address": "https://omnikrux.example.com"
    }
    assert hub.internal("GET", "/internal/public-address", key=None).status_code == 401


def _beat(app_id: str, **extra) -> dict:
    return {
        "id": app_id,
        "title": app_id.title(),
        "version": "0.1.0",
        "needs_hub": "0.2.0",
        "base_url": "http://127.0.0.1:8085",
        "prefixes": [f"/api/{app_id}"],
        "ui_entry": f"/apps/{app_id}/entry.js",
        "started_at": datetime(2026, 12, 2, tzinfo=UTC).isoformat(),
        **extra,
    }


def test_heartbeat_keeps_needs(hub):
    assert hub.internal("POST", "/internal/apps/heartbeat", json=_beat("calendar", needs=["calendar"])).status_code == 200
    assert hub.internal("POST", "/internal/apps/heartbeat", json=_beat("old")).status_code == 200
    directory = hub.app.state.directory
    assert directory.get("calendar").needs == ("calendar",)
    assert directory.get("old").needs == ()
    assert hub.get("/api/hub/apps").json()["hub"]["version"] == "0.2.0"
    bad = hub.internal("POST", "/internal/apps/heartbeat", json=_beat("x", needs=["mail.delete"]))
    assert bad.status_code == 422
