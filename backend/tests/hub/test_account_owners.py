"""X45: mail and calendar accounts are personal. The owner sees and lends them; others only once
shared; accounts from before sign-in belong to the break-glass administrator."""

from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

from omnikrux.hub.people.gate import SESSION_COOKIE
from omnikrux.joinkey import HEADER as KEY_HEADER
from omnikrux.security.identity import HEADER, Grant, Identity
from tests.hub.conftest import GOOGLE_TOKEN, INTERNAL, token_answer
from tests.hub.split import KEYS
from tests.hub.test_accounts_api import _caldav
from tests.hub.test_nextcloud import Cloud, _start, _status

ISSUER = "https://idp.example"
EMAIL_OPERATOR = Grant("operator", "email")


def _person(hub, name, groups=(), grant=EMAIL_OPERATOR):
    people = hub.app.state.people
    user = hub.run(people.sso_user(ISSUER, name, f"{name}@example.com", name, list(groups)))
    if grant:
        hub.run(people.add_grant("user", user.id, grant))
    return user


def _as(hub, user):
    hub.cookies.set(SESSION_COOKIE, hub.run(hub.app.state.people.start_session(user.id, "sso")))


def _for(hub, user, method, path, **options):
    """A call from Email on behalf of `user` (None: Email's own background work)."""
    headers = {KEY_HEADER: KEYS["email"]}
    if user is not None:
        grants = (Grant("viewer", "email"),)
        headers[HEADER] = Identity("user", user.id, user.name, user.id, "sso", grants).encode()
    return hub.request(method, INTERNAL + path, headers=headers, **options)


def _listed(hub) -> list[str]:
    return [a["id"] for a in hub.get("/api/hub/accounts").json()["accounts"]]


def _lend(hub, user, account_id):
    body = {"need": "calendar"}
    return _for(hub, user, "POST", f"/internal/accounts/{account_id}/credentials", json=body)


def test_a_mailbox_is_invisible_to_others_until_its_owner_shares_it(hub):
    hub.register("email", ["mail.read", "mail.send", "calendar"])
    ana, bo = _person(hub, "ana"), _person(hub, "bo")
    _as(hub, ana)
    account = _caldav(hub)["id"]
    [own] = hub.get("/api/hub/accounts").json()["accounts"]
    assert (own["mine"], own["owner"], own["shared_with"]) == (True, "ana", [])
    _as(hub, bo)
    assert _listed(hub) == []
    assert _for(hub, bo, "GET", "/internal/accounts?app=email").json()["accounts"] == []
    assert _lend(hub, bo, account).status_code == 404
    assert hub.patch(f"/api/hub/accounts/{account}", json={"name": "x"}).status_code == 404
    # Ana shares it with Bo: Bo uses it but cannot change it or see who else has it.
    _as(hub, ana)
    shares = {"shared_with": [{"kind": "user", "id": bo.id}]}
    assert hub.put(f"/api/hub/accounts/{account}/shares", json=shares).status_code == 200
    _as(hub, bo)
    [seen] = hub.get("/api/hub/accounts").json()["accounts"]
    assert (seen["id"], seen["mine"], seen["owner"], seen["shared_with"]) == (
        account,
        False,
        "ana",
        None,
    )
    assert _lend(hub, bo, account).status_code == 200
    renamed = hub.patch(f"/api/hub/accounts/{account}", json={"name": "x"})
    assert renamed.status_code == 403 and renamed.json()["detail"]["code"] == "not_owner"
    assert hub.delete(f"/api/hub/accounts/{account}").status_code == 403
    # Unshared: gone again.
    _as(hub, ana)
    hub.put(f"/api/hub/accounts/{account}/shares", json={"shared_with": []})
    _as(hub, bo)
    assert _listed(hub) == [] and _lend(hub, bo, account).status_code == 404
    # Email's background sync still lists and borrows it, with no person.
    assert [
        a["id"] for a in _for(hub, None, "GET", "/internal/accounts?app=email").json()["accounts"]
    ] == [account]
    assert _lend(hub, None, account).status_code == 200


def test_a_group_share_follows_the_groups_from_single_sign_on(hub):
    hub.register("email", ["mail.read", "mail.send", "calendar"])
    ana, cy = _person(hub, "ana"), _person(hub, "cy", groups=["ops"])
    _as(hub, ana)
    account = _caldav(hub)["id"]
    shares = {"shared_with": [{"kind": "group", "id": "ops"}] * 2}
    shared = hub.put(f"/api/hub/accounts/{account}/shares", json=shares).json()
    assert shared["shared_with"] == [{"kind": "group", "id": "ops"}]
    _as(hub, cy)
    assert _listed(hub) == [account]
    # E18: Email learns who may use the mailbox now, the owner and the group's members
    [seen] = _for(hub, cy, "GET", "/internal/accounts?app=email").json()["accounts"]
    assert sorted(seen["people"]) == sorted([ana.id, cy.id])
    _as(hub, ana)
    unknown = {"shared_with": [{"kind": "user", "id": "nobody"}]}
    answer = hub.put(f"/api/hub/accounts/{account}/shares", json=unknown)
    assert answer.status_code == 422 and answer.json()["detail"]["code"] == "unknown_person"
    picker = hub.get("/api/hub/accounts/people").json()
    assert picker["groups"] == ["ops"]
    assert {u["name"] for u in picker["users"]} >= {"ana", "cy"}
    assert set(picker["users"][0]) == {"id", "name"}  # no emails for the picker
    assert picker["me"] == ana.id


