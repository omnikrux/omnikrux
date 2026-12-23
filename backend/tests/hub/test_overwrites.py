"""A save never silently replaces what someone else saved (X150d): account shares, session
settings, sign-in, directory, channel settings. Two savers one after the other, and at once."""

import asyncio

import httpx

from tests.hub.test_account_owners import _as, _person
from tests.hub.test_accounts_api import _caldav
from tests.hub.test_sso_directory import ENTRA, SIGN_IN_SECRET, URL, entra, use_sso  # noqa: F401

SLACK = "https://hooks.slack.com/services/T000/B000/planted-secret-value"
NTFY = "https://ntfy.example"


def at_once(hub, *calls):
    """Each call is (method, path, json); all run together in the hub's own event loop."""

    async def run():
        return await asyncio.gather(
            *(asyncio.to_thread(hub.request, m, p, json=j) for m, p, j in calls)
        )

    return hub.run(run())


def audit_count(hub, action):
    return sum(1 for r in hub.run(hub.app.state.audit.list()).records if r.action == action)


# --- who an account is shared with (a whole list: stamped) ---------------------------------


def _shared(hub):
    ana = _person(hub, "ana")
    _as(hub, ana)
    account = _caldav(hub)["id"]
    bo, cy = _person(hub, "bo"), _person(hub, "cy")
    share = lambda u: {"kind": "user", "id": u.id}
    return account, f"/api/hub/accounts/{account}/shares", share(bo), share(cy)


def _version(hub):
    [one] = hub.get("/api/hub/accounts").json()["accounts"]
    return one["version"], one["shared_with"]


def test_a_stale_share_is_refused_and_the_first_one_stays(hub):
    _, path, bo, cy = _shared(hub)
    opened, _ = _version(hub)
    first = hub.put(path, json={"shared_with": [bo], "version": opened})
    assert first.status_code == 200 and first.json()["version"] != opened
    late = hub.put(path, json={"shared_with": [cy], "version": opened})
    assert (late.status_code, late.json()["detail"]["code"]) == (409, "changed")
    assert _version(hub)[1] == [bo]
    assert audit_count(hub, "account_share") == 1  # none for the refused one
    # the fresh stamp works, order does not matter, and a script without a version still works
    fresh = hub.put(path, json={"shared_with": [cy, bo], "version": first.json()["version"]})
    assert fresh.status_code == 200
    assert hub.put(path, json={"shared_with": []}).status_code == 200


def test_the_share_stamp_moves_only_when_the_people_do(hub):
    account, path, bo, _ = _shared(hub)
    opened, _ = _version(hub)
    assert _version(hub)[0] == opened  # a refresh moves nothing
    hub.patch(f"/api/hub/accounts/{account}", json={"name": "Renamed"})
    assert _version(hub)[0] == opened  # nor does a rename
    hub.put(path, json={"shared_with": [bo]})
    assert _version(hub)[0] != opened


def test_two_share_saves_at_once_one_wins(hub):
    _, path, bo, cy = _shared(hub)
    opened, _ = _version(hub)
    a, b = at_once(
        hub,
        ("PUT", path, {"shared_with": [bo], "version": opened}),
        ("PUT", path, {"shared_with": [cy], "version": opened}),
    )
    assert sorted([a.status_code, b.status_code]) == [200, 409]


def test_a_share_for_a_removed_account_is_gone(hub):
    account, path, bo, _ = _shared(hub)
    opened, _ = _version(hub)
    assert hub.delete(f"/api/hub/accounts/{account}").status_code in (200, 204)
    assert hub.put(path, json={"shared_with": [bo], "version": opened}).status_code == 404


# --- session settings (separate values: only what was sent) ---------------------------------

SESSIONS = "/api/hub/session-settings"


def test_session_settings_keep_what_a_colleague_saved(hub):
    assert hub.put(SESSIONS, json={"absolute_hours": 24}).status_code == 200  # the colleague
    assert hub.put(SESSIONS, json={"idle_minutes": 45}).status_code == 200  # this tab: idle only
    shown = hub.get(SESSIONS).json()
    assert (shown["idle_minutes"], shown["absolute_hours"]) == (45, 24)
    assert audit_count(hub, "session_settings_change") == 2


