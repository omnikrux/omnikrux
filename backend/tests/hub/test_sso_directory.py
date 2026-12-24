"""G2: the hub reads the sign-in provider's directory (read only), pages to the end, matches its
people to OmniKrux users, keeps the last good list when a read fails, and never shows the secret."""

import json
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from google.auth import jwt

from omnikrux.hub.models import HubSetting
from omnikrux.hub.people import directory as directory_module
from omnikrux.hub.people.directory import GOOGLE_DIRECTORY, GOOGLE_TOKEN, GRAPH, READ_KEY
from omnikrux.hub.people.oidc import person_of
from omnikrux.security.identity import HUB_APP
from tests.hub.test_sign_in import make_token

ENTRA = "https://login.microsoftonline.com/tid/v2.0"
ENTRA_TOKEN = "https://login.microsoftonline.com/tid/oauth2/v2.0/token"
SIGN_IN_SECRET = "sign-in-secret-xyz"
URL = "/api/hub/sso/directory"


def use_sso(hub, provider: str, issuer: str) -> None:
    meta = {
        "issuer": issuer,
        "authorization_endpoint": f"{issuer}/authorize",
        "token_endpoint": f"{issuer}/token",
        "jwks_uri": f"{issuer}/keys",
    }
    hub.outside.on(
        "GET", issuer.rstrip("/") + "/.well-known/", lambda r: httpx.Response(200, json=meta)
    )
    body = {"provider": provider, "issuer": issuer, "client_id": "omni"}
    answer = hub.put("/api/hub/sso", json=body | {"client_secret": SIGN_IN_SECRET})
    assert answer.status_code == 200, answer.text


def read_now(hub) -> dict:
    answer = hub.post(f"{URL}/read")
    assert answer.status_code == 200, answer.text
    return answer.json()


def facts(hub) -> dict | None:
    return hub.run(hub.app.state.sso_directory.facts())


def records(hub):
    """Oldest first."""
    return hub.run(hub.app.state.audit.list()).records[::-1]


def everything_shown(hub) -> str:
    """All a person or another app could see: the screen, the facts, the audit log."""
    trail = [(r.action, r.message, r.details) for r in records(hub)]
    return json.dumps([hub.get(URL).json(), facts(hub), trail], default=str)


# Microsoft Entra ID, with its paged Graph answers

USERS = [
    {"id": "oid-ana", "displayName": "Ana", "mail": "ana@example.com", "accountEnabled": True},
    {"id": "oid-bo", "displayName": "Bo", "userPrincipalName": "bo@example.com"}
    | {"accountEnabled": True},
    {"id": "oid-cy", "displayName": "Cy", "mail": "cy@example.com", "accountEnabled": False},
    {"id": "oid-gus", "displayName": "Gus (auditor)", "mail": "gus@audit.example"}
    | {"accountEnabled": True, "userType": "Guest"},
]


