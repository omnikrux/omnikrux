"""X45: what each role may do in Email, and that a person sees only the accounts they may use."""

from omnikrux.security.identity import HEADER
from tests.email.fakehub import account
from tests.signin import as_person


async def test_each_role_reaches_only_its_part(email_app):
    get = lambda role: email_app.get("/api/email/accounts", headers=as_person("email", role))
    assert (await get("viewer")).status_code == 200
    assert (await get("auditor")).status_code == 200
    assert (await get("member")).status_code == 403
    assert (await get(None)).status_code == 403
    bare = email_app.build_request("GET", "/api/email/accounts")
    del bare.headers[HEADER]
    assert (await email_app.send(bare)).json()["detail"]["code"] == "signed_out"
    # Sending is the Operator's, shared templates are the Admin's: refused before the body counts.
    send = await email_app.post("/api/email/send", json={}, headers=as_person("email", "viewer"))
    assert send.json()["detail"]["code"] == "forbidden"
    op = as_person("email", "operator")
    assert (await email_app.post("/api/email/send", json={}, headers=op)).status_code == 422
    assert (await email_app.post("/api/email/templates", json={}, headers=op)).status_code == 403
    admin = as_person("email", "admin")
    assert (await email_app.post("/api/email/templates", json={}, headers=admin)).status_code == 422
    # Marking read is a read: a Viewer may.
    read = await email_app.post(
        "/api/email/threads-read", json={}, headers=as_person("email", "viewer")
    )
    assert read.status_code == 422


async def test_a_mailbox_is_invisible_to_someone_it_is_not_shared_with(email_app, fake_hub):
    fake_hub.accounts.append(account("acc_1", "microsoft", "ana@example.com"))
    fake_hub.reach["acc_1"] = {"u-ana"}
    ana, bo = as_person("email", "viewer", "u-ana"), as_person("email", "viewer", "u-bo")
    listed = await email_app.get("/api/email/accounts", headers=ana)
    assert [a["id"] for a in listed.json()["accounts"]] == ["acc_1"]
    assert (await email_app.get("/api/email/accounts", headers=bo)).json()["accounts"] == []
    refused = await email_app.post("/api/email/accounts/acc_1/refresh", headers=bo)
    assert refused.status_code == 404
    fake_hub.reach["acc_1"].add("u-bo")  # Ana shares it
    listed = await email_app.get("/api/email/accounts", headers=bo)
    assert [a["id"] for a in listed.json()["accounts"]] == ["acc_1"]
