"""X102: an administrator removes a person. Their sign-in, sessions, tokens, invites (also the ones
they made), grants and personal accounts go; what they shared goes to someone who can already use
it and open Accounts, else it goes too; the audit history stays."""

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
    _, robot = make_token(hub, {"role": "admin", "app": "omnikrux"})
    bearer = {"Authorization": f"Bearer {robot}"}
    by_robot = hub.post(  # a link Lena's token made
        "/api/hub/invites",
        json={
            "email": "tom@example.com",
            "name": "Tom",
            "grants": [{"role": "viewer", "app": "email"}],
        },
        headers=bearer,
    )
    assert by_robot.status_code == 201, by_robot.text
    personal = _caldav(hub, "lena@example.com")
    shared = _caldav(hub, "team@example.com")
    people = hub.app.state.people
    lena_id = next(u["id"] for u in _listed(hub) if u["kind"] == "local")
    bo = hub.run(people.sso_user("https://idp.example", "bo", "bo@example.com", "Bo", []))
    shares = {"shared_with": [{"kind": "user", "id": bo.id}]}
    assert hub.put(f"/api/hub/accounts/{shared}/shares", json=shares).status_code == 200
    hub.run(people.add_grant("user", bo.id, ADMIN))  # Lena isn't the last administrator
    hub.cookies.clear()
    own = hub.delete(f"/api/hub/people/{lena_id}", headers=bearer)  # not through her own token
    assert own.status_code == 409 and own.json()["detail"]["code"] == "own_account"
    use(hub, lena)
    made = invite(hub, email="sam@example.com")  # a link Lena made for someone else
    use(hub, admin)
    reset = hub.post(f"/api/hub/people/{lena_id}/reset")  # an open reset link
    assert reset.status_code == 201
    mine = _caldav(hub, "glass@example.com")  # the administrator's own, shared with Lena
    to_lena = {"shared_with": [{"kind": "user", "id": lena_id}, {"kind": "user", "id": bo.id}]}
    assert hub.put(f"/api/hub/accounts/{mine}/shares", json=to_lena).status_code == 200

    assert hub.delete(f"/api/hub/people/{lena_id}").status_code == 204

    assert lena_id not in {u["id"] for u in _listed(hub)}
    assert not [g for g in hub.get("/api/hub/grants").json() if g["subject"] == lena_id]
    assert hub.get("/api/hub/invites").json() == []
    # Their session, token, password, reset link and the invite they made stop.
    use(hub, lena)
    assert hub.get("/api/hub/me").json()["user"] is None
    hub.cookies.clear()
    assert hub.get("/api/clusters", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    assert sign_in_with_password(hub, "lena@example.com", key).status_code == 401
    for link in (reset.json()["link"], made["link"], by_robot.json()["link"]):
        gone = hub.post("/api/hub/signin/invite/check", json={"token": token_of(link)})
        assert gone.status_code == 410
    # Their own account is gone; the shared one goes to Bo, who could already use it. The
    # break-glass administrator who removed them had no share, so they still can't use it.
    store = hub.app.state.accounts.store
    assert hub.run(store.get(personal)) is None
    assert hub.run(store.get(shared)).owner_id == bo.id
    use(hub, admin)
    assert shared not in {a["id"] for a in hub.get("/api/hub/accounts").json()["accounts"]}
    assert hub.run(store.get(mine)).shared_with == [{"kind": "user", "id": bo.id}]
    back = hub.put(f"/api/hub/accounts/{mine}/shares", json=to_lena)
    assert back.status_code == 422 and back.json()["detail"]["code"] == "unknown_person"
    [removal] = [
        r for r in hub.run(hub.app.state.audit.list()).records if r.action == "person_remove"
    ]
    assert removal.details["handed_over"] == [
        {"account": "team@example.com", "to": "Bo", "to_id": bo.id}
    ]
    assert removal.details["accounts"] == ["lena@example.com"]
    hub.cookies.set(SESSION_COOKIE, hub.run(people.start_session(bo.id, "sso")))
    seen = {a["id"]: a for a in hub.get("/api/hub/accounts").json()["accounts"]}
    assert seen[shared]["mine"] is True
    unshare = hub.put(f"/api/hub/accounts/{shared}/shares", json={"shared_with": []})
    assert unshare.status_code == 200
    use(hub, admin)
    assert ("person_remove", "succeeded") in audited(hub)
    assert ("invite_accept", "succeeded") in audited(hub)  # the history stays
    # The same email can be invited again, as a new person with only the new grants.
    again, _ = accept(
        hub, token_of(invite(hub, grants=[{"role": "viewer", "app": "email"}])["link"])
    )
    assert again.status_code == 200
    assert {g["role"] for g in hub.get("/api/hub/me").json()["grants"]} == {"viewer"}


def test_a_group_share_goes_to_a_member_and_with_nobody_left_it_goes(hub):
    people = hub.app.state.people
    ana = hub.run(people.sso_user("https://idp.example", "ana", "Ana@Example.com", "Ana", []))
    invite(hub, email="ana@example.com")  # stored in lower case
    # Abe and Cy both open Accounts and are in ops, but Abe hasn't signed in for long: his
    # stored groups may be stale, so the ops mailbox can't go to him.
    abe = hub.run(people.sso_user("https://idp.example", "abe", "abe@example.com", "Abe", ["ops"]))
    cy = hub.run(people.sso_user("https://idp.example", "cy", "cy@example.com", "Cy", ["ops"]))
    for heir in (abe, cy):
        hub.run(people.add_grant("user", heir.id, Grant("viewer", "omnikrux")))
    hub.run(people.start_session(cy.id, "sso"))
    glass = hub.run(people.break_glass())
    store = hub.app.state.accounts.store
    to_ops = _caldav(hub, "ops@example.com")
    to_dan = _caldav(hub, "dan@example.com")
    dan = hub.run(people.sso_user("https://idp.example", "dan", "dan@example.com", "Dan", []))
    hub.run(store.set_people(to_ops, owner_id=ana.id, shared_with=[{"kind": "group", "id": "ops"}]))
    # Shared with Cy and the break-glass administrator who removes Ana: the remover comes first.
    to_both = _caldav(hub, "both@example.com")
    both = [{"kind": "user", "id": cy.id}, {"kind": "user", "id": glass.id}]
    hub.run(store.set_people(to_both, owner_id=ana.id, shared_with=both))
    # Shared only with Dan, who can't open Accounts: nobody can take it.
    hub.run(store.set_people(to_dan, owner_id=ana.id, shared_with=[{"kind": "user", "id": dan.id}]))

    assert hub.delete(f"/api/hub/people/{ana.id}").status_code == 204

    assert hub.run(store.get(to_ops)).owner_id == cy.id
    assert hub.run(store.get(to_both)).owner_id is None  # the break-glass administrator
    assert hub.run(store.get(to_dan)) is None
    assert hub.get("/api/hub/invites").json() == []


def test_compliance_counts_a_removed_person_only_as_a_possible_leaver(hub):
    people = hub.app.state.people
    ana = hub.run(people.sso_user("https://idp.example", "ana", "Ana@example.com", "Ana", []))
    bo = hub.run(people.sso_user("https://idp.example", "bo", "bo@example.com", "Bo", []))
    hub.run(people.start_session(ana.id, "sso"))  # seen, so a policy would count her
    hub.run(people.remove_person(ana.id))
    hub.run(people.remove_person(bo.id))
    bo2 = hub.run(people.sso_user("https://idp.example", "bo2", "bo@example.com", "Bo", []))
    hub.run(people.remove_person(bo2.id))  # removed twice: only the newest row keeps the email
    hub.run(people.sso_user("https://idp.example", "ana2", "ana@example.com", "Ana", []))

    facts = hub.internal("GET", "/internal/compliance", app="compliance").json()
    assert not {ana.id, bo.id} & {p["id"] for p in facts["access"]["people"]}
    users = {
        u["id"]: u
        for u in hub.internal("GET", "/internal/compliance/access", app="compliance").json()[
            "users"
        ]
    }
    assert users[ana.id]["kind"] == "removed" and users[ana.id]["email"] is None  # back as Ana 2
    assert users[bo2.id]["email"] == "bo@example.com"  # a cluster binding still finds Bo
    assert users[bo.id]["email"] is None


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