def test_older_accounts_belong_to_the_administrator_who_hands_them_over(hub):
    old = _caldav(hub)["id"]  # signed in as the break-glass administrator
    ana = _person(hub, "ana")
    assert hub.get("/api/hub/accounts").json()["accounts"][0]["mine"] is True
    assert hub.run(hub.app.state.accounts.store.get(old)).owner_id is None
    moved = hub.put(f"/api/hub/accounts/{old}/owner", json={"user_id": ana.id})
    assert moved.status_code == 200 and moved.json()["mine"] is False
    assert _listed(hub) == []
    actions = [r.action for r in hub.run(hub.app.state.audit.list()).records]
    assert "account_owner" in actions
    _as(hub, ana)
    assert _listed(hub) == [old]
    assert hub.put(f"/api/hub/accounts/{old}/owner", json={"user_id": "x"}).status_code == 422


def test_an_account_goes_only_to_someone_who_can_open_accounts(hub):
    old = _caldav(hub)["id"]
    kay = _person(hub, "kay", grant=Grant("viewer", "kubernetes"))
    mel = _person(hub, "mel", grant=Grant("member", "email"))  # Member: nothing in Email
    picker = hub.get("/api/hub/accounts/people").json()
    assert {kay.id, mel.id}.isdisjoint({u["id"] for u in picker["users"]})
    for who in (kay, mel):
        refused = hub.put(f"/api/hub/accounts/{old}/owner", json={"user_id": who.id})
        assert refused.status_code == 422
    assert hub.run(hub.app.state.accounts.store.get(old)).owner_id is None


def test_a_sign_in_started_by_one_person_cannot_be_finished_by_another(hub):
    hub.put("/api/hub/oauth-clients/google", json={"client_id": "cid", "client_secret": "cs"})
    hub.outside.on("POST", GOOGLE_TOKEN, lambda request: token_answer(refresh="rt-1"))
    ana, bo = _person(hub, "ana"), _person(hub, "bo")
    _as(hub, ana)
    start = hub.post("/api/hub/accounts/oauth/start", json={"provider": "google"}).json()
    state = parse_qs(urlsplit(start["authorize_url"]).query)["state"][0]
    cloud = Cloud(hub)
    sid = _start(hub).json()["sign_in_id"]
    _as(hub, bo)
    back = hub.get(
        "/api/hub/oauth/callback", params={"state": state, "code": "c"}, follow_redirects=False
    )
    assert "sign_in_failed" in back.headers["location"]
    assert hub.delete(f"/api/hub/accounts/nextcloud/{sid}").status_code == 200  # not Bo's to end
    _as(hub, ana)
    assert _status(hub, sid)["status"] != "expired"
    _as(hub, bo)
    cloud.grant = True
    assert _status(hub, sid)["status"] == "expired"
    assert _listed(hub) == []
    _as(hub, ana)
    assert _listed(hub) == []


def test_someone_else_cannot_connect_an_address_already_connected(hub):
    ana, bo = _person(hub, "ana"), _person(hub, "bo")
    _as(hub, ana)
    _caldav(hub)
    _as(hub, bo)
    body = {
        "provider": "caldav",
        "address": "ana@example.com",
        "username": "ana",
        "password": "pw",
        "caldav": {"url": "https://dav.example.com/"},
    }
    answer = hub.post("/api/hub/accounts/password", json=body)
    assert answer.status_code == 409 and answer.json()["detail"]["code"] == "account_taken"
    _as(hub, ana)
    assert hub.post("/api/hub/accounts/password", json=body).status_code == 201  # Ana again


def test_only_people_with_mail_or_calendar_or_console_grants_manage_accounts(hub):
    kube = _person(hub, "kim", grant=Grant("viewer", "kubernetes"))
    cal = _person(hub, "cal", grant=Grant("viewer", "calendar"))
    _as(hub, kube)
    assert hub.get("/api/hub/accounts").status_code == 403
    _as(hub, cal)
    assert hub.get("/api/hub/accounts").status_code == 200
    assert hub.get("/api/hub/oauth-clients").status_code == 200
    change = hub.put("/api/hub/oauth-clients/google", json={"client_id": "x"})
    assert change.status_code == 403