@pytest.fixture
def entra(hub):
    """Entra as the sign-in provider, its Graph answering 4 people over 2 pages, 2 groups."""
    use_sso(hub, "entra", ENTRA)
    sent: dict = {"tokens": [], "graph": []}

    def token(request: httpx.Request) -> httpx.Response:
        sent["tokens"].append(parse_qs(request.content.decode()))
        return httpx.Response(200, json={"access_token": "t-1"})

    def graph(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer t-1"
        sent["graph"].append(request.url)
        path = request.url.path.removeprefix("/v1.0/")
        if path == "users":
            if request.url.params.get("page") == "2":
                return httpx.Response(200, json={"value": USERS[2:]})
            return httpx.Response(
                200, json={"value": USERS[:2], "@odata.nextLink": f"{GRAPH}/users?page=2"}
            )
        if path == "groups":
            groups = [{"id": "g-ops", "displayName": "Ops"}, {"id": "g-all", "displayName": "All"}]
            return httpx.Response(200, json={"value": groups})
        members = {"g-ops": ["oid-ana"], "g-all": ["oid-ana", "oid-bo", "oid-cy"]}
        return httpx.Response(200, json={"value": [{"id": i} for i in members[path.split("/")[1]]]})

    hub.outside.on("POST", ENTRA_TOKEN, token)
    hub.outside.on("GET", GRAPH, graph)
    return sent


def test_entra_reads_every_page_and_counts_active_members_not_guests(hub, entra):
    people = hub.app.state.people
    # Entra's sub is per app; the sign-in keeps the oid the directory knows them by.
    ana = hub.run(people.sso_user(ENTRA, "pairwise-ana", "ana@example.com", "Ana", [], "oid-ana"))
    assert hub.put(URL, json={}).status_code == 200  # reuses the sign-in app's client and secret

    shown = read_now(hub)
    assert shown["read_at"] and shown["error"] is None
    assert (shown["people"], shown["counted"], shown["signed_in"]) == (3, 2, 1)
    assert [g["name"] for g in shown["groups"]] == ["All", "Ops"]
    assert entra["tokens"][0]["client_secret"] == [SIGN_IN_SECRET]
    assert entra["tokens"][0]["scope"] == ["https://graph.microsoft.com/.default"]
    assert {u.path for u in entra["graph"]} >= {
        "/v1.0/users",
        "/v1.0/groups/g-ops/transitiveMembers",
    }
    assert all(r.method == "GET" for r in hub.outside.to(GRAPH))  # read only

    found = facts(hub)
    assert found["provider"] == "entra" and found["group"] is None
    assert found["people"] == [
        {"id": "oid-ana", "user_id": ana.id},
        {"id": "oid-bo", "user_id": None},  # never signed in: still counts
    ]
    kept = hub.run(hub.app.state.sso_directory.last())["people"]
    assert [(p["email"], p["groups"]) for p in kept[:2]] == [
        ("ana@example.com", ["g-ops", "g-all"]),
        ("bo@example.com", ["g-all"]),
    ]
    read = [r for r in records(hub) if r.action == "directory_read"]
    assert [(r.outcome, r.details) for r in read] == [("succeeded", {"trigger": "read now"})]
    assert read[0].message == "Read 3 people and 2 groups; 2 count."


def test_only_one_group_counts_when_set_and_it_must_exist(hub, entra):
    hub.put(URL, json={})
    assert hub.put(URL, json={"group": "g-none"}).json()["detail"]["code"] == "unknown_group"
    read_now(hub)
    assert hub.put(URL, json={"group": "g-ops"}).json()["counted"] == 1
    found = facts(hub)
    assert found["group"] == "Ops" and [p["id"] for p in found["people"]] == ["oid-ana"]


def test_a_failed_read_keeps_the_last_list_and_never_shows_the_secret(hub, entra):
    hub.put(URL, json={"client_id": "reader", "secret": "dir-secret-123"})
    good = read_now(hub)
    assert entra["tokens"][0]["client_secret"] == ["dir-secret-123"]

    def refused(request: httpx.Request) -> httpx.Response:
        # A provider that echoes what it was sent must not leak it either.
        said = f"Invalid client secret dir-secret-123 for {request.url.host}"
        return httpx.Response(401, json={"error": "invalid_client", "error_description": said})

    hub.outside.on("POST", ENTRA_TOKEN, refused)
    failed = read_now(hub)
    assert failed["error"].startswith("The directory answered 401: Invalid client secret [secret]")
    assert "permissions" in failed["error"]
    assert failed["failed_at"] and failed["read_at"] == good["read_at"]
    assert (failed["people"], failed["counted"]) == (good["people"], good["counted"])
    found = facts(hub)
    assert found["error"] == failed["error"] and len(found["people"]) == 2
    assert [r.outcome for r in records(hub) if r.action == "directory_read"] == [
        "succeeded",
        "failed",
    ]

    shown = everything_shown(hub)
    assert "dir-secret-123" not in shown and SIGN_IN_SECRET not in shown
    assert hub.get(URL).json()["settings"] == {
        "client_id": "reader",
        "admin_email": None,
        "group": None,
        "secret_saved": True,
    }
    stored = hub.run(_setting(hub, "directory"))
    assert "dir-secret-123" not in stored  # encrypted at rest

    changes = [r.details for r in records(hub) if r.action == "directory_change"]
    assert changes[0]["secret"] == "new" and "dir-secret-123" not in json.dumps(changes)
    hub.put(URL, json={"client_id": "reader"})  # no secret given: the saved one stays
    assert [r.details for r in records(hub) if r.action == "directory_change"][-1]["secret"] == (
        "kept"
    )
    hub.outside.on("POST", ENTRA_TOKEN, lambda r: httpx.Response(200, json={"access_token": "t-1"}))
    assert read_now(hub)["error"] is None


async def _setting(hub, key: str) -> str:
    async with hub.app.state.sessionmaker() as session:
        return (await session.get(HubSetting, key)).value


def test_a_next_page_at_another_address_is_refused(hub, entra):
    hub.put(URL, json={})

    def elsewhere(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"value": USERS[:1], "@odata.nextLink": "https://evil.example/users"}
        )

    hub.outside.on("GET", f"{GRAPH}/users", elsewhere)
    assert "another address" in read_now(hub)["error"]
    assert hub.outside.to("https://evil.example") == []
    assert facts(hub)["people"] == []  # nothing read yet, nothing shown as read