def test_session_settings_are_checked_on_the_merged_values(hub):
    ceiling = hub.get(SESSIONS).json()["max_absolute_hours"]
    assert hub.put(SESSIONS, json={"idle_minutes": 30, "absolute_hours": 8}).status_code == 200
    over = hub.put(SESSIONS, json={"absolute_hours": ceiling + 1})
    assert over.status_code == 422  # the bound on the field itself
    assert hub.get(SESSIONS).json()["absolute_hours"] == 8


def test_two_session_saves_at_once_keep_both(hub):
    hub.put(SESSIONS, json={"idle_minutes": 30, "absolute_hours": 8})
    a, b = at_once(
        hub, ("PUT", SESSIONS, {"idle_minutes": 45}), ("PUT", SESSIONS, {"absolute_hours": 24})
    )
    assert (a.status_code, b.status_code) == (200, 200)
    shown = hub.get(SESSIONS).json()
    assert (shown["idle_minutes"], shown["absolute_hours"]) == (45, 24)


# --- sign-in (separate values; the connection fields go together) ---------------------------

SSO = "/api/hub/sso"


def test_sign_in_saves_only_what_was_sent_and_never_blanks_the_rest(hub):
    use_sso(hub, "entra", ENTRA)
    hub.put(SSO, json={"allowed_domain": "Example.com"})  # a colleague sets the domain
    assert hub.put(SSO, json={"label": "Acme"}).status_code == 200  # this tab: the label only
    saved = hub.get(SSO).json()["settings"]
    assert (saved["allowed_domain"], saved["label"]) == ("example.com", "Acme")
    assert (saved["issuer"], saved["client_id"]) == (ENTRA, "omni")
    assert hub.put(SSO, json={"allowed_domain": ""}).status_code == 200  # empty clears it
    assert hub.get(SSO).json()["settings"]["allowed_domain"] is None


def test_a_stale_connection_save_is_refused_and_the_secret_is_kept(hub):
    use_sso(hub, "entra", ENTRA)
    opened = hub.get(SSO).json()["version"]
    assert hub.put(SSO, json={"client_id": "omni2", "version": opened}).status_code == 200
    late = hub.put(SSO, json={"client_id": "omni3", "version": opened})
    assert (late.status_code, late.json()["detail"]["code"]) == (409, "changed")
    assert hub.get(SSO).json()["settings"]["client_id"] == "omni2"
    assert hub.run(hub.app.state.people.sso_secret()) == SIGN_IN_SECRET
    # the stamp never holds the secret: a new secret alone leaves it as it was
    version = hub.get(SSO).json()["version"]
    hub.put(SSO, json={"client_secret": "another-secret"})
    assert hub.get(SSO).json()["version"] == version


def test_a_refused_sign_in_save_changes_nothing(hub):
    use_sso(hub, "entra", ENTRA)
    before = hub.run(hub.app.state.people.sso())
    other = "https://login.microsoftonline.com/other/v2.0"
    hub.outside.on("GET", other + "/.well-known/", lambda r: httpx.Response(404))
    for body, code in [
        ({"issuer": other}, "issuer_unreachable"),
        ({"issuer": "http://idp.example/path"}, "bad_issuer"),
    ]:
        answer = hub.put(SSO, json=body)
        assert answer.json()["detail"]["code"] == code
    assert hub.run(hub.app.state.people.sso()) == before
    assert hub.run(hub.app.state.people.sso_secret()) == SIGN_IN_SECRET


def test_a_new_sign_in_needs_the_whole_connection(hub):
    answer = hub.put(SSO, json={"label": "Acme"})
    assert answer.status_code == 422 and answer.json()["detail"]["code"] == "incomplete"
    assert hub.get(SSO).json()["configured"] is False


