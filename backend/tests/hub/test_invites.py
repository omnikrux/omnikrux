"""X74: with single sign-on off, an administrator invites a person with a one-time link; the
person sets a password and an authenticator, and changes them later from their account menu."""

import asyncio
from datetime import timedelta

import pytest

from omnikrux.hub.people.credentials import hash_password
from omnikrux.hub.people.gate import SESSION_COOKIE
from omnikrux.security.identity import Grant
from tests.hub.test_sign_in import STRONG, audited, make_token, next_code

VIEWER = [{"role": "viewer", "app": "omnikrux"}, {"role": "viewer", "app": "kubernetes"}]


def invite(hub, email="lena@example.com", grants=VIEWER):
    answer = hub.post("/api/hub/invites", json={"email": email, "name": "Lena", "grants": grants})
    assert answer.status_code == 201, answer.text
    return answer.json()


def use(hub, secret: str) -> None:
    """Switch the browser to this session (one cookie, whatever domain the last answer set)."""
    hub.cookies.clear()
    hub.cookies.set(SESSION_COOKIE, secret)


def token_of(link: str) -> str:
    assert "/#/invite/" in link
    return link.rsplit("/", 1)[1]


def accept(hub, token, password=STRONG):
    """Uses the link as the invited person in a signed-out browser (the admin's session stays)."""
    hub.cookies.clear()
    checked = hub.post("/api/hub/signin/invite/check", json={"token": token})
    assert checked.status_code == 200, checked.text
    key = checked.json()["totp_key"]
    answer = hub.post(
        "/api/hub/signin/invite",
        json={"token": token, "password": password, "totp_key": key, "code": next_code(key, 0)},
    )
    return answer, key


def sign_in_with_password(hub, email, key, ahead=1, password=STRONG):
    return hub.post(
        "/api/hub/signin/break-glass",
        json={"username": email, "password": password, "code": next_code(key, ahead)},
    )


def test_an_invited_person_signs_in_with_password_and_authenticator(hub):
    admin = hub.cookies.get(SESSION_COOKIE)
    made = invite(hub)
    assert made["invite"]["email"] == "lena@example.com"
    assert [i["email"] for i in hub.get("/api/hub/invites").json()] == ["lena@example.com"]

    accepted, key = accept(hub, token_of(made["link"]))
    assert accepted.status_code == 200, accepted.text
    me = hub.get("/api/hub/me").json()
    assert (
        me["user"]["method"] == "password" and me["user"]["actor"] == "lena@example.com (password)"
    )
    assert me["user"]["totp"] and me["user"]["password"]
    assert {(g["app"], g["role"]) for g in me["grants"]} == {
        ("omnikrux", "viewer"),
        ("kubernetes", "viewer"),
    }

    hub.post("/api/hub/signout")
    assert sign_in_with_password(hub, "Lena@example.com", key).status_code == 200
    assert hub.get("/api/hub/me").json()["user"]["actor"] == "lena@example.com (password)"

    use(hub, admin)
    assert hub.get("/api/hub/invites").json() == []  # used up
    kinds = {u["kind"] for u in hub.get("/api/hub/people").json()["users"]}
    assert "local" in kinds
    done = audited(hub)
    for step in ("invite_create", "invite_accept", "sign_in"):
        assert (step, "succeeded") in done


def test_the_assistant_is_a_grant_an_admin_gives_like_any_other(hub):
    """X101 ai-R14: Viewer on the Assistant is given in the invite, never added on its own (the
    test above gets none); the Assistant then reads with the person's own roles only."""
    grants = [*VIEWER, {"role": "viewer", "app": "assistant"}]
    accepted, _ = accept(hub, token_of(invite(hub, grants=grants)["link"]))
    assert accepted.status_code == 200, accepted.text
    assert {(g["app"], g["role"]) for g in hub.get("/api/hub/me").json()["grants"]} == {
        ("omnikrux", "viewer"),
        ("kubernetes", "viewer"),
        ("assistant", "viewer"),
    }


def test_a_used_or_expired_link_is_refused(hub):
    token = token_of(invite(hub)["link"])
    admin = hub.cookies.get(SESSION_COOKIE)
    assert accept(hub, token)[0].status_code == 200
    again = hub.post("/api/hub/signin/invite/check", json={"token": token})
    assert again.status_code == 410 and again.json()["detail"]["code"] == "invite_gone"

    use(hub, admin)
    later = token_of(invite(hub, "max@example.com")["link"])
    people = hub.app.state.people
    clock = people._clock
    people._clock = lambda: clock() + timedelta(hours=49)
    try:
        gone = hub.post("/api/hub/signin/invite/check", json={"token": later})
        assert gone.status_code == 410
        assert hub.run(people.invites()) == []
    finally:
        people._clock = clock