def test_reaching_out_to_a_server_takes_an_operator(hub):
    """Connecting or testing an account opens a connection to any host: not for readers."""
    probe = {"protocol": "imap", "server": {"host": "10.0.0.5", "port": 6443, "security": "none"}}
    readers = [
        _person(hub, "vic", grant=Grant("viewer", "email")),
        _person(hub, "aud", grant=Grant("auditor", "omnikrux")),
        _person(hub, "opo", grant=Grant("operator", "omnikrux")),
    ]
    for reader in readers:
        _as(hub, reader)
        assert hub.get("/api/hub/accounts").status_code == 200
        for path in ("cert-fingerprint", "password/test", "password"):
            answer = hub.post(f"/api/hub/accounts/{path}", json=probe)
            assert answer.status_code == 403, (reader.name, path)
        assert "Operator on Email or Calendar" in answer.json()["detail"]["message"]
    _as(hub, _person(hub, "ops", grant=Grant("operator", "calendar")))
    assert hub.post("/api/hub/accounts/cert-fingerprint", json=probe).status_code != 403


def test_notices_about_an_account_reach_only_its_users(hub):
    ana, bo = _person(hub, "ana"), _person(hub, "bo")
    _as(hub, ana)
    account = _caldav(hub)["id"]
    notices = hub.app.state.notices
    hub.run(notices.add("email", "Not sent", None, None, "warning", account))
    hub.run(notices.add("email", "For all", None, None, "info"))
    titles = {n["title"] for n in hub.get("/api/hub/notices").json()["notices"]}
    assert {"Not sent", "For all"} <= titles
    _as(hub, bo)
    titles = {n["title"] for n in hub.get("/api/hub/notices").json()["notices"]}
    assert "For all" in titles and "Not sent" not in titles


def test_a_persons_own_agent_reaches_that_persons_mailbox_and_calendar_only(hub):
    """X172: Email and Calendar find the account for a change through the identity the hub sends
    an applying agent's write, so a draft or a task lands with the agent's maker, never anyone
    else and never the token's own."""
    hub.register("email", ["mail.read", "mail.send", "calendar"])
    hub.register("calendar", ["calendar"])
    people = hub.app.state.people
    ana, bo = _person(hub, "ana"), _person(hub, "bo")
    _as(hub, ana)
    account = _caldav(hub)["id"]

    def acting(user):
        hub.run(people.add_grant("user", user.id, Grant("operator", "assistant")))
        maker = Identity("user", user.id, user.name, user.id, "sso")
        ends = datetime.now(UTC) + timedelta(days=1)
        _, made = hub.run(
            people.create_token("laptop agent", maker, ends, [Grant("operator", "assistant")])
        )
        hub.run(people.set_agent_switches(made["id"], False, True))
        return hub.run(people.agent_acting(made["id"]))

    for user, expected in ((ana, [account]), (bo, [])):
        who = acting(user)
        assert who.person == user.id
        for app in ("email", "calendar"):
            headers = {KEY_HEADER: KEYS[app], HEADER: who.for_app(app).encode()}
            listed = hub.get(f"{INTERNAL}/internal/accounts?app={app}", headers=headers)
            assert [a["id"] for a in listed.json()["accounts"]] == expected


def test_the_new_owner_leaves_the_share_list(hub):
    account = _caldav(hub)["id"]
    bo = _person(hub, "bo")
    shares = {"shared_with": [{"kind": "user", "id": bo.id}, {"kind": "group", "id": "ops"}]}
    hub.run(hub.app.state.accounts.store.set_people(account, **shares))
    hub.run(hub.app.state.accounts.store.set_people(account, bo.id, owner_id=bo.id))
    left = hub.run(hub.app.state.accounts.store.get(account)).shared_with
    assert left == [{"kind": "group", "id": "ops"}]


def test_who_uses_agrees_with_usable_by():
    """E18: the people list Email gets must follow the same rule as the hub's own access check."""
    from omnikrux.hub.accounts.service import who_uses
    from omnikrux.hub.accounts.store import Account
    from omnikrux.hub.people.store import Person

    users = [
        {"id": "u-ana", "kind": "sso", "groups": ["ops"]},
        {"id": "u-bo", "kind": "sso", "groups": []},
        {"id": "u-cy", "kind": "sso", "groups": ["dev"]},
        {"id": "u-root", "kind": "break_glass", "groups": []},
    ]
    shares = [[], [{"kind": "user", "id": "u-bo"}], [{"kind": "group", "id": "ops"}]]
    for owner in ("u-ana", None):
        for shared in shares:
            account = Account(
                "a", "google", "x@y", "x", "ok", [], [], None, None, None, owner, shared
            )
            asked = [
                u["id"]
                for u in users
                if account.usable_by(
                    Person(u["id"], frozenset(u["groups"]), u["kind"] == "break_glass")
                )
            ]
            assert who_uses(account, users) == asked
