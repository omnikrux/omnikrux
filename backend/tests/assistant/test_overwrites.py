"""A save never silently replaces what someone else saved (X150d): the team instructions (a
text, stamped), the separate settings (only what was sent), a connection's switches (a list)."""

import asyncio
from datetime import datetime

from omnikrux.assistant.models import Conversation
from tests.assistant.test_turns import serve

SETTINGS = "/api/assistant/settings"
CONNECTION = "/api/assistant/connections/t-1"
READ = ["read:kubernetes"]


def code(answer):
    return (answer.status_code, answer.json()["detail"]["code"])


async def test_a_stale_team_instructions_save_is_refused(asst, as_role):
    admin = await as_role()
    opened = (await admin.get(SETTINGS)).json()["version"]
    first = await admin.put(SETTINGS, json={"team_instructions": "One", "version": opened})
    assert first.status_code == 200 and first.json()["version"] != opened
    late = await admin.put(SETTINGS, json={"team_instructions": "Two", "version": opened})
    assert code(late) == (409, "changed")
    shown = (await admin.get(SETTINGS)).json()
    assert shown["team_instructions"] == "One"
    assert sum(a["action"] == "assistant_setting_change" for a in asst.hub.audit) == 1
    # a refresh moves nothing; the fresh stamp and a script without one both work
    assert shown["version"] == first.json()["version"]
    ok = await admin.put(SETTINGS, json={"team_instructions": "Three", "version": shown["version"]})
    assert ok.status_code == 200
    assert (await admin.put(SETTINGS, json={"team_instructions": "Four"})).status_code == 200


async def test_the_other_settings_send_only_what_changed(asst, as_role):
    admin = await as_role()
    await admin.put(SETTINGS, json={"retention_days": 7})  # a colleague
    mine = await admin.put(SETTINGS, json={"personal_keys": False})
    shown = mine.json()
    assert (shown["retention_days"], shown["personal_keys"]) == (7, False)
    # no text sent, so no stamp is needed and a wrong one is not looked at
    assert (
        await admin.put(SETTINGS, json={"retention_days": 9, "version": "x"})
    ).status_code == 200


async def test_two_team_instructions_saves_at_once_one_wins(asst, as_role):
    admin = await as_role()
    opened = (await admin.get(SETTINGS)).json()["version"]
    a, b = await asyncio.gather(
        admin.put(SETTINGS, json={"team_instructions": "A", "version": opened}),
        admin.put(SETTINGS, json={"team_instructions": "B", "version": opened}),
    )
    assert sorted([a.status_code, b.status_code]) == [200, 409]


async def test_a_stale_switch_save_is_refused_and_a_deleted_one_is_gone(asst, as_role):
    serve(asst)
    ada = await as_role("viewer", "u-ada")
    made = (await ada.put(CONNECTION, json={"client": "Desk", "groups": READ})).json()
    first = await ada.put(
        CONNECTION, json={"client": "Desk", "groups": ["changes"], "version": made["version"]}
    )
    assert first.status_code == 200 and first.json()["version"] != made["version"]
    late = await ada.put(
        CONNECTION, json={"client": "Desk", "groups": READ, "version": made["version"]}
    )
    assert code(late) == (409, "changed")
    [kept] = (await ada.get("/api/assistant/connections")).json()
    assert kept["groups"] == ["changes"] and kept["version"] == first.json()["version"]
    assert sum(a["action"] == "assistant_connection_change" for a in asst.hub.audit) == 2
    assert (await ada.delete(CONNECTION)).status_code == 204
    gone = await ada.put(
        CONNECTION, json={"client": "Desk", "groups": READ, "version": kept["version"]}
    )
    assert code(gone) == (404, "gone")
    # a script without a stamp can still set the switches before the first call
    assert (await ada.put(CONNECTION, json={"client": "Desk", "groups": READ})).status_code == 200


async def test_two_switch_saves_at_once_one_wins(asst, as_role):
    serve(asst)
    ada = await as_role("viewer", "u-ada")
    made = (await ada.put(CONNECTION, json={"client": "Desk", "groups": READ})).json()
    a, b = await asyncio.gather(
        ada.put(CONNECTION, json={"client": "A", "groups": READ, "version": made["version"]}),
        ada.put(CONNECTION, json={"client": "B", "groups": READ, "version": made["version"]}),
    )
    assert sorted([a.status_code, b.status_code]) == [200, 409]


async def test_a_first_switch_save_is_refused_when_one_was_saved_meanwhile(asst, as_role):
    serve(asst)
    ada = await as_role("viewer", "u-ada")
    first = await ada.put(CONNECTION, json={"client": "Desk", "groups": READ, "version": "none"})
    assert first.status_code == 200
    late = await ada.put(
        CONNECTION, json={"client": "Desk", "groups": ["changes"], "version": "none"}
    )
    assert code(late) == (409, "changed")
    [kept] = (await ada.get("/api/assistant/connections")).json()
    assert kept["groups"] == READ


async def test_the_settings_say_how_old_the_oldest_chat_is(asst, as_role):
    admin = await as_role()
    assert (await admin.get(SETTINGS)).json()["oldest_chat"] is None
    async with asst.app.state.sessionmaker() as session:
        session.add(
            Conversation(id="t-old", person="u-ada", title="t", updated_at=datetime(2026, 1, 2, 3))
        )
        await session.commit()
    assert (await admin.get(SETTINGS)).json()["oldest_chat"] == "2026-01-02T03:00:00Z"