def test_a_directory_past_the_cap_fails_rather_than_counting_part_of_it(hub, entra, monkeypatch):
    hub.put(URL, json={})
    monkeypatch.setattr(directory_module, "CAP", 2)
    shown = read_now(hub)
    assert "more than 2 entries" in shown["error"] and shown["read_at"] is None


def test_unreachable_provider_and_bad_answers_are_read_failures(hub, entra):
    hub.put(URL, json={})
    hub.outside.on("GET", f"{GRAPH}/users", lambda r: httpx.Response(200, text="<html>"))
    assert read_now(hub)["error"] == "The directory's answer isn't JSON."
    hub.outside.routes = [r for r in hub.outside.routes if not r[1].startswith(GRAPH)]
    assert "didn't answer" in read_now(hub)["error"]


def test_changing_the_sign_in_provider_drops_the_directory(hub, entra):
    hub.put(URL, json={"secret": "dir-secret-123"})
    read_now(hub)
    use_sso(hub, "okta", "https://acme.okta.com")
    shown = hub.get(URL).json()
    assert shown["provider"] == "okta" and shown["settings"] is None and shown["people"] == 0
    assert facts(hub) is None
    answer = hub.put(URL, json={})  # Okta's API token is its own, the old secret is not reused
    assert answer.json()["detail"]["code"] == "secret_needed"


def test_removing_the_directory_forgets_the_list_and_is_audited(hub, entra):
    hub.put(URL, json={})
    read_now(hub)
    removed = hub.put(URL, content="null", headers={"Content-Type": "application/json"})
    shown = removed.json()
    assert shown["settings"] is None and shown["read_at"] is None and facts(hub) is None
    assert [r.details for r in records(hub) if r.action == "directory_change"][-1] is None
    assert hub.post(f"{URL}/read").json()["detail"]["code"] == "not_set_up"


def test_one_read_at_a_time(hub, entra):
    hub.put(URL, json={})
    lock = hub.app.state.sso_directory.reading
    hub.run(lock.acquire())
    try:
        assert hub.post(f"{URL}/read").json()["detail"]["code"] == "reading"
        assert hub.get(URL).json()["reading"] is True
        # Stopping under a running read would let it write the list back.
        refused = hub.put(URL, content="null", headers={"Content-Type": "application/json"})
        assert refused.json()["detail"]["code"] == "reading"
    finally:
        lock.release()