def test_a_new_issuer_still_needs_its_own_secret_when_only_it_is_sent(hub):
    use_sso(hub, "entra", ENTRA)
    other = "https://login.microsoftonline.com/other/v2.0"
    meta = {"issuer": other, "authorization_endpoint": "a", "token_endpoint": "t", "jwks_uri": "j"}
    hub.outside.on("GET", other + "/.well-known/", lambda r: httpx.Response(200, json=meta))
    assert hub.put(SSO, json={"issuer": other}).json()["detail"]["code"] == "secret_needed"
    assert hub.get(SSO).json()["settings"]["issuer"] == ENTRA


def test_two_connection_saves_at_once_one_wins(hub):
    use_sso(hub, "entra", ENTRA)
    opened = hub.get(SSO).json()["version"]
    a, b = at_once(
        hub,
        ("PUT", SSO, {"client_id": "one", "version": opened}),
        ("PUT", SSO, {"client_id": "two", "version": opened}),
    )
    assert sorted([a.status_code, b.status_code]) == [200, 409]


# --- directory (separate values: an unsent field keeps what is saved) -----------------------


def test_a_directory_save_keeps_the_fields_it_did_not_send(hub, entra):  # noqa: F811
    assert hub.put(URL, json={"secret": "dir-secret-123", "client_id": "app-1"}).status_code == 200
    assert hub.put(URL, json={"admin_email": "a@example.com"}).status_code == 200
    saved = hub.get(URL).json()["settings"]
    assert (saved["client_id"], saved["admin_email"]) == ("app-1", "a@example.com")
    assert saved["secret_saved"] is True
    assert hub.put(URL, json={"client_id": ""}).status_code == 200  # empty clears
    assert hub.get(URL).json()["settings"]["client_id"] is None


def test_two_directory_saves_at_once_keep_both(hub, entra):  # noqa: F811
    hub.put(URL, json={"secret": "dir-secret-123"})
    a, b = at_once(
        hub, ("PUT", URL, {"client_id": "app-1"}), ("PUT", URL, {"admin_email": "a@example.com"})
    )
    assert (a.status_code, b.status_code) == (200, 200)
    saved = hub.get(URL).json()["settings"]
    assert (saved["client_id"], saved["admin_email"]) == ("app-1", "a@example.com")


def test_a_directory_save_for_another_provider_is_refused(hub, entra):  # noqa: F811
    hub.put(URL, json={"secret": "dir-secret-123"})
    answer = hub.put(URL, json={"provider": "google", "client_id": "late"})
    assert answer.status_code == 409 and answer.json()["detail"]["code"] == "changed"
    assert hub.get(URL).json()["settings"]["client_id"] is None


# --- channels (separate values: only the settings sent change) ------------------------------


def _ntfy(hub):
    body = {"kind": "ntfy", "name": "Phones", "settings": {"server": NTFY, "topic": "ops"}}
    return hub.post("/api/hub/channels", json=body).json()["id"]


def test_a_channel_save_keeps_the_settings_it_did_not_send(hub):
    one = f"/api/hub/channels/{_ntfy(hub)}"
    assert hub.patch(one, json={"settings": {"topic": "ops2"}}).status_code == 200  # a colleague
    assert hub.patch(one, json={"settings": {"server": "https://ntfy.other"}}).status_code == 200
    shown = hub.patch(one, json={"name": "Phones 2"}).json()
    assert shown["settings"] == {"server": "https://ntfy.other", "topic": "ops2"}
    assert shown["name"] == "Phones 2"


def test_two_channel_saves_at_once_keep_both(hub):
    one = f"/api/hub/channels/{_ntfy(hub)}"
    a, b = at_once(
        hub,
        ("PATCH", one, {"settings": {"topic": "ops2"}}),
        ("PATCH", one, {"settings": {"server": "https://ntfy.other"}}),
    )
    assert (a.status_code, b.status_code) == (200, 200)
    shown = hub.get("/api/hub/channels").json()["channels"][-1]["settings"]
    assert shown == {"server": "https://ntfy.other", "topic": "ops2"}


def test_a_channel_removed_meanwhile_is_gone(hub):
    one = f"/api/hub/channels/{_ntfy(hub)}"
    hub.delete(one)
    answer = hub.patch(one, json={"settings": {"topic": "x"}})
    assert (answer.status_code, answer.json()["detail"]["code"]) == (404, "channel_not_found")
