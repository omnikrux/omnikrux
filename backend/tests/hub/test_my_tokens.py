"""X89: every person with the Assistant connects their own agent with a token that never holds
more than they do; they see and remove only their own."""

from datetime import timedelta

import pytest
from sqlalchemy import select

from omnikrux.hub.apps import utcnow
from omnikrux.hub.people.gate import SESSION_COOKIE
from omnikrux.hub.people.store import GrantRecord
from omnikrux.security.identity import Grant, Identity
from tests.hub.test_sign_in import ISSUER, audited, make_token
from tests.signin import sign_in

BODY = {"name": "laptop", "expires_in_days": 30}


def person(hub, sub: str, *grants: Grant) -> str:
    """A person with `grants`, signed in on the client; their user id."""
    people = hub.app.state.people
    user = hub.run(people.sso_user(ISSUER, sub, f"{sub}@example.com", sub.title(), []))
    for grant in grants:
        hub.run(people.add_grant("user", user.id, grant))
    hub.cookies.set(SESSION_COOKIE, hub.run(people.start_session(user.id, "sso")))
    return user.id


def roles(made: dict) -> list[tuple[str, str]]:
    return [(g["app"], g["role"]) for g in made["grants"]]


@pytest.mark.parametrize(
    ("held", "given"),
    [("viewer", "viewer"), ("operator", "operator"), ("admin", "operator")],
)
def test_the_token_holds_at_most_the_makers_assistant_role_and_never_admin(hub, held, given):
    person(hub, "ada", Grant(held, "assistant"))
    made = hub.post("/api/hub/my-tokens", json=BODY)
    assert made.status_code == 201, made.text
    assert roles(made.json()) == [("assistant", given)]
    assert made.json()["grants"][0]["scope"] is None and made.json()["token"]
    assert ("token_create", "succeeded") in audited(hub)


def test_no_assistant_grant_means_no_token(hub):
    person(hub, "bo", Grant("admin", "omnikrux"), Grant("operator", "kubernetes"))
    refused = hub.post("/api/hub/my-tokens", json=BODY)
    assert refused.status_code == 403 and refused.json()["detail"]["code"] == "no_assistant"
    assert hub.get("/api/hub/my-tokens").json() == []


def test_a_service_token_cannot_make_one(hub):
    _, secret = make_token(hub, {"role": "operator", "app": "assistant"})
    hub.cookies.clear()
    bearer = {"Authorization": f"Bearer {secret}"}
    for answer in (
        hub.post("/api/hub/my-tokens", headers=bearer, json=BODY),
        hub.get("/api/hub/my-tokens", headers=bearer),
        hub.delete("/api/hub/my-tokens/x", headers=bearer),
    ):
        assert answer.status_code == 403
        assert answer.json()["detail"]["message"] == "A service token can't make other tokens."


def test_a_person_lists_only_their_own_assistant_tokens(hub):
    admin_made, _ = make_token(hub, {"role": "operator", "app": "assistant"})
    other_app, _ = make_token(hub, {"role": "viewer", "app": "kubernetes"})
    ada = person(hub, "ada", Grant("operator", "assistant"))
    mine = hub.post("/api/hub/my-tokens", json=BODY).json()
    maker = Identity("user", ada, "Ada", "ada", "sso", (Grant("operator", "assistant"),))
    both = [Grant("viewer", "assistant"), Grant("viewer", "kubernetes")]
    wide = hub.run(
        hub.app.state.people.create_token("wide", maker, utcnow() + timedelta(days=1), both)
    )[1]["id"]
    person(hub, "bo", Grant("viewer", "assistant"))
    his = hub.post("/api/hub/my-tokens", json=BODY | {"name": "bo's"}).json()
    assert [t["id"] for t in hub.get("/api/hub/my-tokens").json()] == [his["id"]]
    assert "token" not in hub.get("/api/hub/my-tokens").json()[0]  # shown once only
    hub.cookies.set(SESSION_COOKIE, hub.run(hub.app.state.people.start_session(ada, "sso")))
    assert [t["id"] for t in hub.get("/api/hub/my-tokens").json()] == [mine["id"]]
    assert admin_made not in [t["id"] for t in hub.get("/api/hub/my-tokens").json()]
    assert other_app not in [t["id"] for t in hub.get("/api/hub/my-tokens").json()]
    assert wide not in [t["id"] for t in hub.get("/api/hub/my-tokens").json()]  # a service token
    hub.delete(f"/api/hub/my-tokens/{mine['id']}")
    assert hub.get("/api/hub/my-tokens").json() == []