def test_it_reads_once_a_day(hub, entra):
    directory = hub.app.state.sso_directory
    assert hub.run(directory.due()) is False  # nothing set up
    hub.put(URL, json={})
    assert hub.run(directory.due()) is True
    read_now(hub)
    assert hub.run(directory.due()) is False
    last = hub.run(directory.last())
    old = (datetime.now(UTC) - timedelta(days=1, minutes=1)).isoformat()
    hub.run(directory._put(READ_KEY, last | {"read_at": old}))
    assert hub.run(directory.due()) is True
    hub.run(directory.read("hub", "daily"))
    assert [r.details for r in records(hub) if r.action == "directory_read"][-1] == {
        "trigger": "daily"
    }


def test_a_viewer_reads_the_status_but_only_an_admin_changes_or_reads_now(hub, entra):
    hub.put(URL, json={})
    _, token = make_token(hub, {"role": "viewer", "app": HUB_APP})
    hub.cookies.clear()
    bearer = {"Authorization": f"Bearer {token}"}
    assert hub.get(URL, headers=bearer).status_code == 200
    assert hub.put(URL, headers=bearer, json={}).status_code == 403
    assert hub.post(f"{URL}/read", headers=bearer).status_code == 403


def test_a_generic_provider_has_no_directory(hub):
    use_sso(hub, "oidc", "https://idp.example")
    shown = hub.get(URL).json()
    assert shown["supported"] is False and shown["settings"] is None
    assert hub.put(URL, json={}).json()["detail"]["code"] == "no_directory"
    assert facts(hub) is None


def test_sign_in_keeps_the_id_the_directory_knows():
    claims = {"sub": "pairwise", "oid": "oid-1", "email": "ana@example.com"}
    assert person_of(claims, None, "entra").directory_id == "oid-1"
    assert person_of(claims, None, "okta").directory_id == "pairwise"


# Okta, Keycloak, Authentik and Google


