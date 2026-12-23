"""Who made a thing: the signed-in person's name, noted at creation and read by its own page."""

from types import SimpleNamespace

from omnikrux.monitoring.made import who_of
from omnikrux.monitoring.models import SilenceRow
from omnikrux.security.identity import SCOPE_KEY, Identity
from tests.monitoring.test_projects_api import new, set_up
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
    # The hub fills a missing name with the email.
    emailed = Identity(
        "user", "u", "mara@example.test", "mara@example.test", "sso", email="mara@example.test"
    )
    assert who_of(request_of(emailed)) == "mara"


async def test_a_made_note_is_kept_and_a_thing_without_one_shows_nothing(
    monitoring_app, linked_project, fake_alertmanager
):
    http, _ = monitoring_app
    am = await link_alertmanager(http, linked_project.project_id, fake_alertmanager.url)
    source = await http.get(f"{API}/made/source/{am['id']}")
    assert source.json()["made_by"] == "local" and source.json()["made_at"]
    nothing = await http.get(f"{API}/made/source/older-one")
    assert nothing.json() == {"made_by": None, "made_at": None, "automatic": False}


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


async def test_an_email_kept_as_a_silence_maker_is_shown_without_its_domain(
    monitoring_app, linked_project, fake_alertmanager
):
    http, app = monitoring_app
    am = await link_alertmanager(http, linked_project.project_id, fake_alertmanager.url)
    made = (await http.post(SILENCES, json=silence_body())).json()
    async with app.state.monitoring.sessionmaker.begin() as session:
        row = await session.get(SilenceRow, made["id"])
        row.created_by = "mara@example.test"
    await http.post(SILENCES, json=silence_body({"kind": "alertmanager", "source_id": am["id"]}))
    [held] = fake_alertmanager.silences.values()
    held["createdBy"] = "ion@example.test"
    shown = (await http.get(SILENCES)).json()["silences"]
    assert sorted(s["created_by"] for s in shown) == ["ion", "mara"]


async def test_a_source_made_with_a_new_project_is_noted(monitoring_app):
    http, _ = monitoring_app
    project = await set_up(http, "Shop", [new("Metrics")])
    [source] = [s for s in (await http.get(f"{API}/sources")).json() if s["name"] == "Metrics"]
    assert source["created_by_project_id"] == project["id"]
    assert (await http.get(f"{API}/made/source/{source['id']}")).json()["made_by"] == "local"
