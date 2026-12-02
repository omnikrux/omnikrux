import pytest

BODY = {"name": "VPN access", "shortcut": "/vpn", "body": "We need your ticket number."}


@pytest.fixture
async def client(email_app):
    return email_app


async def test_template_crud_audited(client, fake_hub):
    made = await client.post("/api/email/templates", json=BODY)
    assert made.status_code == 201
    tid = made.json()["id"]
    renamed = await client.put(
        f"/api/email/templates/{tid}", json={**BODY, "name": "VPN access, what we need"}
    )
    assert renamed.json()["name"] == "VPN access, what we need"
    assert (await client.delete(f"/api/email/templates/{tid}")).status_code == 204
    assert (await client.get("/api/email/templates")).json() == {"templates": []}
    assert [a["action"] for a in fake_hub.audits] == [
        "template_add",
        "template_change",
        "template_remove",
    ]
    assert all(
        "body" not in (a["details"] or {}) and "ticket" not in str(a) for a in fake_hub.audits
    )


async def test_template_shortcut_unique(client, fake_hub):
    await client.post("/api/email/templates", json=BODY)
    again = await client.post("/api/email/templates", json={**BODY, "name": "Other"})
    assert again.status_code == 409 and again.json()["detail"]["code"] == "shortcut_taken"
    assert len(fake_hub.audits) == 1


async def test_template_validation(client):
    for bad in ({"shortcut": "vpn"}, {"shortcut": "/UPPER"}, {"name": ""}, {"body": "x" * 5001}):
        assert (await client.post("/api/email/templates", json={**BODY, **bad})).status_code == 422