def test_the_admin_sees_the_personal_ones_in_settings(hub):
    person(hub, "ada", Grant("operator", "assistant"))
    mine = hub.post("/api/hub/my-tokens", json=BODY).json()
    hub.cookies.clear()
    sign_in(hub)
    assert mine["id"] in [t["id"] for t in hub.get("/api/hub/tokens").json()]


def test_removing_revokes_it_and_is_audited(hub):
    person(hub, "ada", Grant("operator", "assistant"))
    made = hub.post("/api/hub/my-tokens", json=BODY).json()
    assert hub.delete(f"/api/hub/my-tokens/{made['id']}").status_code == 204
    again = hub.delete(f"/api/hub/my-tokens/{made['id']}")
    assert again.status_code == 404
    assert audited(hub).count(("token_revoke", "succeeded")) == 1
    hub.cookies.clear()
    gone = hub.get("/api/hub/me", headers={"Authorization": f"Bearer {made['token']}"})
    assert gone.json()["user"] is None


def test_someone_elses_token_is_a_404_and_stays_live(hub):
    person(hub, "ada", Grant("operator", "assistant"))
    hers = hub.post("/api/hub/my-tokens", json=BODY).json()
    admin_token, _ = make_token_as_admin(hub)
    person(hub, "bo", Grant("operator", "assistant"))
    for token_id in (hers["id"], admin_token, "nothing"):
        answer = hub.delete(f"/api/hub/my-tokens/{token_id}")
        assert answer.status_code == 404
        assert answer.json()["detail"]["message"] == "No such token, or it was already revoked."
    hub.cookies.clear()
    live = hub.get("/api/hub/me", headers={"Authorization": f"Bearer {hers['token']}"})
    assert live.json()["user"]["actor"] == "token laptop"


def make_token_as_admin(hub) -> tuple[str, str]:
    hub.cookies.clear()
    sign_in(hub)
    return make_token(hub, {"role": "operator", "app": "assistant"})


def test_at_most_ten_live_agents_per_person(hub):
    person(hub, "ada", Grant("operator", "assistant"))
    ids = [hub.post("/api/hub/my-tokens", json=BODY).json()["id"] for _ in range(10)]
    full = hub.post("/api/hub/my-tokens", json=BODY)
    assert full.status_code == 409 and full.json()["detail"]["code"] == "too_many_tokens"
    assert full.json()["detail"]["message"] == (
        "You have 10 tokens and connected agents. Remove one first."
    )
    person(hub, "bo", Grant("operator", "assistant"))  # the cap is per person
    assert hub.post("/api/hub/my-tokens", json=BODY).status_code == 201
    person_ada = hub.run(hub.app.state.people.sso_user(ISSUER, "ada", "ada@example.com", "Ada", []))
    hub.cookies.set(
        SESSION_COOKIE, hub.run(hub.app.state.people.start_session(person_ada.id, "sso"))
    )
    hub.delete(f"/api/hub/my-tokens/{ids[0]}")  # a removed one frees a place
    assert hub.post("/api/hub/my-tokens", json=BODY).status_code == 201


def test_expired_agents_do_not_count_toward_the_cap(hub):
    ada = person(hub, "ada", Grant("operator", "assistant"))
    people = hub.app.state.people
    user = hub.run(people.sso_user(ISSUER, "ada", "ada@example.com", "Ada", []))
    assert user.id == ada
    past = utcnow() - timedelta(days=1)
    maker = Identity("user", ada, "Ada", "ada", "sso", (Grant("operator", "assistant"),))
    for _ in range(10):
        hub.run(people.create_token("old", maker, past, [Grant("operator", "assistant")]))
    assert hub.post("/api/hub/my-tokens", json=BODY).status_code == 201


def test_compliance_mode_caps_the_days(hub, monkeypatch):
    person(hub, "ada", Grant("operator", "assistant"))

    async def strict() -> bool:
        return True

    monkeypatch.setattr(hub.app.state.people, "strict", strict)
    url = "https://testserver/api/hub/my-tokens"  # compliance mode takes no cookie over plain HTTP
    long = hub.post(url, json=BODY | {"expires_in_days": 91})
    assert long.status_code == 422 and long.json()["detail"]["code"] == "token_too_long"
    assert hub.post(url, json=BODY | {"expires_in_days": 90}).status_code == 201


@pytest.mark.parametrize("bad", [{"name": ""}, {"expires_in_days": 0}, {"expires_in_days": 10**6}])
def test_the_form_is_validated(hub, bad):
    person(hub, "ada", Grant("operator", "assistant"))
    assert hub.post("/api/hub/my-tokens", json=BODY | bad).status_code == 422
    # Grants are never taken from the caller: an extra field changes nothing.
    sent = BODY | {"grants": [{"role": "admin", "app": "omnikrux"}]}
    assert roles(hub.post("/api/hub/my-tokens", json=sent).json()) == [("assistant", "operator")]


