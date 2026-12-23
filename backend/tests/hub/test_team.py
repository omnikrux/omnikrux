"""X158: who a task can be given to. The browser list holds id and name only; the three apps
that hand out work read emails too, to match old typed owners."""

from tests.hub.test_compliance import hub  # noqa: F401


def test_the_team_list_is_open_to_a_signed_in_person_and_the_apps_only_read_it_inside(hub):  # noqa: F811
    got = hub.get("/api/hub/team")
    assert got.status_code == 200
    people = got.json()["people"]
    assert people and all(set(p) == {"id", "name"} for p in people)
    for app in ("compliance", "secops"):
        inside = hub.internal("GET", "/internal/team", app=app)
        assert inside.status_code == 200, app
        assert {p["id"] for p in inside.json()["people"]} == {p["id"] for p in people}
        assert all(set(p) == {"id", "name", "email"} for p in inside.json()["people"])
    assert hub.internal("GET", "/internal/team", app="email").status_code == 403
    assert hub.internal("GET", "/internal/team", app="calendar").status_code == 403


def test_a_name_that_is_an_address_shows_as_the_part_before_the_at_sign():
    from omnikrux.team import shown

    assert shown("ann@example.com", "ann@example.com") == "ann"
    assert shown(None, "ann@example.com") == "ann"
    assert shown("Ann Lee", "ann@example.com") == "Ann Lee"
    assert shown(None, None) == "Unnamed person"
