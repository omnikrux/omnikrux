"""X102: an administrator removes a person. Their sign-in, sessions, tokens, invites, grants and
personal accounts go; what they shared moves to the administrator; the audit history stays."""

import httpx

from omnikrux.hub.people.gate import SESSION_COOKIE
from omnikrux.security.identity import Grant
from tests.hub.test_accounts_api import DAV
from tests.hub.test_invites import accept, invite, sign_in_with_password, token_of, use
from tests.hub.test_sign_in import audited, issuer, make_token, sso_sign_in  # noqa: F401 (issuer is a fixture)

ADMIN = Grant("admin", "omnikrux")


def _caldav(hub, address: str) -> str:
    hub.outside.on("PROPFIND", DAV, lambda request: httpx.Response(207))
    body = {"provider": "caldav", "address": address, "username": address, "password": "pw"}
    answer = hub.post("/api/hub/accounts/password", json=body | {"caldav": {"url": DAV}})
    assert answer.status_code == 201, answer.text
    return answer.json()["id"]


def _listed(hub) -> list[dict]:
    return hub.get("/api/hub/people").json()["users"]


def test_removing_a_person_takes_everything_and_hands_over_what_they_shared(hub):
    hub.register("email", ["mail.read", "mail.send", "calendar"])
    admin = hub.cookies.get(SESSION_COOKIE)
    grants = [{"role": "admin", "app": "omnikrux"}, {"role": "operator", "app": "email"}]
    accepted, key = accept(hub, token_of(invite(hub, grants=grants)["link"]))
    lena = accepted.cookies[SESSION_COOKIE]
    _, token = make_token(hub, {"role": "viewer", "app": "omnikrux"})
    personal = _caldav(hub, "lena@example.com")
    shared = _caldav(hub, "team@example.com")
    people = hub.app.state.people
    lena_id = next(u["id"] for u in _listed(hub) if u["kind"] == "local")
    bo = hub.run(people.sso_user("https://idp.example", "bo", "bo@example.com", "Bo", []))
    shares = {"shared_with": [{"kind": "user", "id": bo.id}]}
    assert hub.put(f"/api/hub/accounts/{shared}/shares", json=shares).status_code == 200
    hub.run(people.add_grant("user", bo.id, ADMIN))  # Lena isn't the last administrator
    use(hub, admin)
    reset = hub.post(f"/api/hub/people/{lena_id}/reset")  # an open reset link
    assert reset.status_code == 201

    assert hub.delete(f"/api/hub/people/{lena_id}").status_code == 204

    assert lena_id not in {u["id"] for u in _listed(hub)}
    assert not [g for g in hub.get("/api/hub/grants").json() if g["subject"] == lena_id]
    assert hub.get("/api/hub/invites").json() == []
    # Their session, token, password and reset link stop.
    use(hub, lena)
    assert hub.get("/api/hub/me").json()["user"] is None
    hub.cookies.clear()
    assert hub.get("/api/clusters", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    assert sign_in_with_password(hub, "lena@example.com", key).status_code == 401
    gone = hub.post("/api/hub/signin/invite/check", json={"token": token_of(reset.json()["link"])})
    assert gone.status_code == 410
    # Their own account is gone; the shared one moves to the administrator who removed them
    # (here the break-glass one, recorded as no owner), who can still reconnect or unshare it.
    store = hub.app.state.accounts.store
    assert hub.run(store.get(personal)) is None
    kept = hub.run(store.get(shared))
    assert kept is not None and kept.owner_id is None
    hub.cookies.set(SESSION_COOKIE, hub.run(people.start_session(bo.id, "sso")))
    [seen] = hub.get("/api/hub/accounts").json()["accounts"]
    assert seen["id"] == shared and seen["owner"] != "Lena"
    use(hub, admin)
    unshare = hub.put(f"/api/hub/accounts/{shared}/shares", json={"shared_with": []})
    assert unshare.status_code == 200
    assert ("person_remove", "succeeded") in audited(hub)
    assert ("invite_accept", "succeeded") in audited(hub)  # the history stays
    # The same email can be invited again, as a new person with only the new grants.
    again, _ = accept(
        hub, token_of(invite(hub, grants=[{"role": "viewer", "app": "email"}])["link"])
    )
    assert again.status_code == 200
    assert {g["role"] for g in hub.get("/api/hub/me").json()["grants"]} == {"viewer"}


def test_someone_removed_who_signs_in_again_with_sso_starts_with_no_roles(hub, issuer):  # noqa: F811
    sso_sign_in(hub, issuer, sub="u1", email="ana@example.com", groups=[])
    ana = hub.get("/api/hub/me").json()["user"]["id"]
    people = hub.app.state.people
    hub.run(people.add_grant("user", ana, Grant("viewer", "kubernetes")))
    hub.run(people.remove_person(ana))

    back = sso_sign_in(hub, issuer, sub="u1", email="ana@example.com", groups=[])
    assert back.status_code == 303
    me = hub.get("/api/hub/me").json()
    assert me["user"]["id"] != ana and me["grants"] == []


def test_no_one_removes_themselves_the_break_glass_or_the_last_admin(hub):
    people = hub.app.state.people
    glass = hub.run(people.break_glass())
    assert hub.delete(f"/api/hub/people/{glass.id}").json()["detail"]["code"] == "break_glass"
    assert hub.delete("/api/hub/people/nobody").status_code == 404

    ana = hub.run(people.sso_user("https://idp.example", "ana", "ana@example.com", "Ana", []))
    hub.run(people.add_grant("user", ana.id, ADMIN))
    refused = hub.delete(f"/api/hub/people/{ana.id}")
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "last_admin"

    bo = hub.run(people.sso_user("https://idp.example", "bo", "bo@example.com", "Bo", ["admins"]))
    hub.run(people.add_grant("group", "admins", ADMIN))
    hub.cookies.set(SESSION_COOKIE, hub.run(people.start_session(bo.id, "sso")))
    own = hub.delete(f"/api/hub/people/{bo.id}")
    assert own.status_code == 409 and own.json()["detail"]["code"] == "own_account"
    assert hub.delete(f"/api/hub/people/{ana.id}").status_code == 204  # Bo stays Admin


def test_only_an_administrator_removes_people_or_sees_emails(hub):
    invite(hub, email="pat@example.com")  # an open invite
    accept(hub, token_of(invite(hub)["link"]))  # Lena, a Viewer, signed in now
    [open_invite] = hub.get("/api/hub/invites").json()
    assert (open_invite["email"], open_invite["created_by"]) == (None, None)
    lena = next(u for u in _listed(hub) if u["kind"] == "local")
    assert lena["email"] is None
    assert hub.delete(f"/api/hub/people/{lena['id']}").status_code == 403
