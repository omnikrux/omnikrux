"""X150b: a template or signature save never silently replaces what someone else saved."""

import asyncio

import pytest

BODY = {"name": "VPN access", "shortcut": "/vpn", "body": "We need your ticket number."}


@pytest.fixture
async def client(email_app):
    return email_app


async def test_template_two_savers(client, fake_hub):
    made = (await client.post("/api/email/templates", json=BODY)).json()
    url = f"/api/email/templates/{made['id']}"
    one = await client.put(url, json={**BODY, "body": "First", "version": made["version"]})
    two = await client.put(url, json={**BODY, "body": "Second", "version": made["version"]})
    assert one.status_code == 200
    assert two.status_code == 409 and two.json()["detail"]["code"] == "changed"
    assert (await client.get("/api/email/templates")).json()["templates"][0]["body"] == "First"
    again = await client.put(url, json={**BODY, "body": "Second", "version": one.json()["version"]})
    assert again.status_code == 200
    assert (await client.put(url, json=BODY)).status_code == 200  # no version: scripts still work
    # the refused save is on the record as failed, never left half open
    assert [a["action"] for a in fake_hub.audits].count("template_change") == 4


async def test_signature_two_savers(client, fake_hub):
    fake_hub.accounts.append(
        {"id": "acc_1", "provider": "imap", "address": "ops@example.test", "name": "Ops"}
    )
    url = "/api/email/signatures/acc_1"
    start = (await client.get(url)).json()
    one = await client.put(url, json={"text": "Ops team", "version": start["version"]})
    two = await client.put(url, json={"text": "Other", "version": start["version"]})
    assert one.status_code == 200
    assert two.status_code == 409 and two.json()["detail"]["code"] == "changed"
    assert (await client.get(url)).json()["text"] == "Ops team"


async def test_simultaneous_template_savers_one_wins(client):
    made = (await client.post("/api/email/templates", json=BODY)).json()
    url = f"/api/email/templates/{made['id']}"
    answers = await asyncio.gather(
        *(
            client.put(url, json={**BODY, "body": text, "version": made["version"]})
            for text in ("One", "Two", "Three")
        )
    )
    assert sorted(a.status_code for a in answers) == [200, 409, 409]