def test_a_link_works_once_even_when_used_twice_at_once(hub):
    token = token_of(invite(hub)["link"])
    key = hub.post("/api/hub/signin/invite/check", json={"token": token}).json()["totp_key"]
    people = hub.app.state.people
    password = hash_password(STRONG)

    async def both():
        return await asyncio.gather(
            people.accept_invite(token, password, key, 1),
            people.accept_invite(token, password, key, 1),
        )

    first, second = hub.run(both())
    assert (first is None) != (second is None)


def test_no_authenticator_means_no_access(hub):
    admin = hub.cookies.get(SESSION_COOKIE)
    # An admin, so she can make a service token of her own.
    grants = [{"role": "admin", "app": "omnikrux"}]
    accepted, key = accept(hub, token_of(invite(hub, grants=grants)["link"]))
    lena = accepted.cookies[SESSION_COOKIE]
    _, token = make_token(hub, {"role": "viewer", "app": "omnikrux"})
    use(hub, admin)
    user_id = next(
        u["id"] for u in hub.get("/api/hub/people").json()["users"] if u["kind"] == "local"
    )

    reset = hub.post(f"/api/hub/people/{user_id}/reset")
    assert reset.status_code == 201 and reset.json()["invite"]["reset"]
    # Their sign-in stops at once: the old session, and the old password and code.
    use(hub, lena)
    assert hub.get("/api/clusters").status_code == 401
    hub.cookies.clear()
    assert hub.get("/api/clusters", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    assert sign_in_with_password(hub, "lena@example.com", key).status_code == 401
    # The new link sets both again; their grants stayed.
    accepted, _ = accept(hub, token_of(reset.json()["link"]))
    assert accepted.status_code == 200
    assert hub.get("/api/hub/me").json()["grants"]
    use(hub, admin)
    assert ("sign_in_reset", "succeeded") in audited(hub)


def test_a_viewer_cannot_invite_or_reset(hub):
    accept(hub, token_of(invite(hub)["link"]))
    refused = hub.post(
        "/api/hub/invites", json={"email": "max@example.com", "name": "Max", "grants": VIEWER}
    )
    assert refused.status_code == 403
    assert hub.get("/api/hub/invites").status_code == 200  # Viewer on OmniKrux reads them
    assert hub.post("/api/hub/people/x/reset").status_code == 403


def test_password_sign_in_is_rate_limited(hub):
    _, key = accept(hub, token_of(invite(hub)["link"]))
    hub.post("/api/hub/signout")
    tries = [
        sign_in_with_password(hub, "lena@example.com", key, password="wrong " * 4).status_code
        for _ in range(6)
    ]
    assert tries == [401] * 5 + [429]
    assert sign_in_with_password(hub, "lena@example.com", key).status_code == 429


def test_changing_the_password_needs_the_current_one_and_ends_other_sessions(hub):
    admin = hub.cookies.get(SESSION_COOKIE)
    _, key = accept(hub, token_of(invite(hub)["link"]))
    assert sign_in_with_password(hub, "lena@example.com", key).status_code == 200
    sessions = hub.get("/api/hub/me/sessions").json()
    assert sum(s["current"] for s in sessions) == 1 and "id" not in sessions[0]

    wrong = hub.put("/api/hub/me/password", json={"current": "nope " * 4, "password": STRONG + "!"})
    assert wrong.status_code == 401
    weak = hub.put("/api/hub/me/password", json={"current": STRONG, "password": "short"})
    assert weak.json()["detail"]["code"] == "weak_password"
    done = hub.put("/api/hub/me/password", json={"current": STRONG, "password": STRONG + "!"})
    assert done.status_code == 200, done.text
    assert len(hub.get("/api/hub/me/sessions").json()) == 1
    hub.post("/api/hub/signout")
    assert sign_in_with_password(hub, "lena@example.com", key, 2).status_code == 401
    use(hub, admin)
    assert ("password_change", "succeeded") in audited(hub)
    assert ("password_change", "failed") in audited(hub)  # the wrong current password


def test_signing_out_everywhere_else_keeps_this_session(hub):
    people = hub.app.state.people
    admin = hub.cookies.get(SESSION_COOKIE)
    user = hub.run(people.break_glass())
    other = hub.run(people.start_session(user.id, "break_glass"))
    assert len(hub.get("/api/hub/me/sessions").json()) == 2
    assert hub.delete("/api/hub/me/sessions").status_code == 204
    assert hub.get("/api/hub/me/sessions").json()[0]["current"]
    assert hub.run(people.session_identity(other)) is None
    assert hub.run(people.session_identity(admin)) is not None


def test_replacing_the_authenticator_takes_the_password_and_ends_other_sessions(hub):
    accepted, key = accept(hub, token_of(invite(hub)["link"]))
    first = accepted.cookies[SESSION_COOKIE]
    assert sign_in_with_password(hub, "lena@example.com", key).status_code == 200
    new = hub.post("/api/hub/me/totp/new").json()["totp_key"]
    body = {"totp_key": new, "code": next_code(new, 0)}
    assert hub.put("/api/hub/me/totp", json=body | {"password": "x"}).status_code == 401
    assert hub.put("/api/hub/me/totp", json=body | {"password": STRONG}).status_code == 200
    assert len(hub.get("/api/hub/me/sessions").json()) == 1
    hub.post("/api/hub/signout")
    assert sign_in_with_password(hub, "lena@example.com", new).status_code == 200
    use(hub, first)  # the session from before the new authenticator is gone
    assert hub.get("/api/clusters").status_code == 401


def test_an_email_already_in_use_gets_no_second_account(hub):
    admin = hub.cookies.get(SESSION_COOKIE)
    accept(hub, token_of(invite(hub)["link"]))
    use(hub, admin)
    again = hub.post(
        "/api/hub/invites", json={"email": "Lena@example.com", "name": "L", "grants": VIEWER}
    )
    assert again.status_code == 409 and again.json()["detail"]["code"] == "already_a_person"


def test_accepting_over_a_signed_in_browser_ends_that_session(hub):
    admin = hub.cookies.get(SESSION_COOKIE)
    token = token_of(invite(hub)["link"])
    key = hub.post("/api/hub/signin/invite/check", json={"token": token}).json()["totp_key"]
    body = {"token": token, "password": STRONG, "totp_key": key, "code": next_code(key, 0)}
    assert hub.post("/api/hub/signin/invite", json=body).status_code == 200
    use(hub, admin)
    assert hub.get("/api/clusters").status_code == 401


def test_invites_wait_for_single_sign_on_to_be_off(hub):
    people = hub.app.state.people
    hub.run(
        people.save_sso(
            {"provider": "oidc", "issuer": "https://idp.example", "client_id": "c"}, None
        )
    )
    refused = hub.post(
        "/api/hub/invites", json={"email": "max@example.com", "name": "Max", "grants": VIEWER}
    )
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "sso_on"


@pytest.mark.parametrize(
    "body",
    [
        {"email": "not an email", "name": "Max", "grants": VIEWER},
        {"email": "max@example.com", "name": "Max", "grants": []},
        {"email": "max@example.com", "name": "Max", "grants": [{"role": "admin", "app": "nope"}]},
    ],
)
def test_a_bad_invite_is_refused(hub, body):
    assert hub.post("/api/hub/invites", json=body).status_code == 422


def test_an_sso_person_changes_their_password_at_their_provider(hub):
    people = hub.app.state.people
    user = hub.run(people.sso_user("https://idp.example", "s1", "ada@example.com", "Ada", []))
    hub.run(people.add_grant("user", user.id, Grant("viewer", "kubernetes")))
    use(hub, hub.run(people.start_session(user.id, "sso")))
    answer = hub.put("/api/hub/me/password", json={"current": "a", "password": "b"})
    assert answer.status_code == 403 and answer.json()["detail"]["code"] == "sso_account"
    assert len(hub.get("/api/hub/me/sessions").json()) == 1  # their sessions are still theirs
    assert not hub.get("/api/hub/me").json()["user"]["password"]


def test_a_session_that_timed_out_is_not_listed_as_signed_in(hub):
    people = hub.app.state.people
    user = hub.run(people.break_glass())
    hub.run(people.start_session(user.id, "break_glass"))  # a browser closed without signing out
    clock = people._clock
    people._clock = lambda: clock() + timedelta(days=2)
    try:
        assert hub.run(people.sessions_of(user.id)) == []
    finally:
        people._clock = clock
    assert hub.get("/api/hub/me/sessions").status_code == 401  # this browser's row went too
