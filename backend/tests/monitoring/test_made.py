"""Who made a thing: the signed-in person's name, noted at creation and read by its own page."""

from types import SimpleNamespace

from omnikrux.monitoring.made import who_of
from omnikrux.security.identity import SCOPE_KEY, Identity
from tests.monitoring.test_silences_api import API, SILENCES, link_alertmanager, silence_body


def request_of(who: Identity | None):
    return SimpleNamespace(scope={SCOPE_KEY: who} if who else {})


def test_a_person_is_named_by_name_never_by_email():
    who = Identity(
        "user", "u", "Mara Ionescu", "mara@example.test", "sso", email="mara@example.test"
    )
    assert who_of(request_of(who)) == "Mara Ionescu"
    assert who_of(request_of(None)) == "local"
    # No name on the identity and an email as its actor: only what is before the @ is kept.
    nameless = Identity("user", "u", "", "mara@example.test", "sso", email="mara@example.test")
    assert "@" not in who_of(request_of(nameless))


async def test_a_made_note_is_kept_and_a_thing_without_one_shows_nothing(
    monitoring_app, linked_project, fake_alertmanager
):
    http, _ = monitoring_app
    am = await link_alertmanager(http, linked_project.project_id, fake_alertmanager.url)
    source = await http.get(f"{API}/made/source/{am['id']}")
    assert source.json()["made_by"] == "local" and source.json()["made_at"]
    nothing = await http.get(f"{API}/made/source/older-one")
    assert nothing.json() == {"made_by": None, "made_at": None}


async def test_an_alertmanager_silence_carries_the_makers_name_and_can_still_be_ended(
    monitoring_app, linked_project, fake_alertmanager
):
    http, _ = monitoring_app
    am = await link_alertmanager(http, linked_project.project_id, fake_alertmanager.url)
    where = {"kind": "alertmanager", "source_id": am["id"]}
    made = await http.post(SILENCES, json=silence_body(where))
    assert made.status_code == 201, made.text
    [held] = fake_alertmanager.silences.values()
    assert held["createdBy"] == "local"
    # One an older version made says OmniKrux and ends like any other.
    fake_alertmanager.silences["old"] = held | {"id": "old", "createdBy": "OmniKrux"}
    gone = await http.delete(f"{SILENCES}/alertmanager/old", params={"source_id": am["id"]})
    assert gone.status_code in (200, 204), gone.text
