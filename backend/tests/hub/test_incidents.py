"""X196: the page for everybody reads Monitoring's incidents in a few fields, for any signed-in
person, and nothing when an admin turned it off."""

from fastapi import FastAPI

from omnikrux.appkit import secure_app
from omnikrux.config import Settings
from omnikrux.hub.people.gate import SESSION_COOKIE
from omnikrux.security.identity import Grant
from tests.hub.split import KEYS, bind, serving, split
from tests.hub.test_across import register
from tests.hub.test_split import call

ITEM = {
    "id": "i1",
    "title": "Disk full",
    "severity": "critical",
    "state": "taken",
    "since": "2026-12-24T02:15:00Z",
    "until": None,
    "who": "Gus Hale",
    "what": None,
}


def fake_monitoring(answer) -> FastAPI:
    app = FastAPI()
    secure_app(app, Settings(join_key=KEYS["monitoring"], in_container=False))

    @app.get("/internal/hub/incidents")
    async def incidents():
        return answer

    return app


async def read_as_nobody(tmp_path, answer):
    """GET /api/hub/incidents as a signed-in person with no Monitoring grant (only Calendar:
    the hub lets nobody without any grant in)."""
    async with split(tmp_path, apps=()) as s:
        if answer is not None:
            sock = bind()
            server = serving(fake_monitoring(answer), [sock])
            await server.__aenter__()
            await register(s, "monitoring", sock)
        try:
            people = s.hub.state.people
            user = await people.sso_user("https://idp.example", "u1", "ana@example.com", "Ana", [])
            await people.add_grant("user", user.id, Grant("viewer", "calendar"))
            cookie = {"Cookie": f"{SESSION_COOKIE}={await people.start_session(user.id, 'sso')}"}
            status, body = await call("GET", f"{s.public}/api/hub/incidents", headers=cookie)
        finally:
            if answer is not None:
                await server.__aexit__(None, None, None)
    assert status == 200, body
    return body


async def test_a_person_without_monitoring_grants_reads_only_the_listed_fields(tmp_path):
    extra = ITEM | {
        "recovered": True,
        "labels": {"pod": "db-0"},
        "notes": ["secret plan"],
        "rule_id": "r1",
    }
    body = await read_as_nobody(tmp_path, {"everybody": True, "items": [extra]})
    assert body["state"] == "answered" and body["read_at"]
    assert body["items"] == [ITEM | {"since": "2026-12-24T02:15:00Z", "recovered": True}]
    assert "db-0" not in str(body) and "secret plan" not in str(body)


async def test_nothing_when_the_page_is_off(tmp_path):
    body = await read_as_nobody(tmp_path, {"everybody": False, "items": [ITEM]})
    assert (body["state"], body["items"]) == ("off", [])


async def test_monitoring_missing_or_not_answering_is_said(tmp_path):
    assert (await read_as_nobody(tmp_path, None))["state"] == "not_installed"
    assert (await read_as_nobody(tmp_path / "b", {"items": "nope"}))["state"] == "not_answered"


def test_signed_out_gets_401(hub):
    hub.cookies.clear()
    assert hub.get("/api/hub/incidents").status_code == 401