def test_signed_out_gets_nothing(hub):
    hub.cookies.clear()
    assert hub.get("/api/hub/my-tokens").status_code == 401
    assert hub.post("/api/hub/my-tokens", json=BODY).status_code == 401


async def drop_assistant(people, user_id: str) -> None:
    async with people._sessionmaker() as session:
        rows = await session.scalars(
            select(GrantRecord).where(
                GrantRecord.subject == user_id, GrantRecord.app == "assistant"
            )
        )
        ids = [r.id for r in rows]
    for i in ids:
        await people.remove_grant(i)


def test_a_demoted_maker_keeps_a_viewer_agent(hub):
    ada = person(hub, "ada", Grant("operator", "assistant"))
    made = hub.post("/api/hub/my-tokens", json=BODY).json()
    people = hub.app.state.people
    hub.run(drop_assistant(people, ada))
    hub.run(people.add_grant("user", ada, Grant("viewer", "assistant")))
    who = hub.run(people.token_identity(made["token"]))
    assert who.grants == (Grant("viewer", "assistant"),)


def test_a_maker_without_the_assistant_gets_nothing(hub):
    ada = person(hub, "ada", Grant("operator", "assistant"))
    made = hub.post("/api/hub/my-tokens", json=BODY).json()
    people = hub.app.state.people
    hub.run(drop_assistant(people, ada))
    assert hub.run(people.token_identity(made["token"])).grants == ()


def test_expired_agents_are_not_listed(hub):
    ada = person(hub, "ada", Grant("operator", "assistant"))
    maker = Identity("user", ada, "Ada", "ada", "sso", (Grant("operator", "assistant"),))
    hub.run(
        hub.app.state.people.create_token(
            "old", maker, utcnow() - timedelta(days=1), [Grant("operator", "assistant")]
        )
    )
    assert hub.get("/api/hub/my-tokens").json() == []


def test_the_agent_asks_before_applying_until_its_person_turns_that_off(hub):
    """X172: on by default; only the person, in their own session, turns it, and it is audited."""
    ada = person(hub, "ada", Grant("operator", "assistant"))
    made = hub.post("/api/hub/my-tokens", json=BODY).json()
    [listed] = hub.get("/api/hub/my-tokens").json()
    assert (listed["asks_apply"], listed["asks_delete"]) == (True, True)
    off = hub.put(f"/api/hub/my-tokens/{made['id']}/asks", json={"apply": False, "delete": True})
    assert off.status_code == 200, off.text
    assert (off.json()["asks_apply"], off.json()["asks_delete"]) == (False, True)
    people = hub.app.state.people
    since, _ = hub.run(people.agent_switches(made["id"]))
    assert since is not None
    # turning it off again keeps the first moment: drafts made while it asked never apply
    hub.put(f"/api/hub/my-tokens/{made['id']}/asks", json={"apply": False, "delete": False})
    assert hub.run(people.agent_switches(made["id"])) == (since, False)
    back = hub.put(f"/api/hub/my-tokens/{made['id']}/asks", json={"apply": True, "delete": False})
    assert back.json()["asks_apply"] is True
    assert hub.run(people.agent_switches(made["id"])) == (None, True)  # deleting asks again
    assert audited(hub).count(("token_asks_change", "succeeded")) == 3
    # nothing else goes in the body, and another person's token is a 404
    extra = {"apply": False, "delete": False, "token": "x"}
    assert hub.put(f"/api/hub/my-tokens/{made['id']}/asks", json=extra).status_code == 422
    person(hub, "bo", Grant("operator", "assistant"))
    other = hub.put(f"/api/hub/my-tokens/{made['id']}/asks", json={"apply": False, "delete": False})
    assert other.status_code == 404
    assert hub.run(people.agent_switches(made["id"]))[0] is None and ada


def test_a_token_never_turns_the_switch(hub):
    _, secret = make_token(hub, {"role": "operator", "app": "assistant"})
    person(hub, "ada", Grant("operator", "assistant"))
    made = hub.post("/api/hub/my-tokens", json=BODY).json()
    hub.cookies.clear()
    bearer = {"Authorization": f"Bearer {secret}"}
    body = {"apply": False, "delete": False}
    refused = hub.put(f"/api/hub/my-tokens/{made['id']}/asks", headers=bearer, json=body)
    assert refused.status_code == 403
    assert hub.run(hub.app.state.people.agent_switches(made["id"]))[0] is None