def test_okta_follows_the_link_header_and_matches_by_email(hub):
    issuer = "https://acme.okta.com"
    use_sso(hub, "okta", issuer)
    assert hub.put(URL, json={}).json()["detail"]["code"] == "secret_needed"
    assert hub.put(URL, json={"secret": "okta-token"}).status_code == 200

    def okta(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "SSWS okta-token"
        path = request.url.path
        if path == "/api/v1/users" and "after" not in request.url.params:
            link = f'<{issuer}/api/v1/users?after=u2&limit=200>; rel="next"'
            first = [
                {"id": "u1", "status": "ACTIVE", "profile": {"email": "ana@example.com"}}
                | {"profile": {"email": "ana@example.com", "firstName": "Ana", "lastName": "R"}},
                {"id": "u2", "status": "SUSPENDED", "profile": {"login": "bo@example.com"}},
            ]
            return httpx.Response(200, json=first, headers={"Link": link})
        if path == "/api/v1/users":
            return httpx.Response(200, json=[{"id": "u3", "status": "ACTIVE", "profile": {}}])
        if path == "/api/v1/groups":
            return httpx.Response(200, json=[{"id": "g1", "profile": {"name": "Everyone"}}])
        return httpx.Response(200, json=[{"id": "u1"}, {"id": "u3"}])

    hub.outside.on("GET", f"{issuer}/api/v1/", okta)
    # Signed in before G2 under another subject: the unique email still finds them.
    ana = hub.run(hub.app.state.people.sso_user(issuer, "old-sub", "ANA@example.com", "Ana", []))
    shown = read_now(hub)
    assert shown["error"] is None and (shown["people"], shown["counted"]) == (3, 2)
    found = facts(hub)
    assert found["people"] == [{"id": "u1", "user_id": ana.id}, {"id": "u3", "user_id": None}]


def test_an_email_two_people_here_share_matches_nobody(hub):
    directory = hub.app.state.sso_directory
    people = hub.app.state.people
    hub.run(people.sso_user("https://acme.okta.com", "a", "same@example.com", "A", []))
    hub.run(people.sso_user("https://acme.okta.com", "b", "same@example.com", "B", []))
    person = {"id": "u9", "email": "same@example.com"}
    assert hub.run(directory.matched([person], "https://acme.okta.com")) == {}


def test_an_email_two_directory_people_share_never_credits_the_other(hub):
    directory = hub.app.state.sso_directory
    okta = "https://acme.okta.com"
    ana = hub.run(hub.app.state.people.sso_user(okta, "p2", "ana@example.com", "Ana", []))
    twins = [{"id": "p1", "email": "ana@example.com"}, {"id": "p2", "email": "ANA@example.com"}]
    assert hub.run(directory.matched(twins, okta)) == {"p2": ana.id}  # p1 must still accept
    # A user someone matched by id is never handed to another person by email.
    other = [{"id": "p2", "email": "x@example.com"}, {"id": "p3", "email": "ana@example.com"}]
    assert hub.run(directory.matched(other, okta)) == {"p2": ana.id}


def test_an_empty_read_or_a_vanished_group_fails_and_keeps_the_list(hub, entra):
    hub.put(URL, json={})
    read_now(hub)
    assert hub.put(URL, json={"group": "g-ops"}).status_code == 200
    groups = [{"id": "g-all", "displayName": "All"}]
    hub.outside.on("GET", f"{GRAPH}/groups", lambda r: httpx.Response(200, json={"value": groups}))
    gone = read_now(hub)
    assert "no longer in the directory" in gone["error"] and gone["counted"] == 1
    assert hub.put(URL, json={"group": "g-ops"}).status_code == 200  # the saved one stays editable
    hub.outside.on("GET", f"{GRAPH}/users", lambda r: httpx.Response(200, json={"value": []}))
    assert "listed nobody" in read_now(hub)["error"]
    assert hub.get(URL).json()["people"] == 3  # the last good list


def test_the_secret_is_scrubbed_before_the_reason_is_cut(hub, entra):
    hub.put(URL, json={"secret": "dir-secret-123"})
    said = "x" * 195 + "dir-secret-123"  # the cut at 200 would split it

    def refused(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": "invalid_client", "error_description": said})

    hub.outside.on("POST", ENTRA_TOKEN, refused)
    error = read_now(hub)["error"]
    assert "dir-sec" not in error and "[secr" in error


def test_a_new_issuer_needs_its_own_sign_in_secret(hub, entra):
    other = "https://login.microsoftonline.com/other/v2.0"
    use_sso(hub, "entra", ENTRA)
    meta = {"issuer": other, "authorization_endpoint": "a", "token_endpoint": "t", "jwks_uri": "j"}
    hub.outside.on("GET", other + "/.well-known/", lambda r: httpx.Response(200, json=meta))
    body = {"provider": "entra", "issuer": other, "client_id": "omni"}
    assert hub.put("/api/hub/sso", json=body).json()["detail"]["code"] == "secret_needed"
    same = {"provider": "entra", "issuer": ENTRA, "client_id": "omni2"}
    assert hub.put("/api/hub/sso", json=same).status_code == 200  # same issuer keeps it


def test_keycloak_pages_by_first_and_max_and_skips_service_accounts(hub):
    issuer = "https://kc.example/realms/acme"
    use_sso(hub, "keycloak", issuer)
    assert hub.put(URL, json={}).status_code == 200  # the sign-in client's service account
    users = [{"id": f"k{i}", "username": f"u{i}", "enabled": True} for i in range(500)]
    users += [
        {"id": "k-off", "username": "off", "enabled": False},
        {"id": "k-svc", "username": "service-account-omni", "enabled": True},
    ]
    hub.outside.on(
        "POST",
        f"{issuer}/protocol/openid-connect/token",
        lambda r: httpx.Response(200, json={"access_token": "kc"}),
    )

    def admin(request: httpx.Request) -> httpx.Response:
        first, size = int(request.url.params["first"]), int(request.url.params["max"])
        path = request.url.path.removeprefix("/admin/realms/acme/")
        rows = {"users": users, "groups": [{"id": "g1", "name": "Staff"}]}.get(path)
        rows = rows if rows is not None else [{"id": "k1"}]
        return httpx.Response(200, json=rows[first : first + size])

    hub.outside.on("GET", "https://kc.example/admin/realms/acme/", admin)
    shown = read_now(hub)
    assert shown["error"] is None and (shown["people"], shown["counted"]) == (501, 500)
    calls = [
        c.url.params["first"] for c in hub.outside.to("https://kc.example/admin/realms/acme/users")
    ]
    assert calls == ["0", "500"]


def test_authentik_pages_and_counts_internal_people_only(hub):
    issuer = "https://ak.example/application/o/omnikrux/"
    use_sso(hub, "authentik", issuer)
    hub.put(URL, json={"secret": "ak-token"})

    def users(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer ak-token"
        if request.url.params["page"] == "1":
            rows = [
                {"uid": "h1", "name": "Ana", "email": "ana@example.com", "is_active": True}
                | {"type": "internal", "groups_obj": [{"pk": "p1", "name": "Ops"}]},
                {"uid": "h2", "name": "Ext", "is_active": True, "type": "external"},
            ]
            return httpx.Response(200, json={"results": rows, "pagination": {"next": 2}})
        rows = [{"uid": "h3", "username": "cy", "is_active": False, "type": "internal"}]
        return httpx.Response(200, json={"results": rows, "pagination": {"next": 0}})

    hub.outside.on("GET", "https://ak.example/api/v3/core/users/", users)
    shown = read_now(hub)
    assert (shown["people"], shown["counted"], shown["groups"]) == (
        2,
        1,
        [{"id": "p1", "name": "Ops"}],
    )


@pytest.fixture
def google_key() -> str:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    return json.dumps(
        {
            "type": "service_account",
            "client_email": "reader@project.iam.gserviceaccount.com",
            "private_key_id": "k1",
            "private_key": pem,
            "token_uri": GOOGLE_TOKEN,
        }
    )


def test_google_acts_as_the_admin_and_pages_by_token(hub, google_key):
    use_sso(hub, "google", "https://accounts.google.com")
    assert hub.put(URL, json={"secret": google_key}).json()["detail"]["code"] == "admin_needed"
    bad = hub.put(URL, json={"admin_email": "admin@example.com", "secret": "{}"})
    assert bad.json()["detail"]["code"] == "bad_key"
    ok = hub.put(URL, json={"admin_email": "admin@example.com", "secret": google_key})
    assert ok.status_code == 200, ok.text
    sent = {}

    def token(request: httpx.Request) -> httpx.Response:
        form = parse_qs(request.content.decode())
        sent["claims"] = jwt.decode(form["assertion"][0], verify=False)
        return httpx.Response(200, json={"access_token": "g-1"})

    def admin(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer g-1"
        path = request.url.path.removeprefix("/admin/directory/v1/")
        if path == "users" and "pageToken" not in request.url.params:
            row = {"id": "1", "primaryEmail": "ana@example.com", "name": {"fullName": "Ana"}}
            return httpx.Response(200, json={"users": [row], "nextPageToken": "p2"})
        if path == "users":
            row = {"id": "2", "primaryEmail": "bo@example.com", "suspended": True}
            return httpx.Response(200, json={"users": [row]})
        if path == "groups":
            return httpx.Response(200, json={"groups": [{"id": "g1", "name": "Eng"}]})
        assert request.url.params["includeDerivedMembership"] == "true"
        members = [{"id": "1", "type": "USER"}, {"id": "g9", "type": "GROUP"}]
        return httpx.Response(200, json={"members": members})

    hub.outside.on("POST", GOOGLE_TOKEN, token)
    hub.outside.on("GET", GOOGLE_DIRECTORY, admin)
    shown = read_now(hub)
    assert shown["error"] is None and (shown["people"], shown["counted"]) == (2, 1)
    assert sent["claims"]["sub"] == "admin@example.com"
    assert sent["claims"]["scope"].endswith("admin.directory.group.readonly")
    assert hub.run(hub.app.state.sso_directory.last())["people"][0]["groups"] == ["g1"]
    assert "PRIVATE KEY" not in everything_shown(hub)


def test_the_compliance_access_read_has_everyone_disabled_included(hub, entra):
    """G4: Compliance alone reads every user, grant and token and the whole directory read."""
    people = hub.app.state.people
    ana = hub.run(people.sso_user(ENTRA, "pairwise-ana", "ana@example.com", "Ana", [], "oid-ana"))
    assert hub.put(URL, json={}).status_code == 200
    read_now(hub)
    assert hub.internal("GET", "/internal/compliance/access", app="email").status_code == 403
    answer = hub.internal("GET", "/internal/compliance/access", app="compliance")
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert ana.id in {u["id"] for u in body["users"]} and body["tokens"] == []
    directory = body["directory"]
    assert directory["read_at"] and directory["groups"] == {"g-ops": "Ops", "g-all": "All"}
    assert [(p["id"], p["active"], p["user_id"]) for p in directory["people"]] == [
        ("oid-ana", True, ana.id),
        ("oid-bo", True, None),
        ("oid-cy", False, None),  # disabled: still listed, so a leaver shows
    ]
    assert SIGN_IN_SECRET not in answer.text


def test_the_security_people_read_is_for_security_alone_and_holds_no_secret(hub, entra):
    from omnikrux.security.identity import Grant

    people = hub.app.state.people
    ana = hub.run(people.sso_user(ENTRA, "pairwise-ana", "ana@example.com", "Ana", ["g-ops"], "o1"))
    bo = hub.run(people.sso_user(ENTRA, "pairwise-bo", "bo@example.com", "Bo", [], "o2"))
    hub.run(people.add_grant("user", bo.id, Grant("admin", "kubernetes")))
    hub.run(people.add_grant("group", "g-ops", Grant("operator", "secops")))
    assert hub.internal("GET", "/internal/secops/people", app="compliance").status_code == 403
    answer = hub.internal("GET", "/internal/secops/people", app="secops")
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert {u["id"] for u in body["users"]} >= {ana.id, bo.id}
    assert set(body["users"][0]) == {
        "id",
        "kind",
        "email",
        "name",
        "totp",
        "created_at",
        "last_seen_at",
    }
    mine = {(g["user_id"], g["app"], g["role"]) for g in body["grants"]}
    assert (bo.id, "kubernetes", "admin") in mine and (ana.id, "secops", "operator") in mine
    assert body["tokens"] == []
    hub.run(people.add_grant("user", "gone-user", Grant("admin", "secops")))
    again = hub.internal("GET", "/internal/secops/people", app="secops").json()
    assert all(g["user_id"] != "gone-user" for g in again["grants"])
    assert SIGN_IN_SECRET not in answer.text and "hash" not in answer.text


def test_an_empty_page_with_a_next_link_is_not_the_end(hub, entra):
    def users(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("page") == "2":
            return httpx.Response(200, json={"value": USERS[:1]})
        return httpx.Response(200, json={"value": [], "@odata.nextLink": f"{GRAPH}/users?page=2"})

    hub.outside.on("GET", f"{GRAPH}/users", users)
    hub.put(URL, json={})
    assert read_now(hub)["error"] is None
    assert len(facts(hub)["people"]) == 1


def test_pages_that_never_end_fail_the_read(hub, entra):
    def users(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"value": [], "@odata.nextLink": f"{GRAPH}/users?page=2"})

    hub.outside.on("GET", f"{GRAPH}/users", users)
    hub.put(URL, json={})
    assert "keeps sending pages" in read_now(hub)["error"]
