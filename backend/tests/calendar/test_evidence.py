"""The on-call summary Compliance takes through the hub relay."""

from tests.calendar.test_oncall import API, join, person, shifts


async def test_no_rota_is_not_configured(cal):
    out = (await cal.client.get("/internal/evidence")).json()
    assert out["configured"] is False and out["people"] == []


async def test_gaps_count_days_off_and_overrides(cal):
    me = await person(cal, "Ana", email="ana@x.io")
    await join(cal, me)
    dan = await person(cal, "Dan", phone="555")
    # NOW is 2026-12-02 10:00 UTC; Ana covers the whole window, then is off on the 4th and 5th
    made = await shifts(
        cal, person_ids=[me], starts_at="2026-12-01T00:00:00Z", ends_at="2026-12-20T00:00:00Z"
    )
    assert made.status_code == 200, made.text
    off = await cal.client.post(
        f"{API}/pto",
        json={"kind": "vacation", "start_date": "2026-12-04", "end_date": "2026-12-05"},
    )
    assert off.status_code == 200, off.text
    out = (await cal.client.get("/internal/evidence")).json()
    assert out["zone"] and out["people"] == ["Ana"]
    [gap] = out["gaps"]
    assert gap["start"][:10] in ("2026-12-03", "2026-12-04") and gap["end"][:10] in (
        "2026-12-05",
        "2026-12-06",
    )
    # an override added later covers the first day off
    made = await shifts(
        cal, person_ids=[dan], starts_at="2026-12-03T00:00:00Z", ends_at="2026-12-05T00:00:00Z"
    )
    assert made.status_code == 200, made.text
    out = (await cal.client.get("/internal/evidence")).json()
    assert out["people"] == ["Ana", "Dan"] and len(out["gaps"]) == 1
    assert out["gaps"][0]["start"][:10] >= "2026-12-04"
    assert "555" not in str(out) and "ana@x.io" not in str(out)


async def test_oncall_now_names_primary_and_secondary_without_an_address(cal):
    assert (await cal.client.get("/internal/oncall")).json() == {
        "primary": None,
        "secondary": None,
        "configured": False,
    }
    fay = await person(cal, "Fay Ono", email="fay@x.io")
    gus = await person(cal, "Gus Hale")
    day = {"starts_at": "2026-12-02T08:00:00Z", "ends_at": "2026-12-03T08:00:00Z"}
    assert (await shifts(cal, person_ids=[fay], **day)).status_code == 200
    assert (await shifts(cal, person_ids=[gus], role="secondary", **day)).status_code == 200
    out = (await cal.client.get("/internal/oncall")).json()
    assert out["configured"] is True
    assert out["primary"] == {"id": fay, "name": "Fay Ono", "until": "2026-12-03T08:00:00+00:00"}
    assert out["secondary"]["name"] == "Gus Hale"
    assert "fay@x.io" not in str(out)
    # the address is read by the hub alone, on its own path
    assert (await cal.client.get(f"/internal/hub/oncall-address/{fay}")).json() == {
        "email": "fay@x.io"
    }
    assert (await cal.client.get(f"/internal/hub/oncall-address/{gus}")).json() == {"email": None}
    assert (await cal.client.get("/internal/hub/oncall-address/nobody")).json() == {"email": None}


async def test_oncall_now_an_override_wins_and_a_day_off_is_away(cal):
    me = await person(cal, "Ana")
    await join(cal, me)
    dan = await person(cal, "Dan")
    week = (
        await shifts(
            cal, person_ids=[me], starts_at="2026-12-01T00:00:00Z", ends_at="2026-12-08T00:00:00Z"
        )
    ).json()[0]
    out = (await cal.client.get("/internal/oncall")).json()
    assert out["primary"]["name"] == "Ana" and out["primary"]["until"].startswith("2026-12-08")
    over = await shifts(
        cal,
        person_ids=[dan],
        override_of=week["id"],
        starts_at="2026-12-02T09:00:00Z",
        ends_at="2026-12-02T12:00:00Z",
    )
    assert over.status_code == 200, over.text
    out = (await cal.client.get("/internal/oncall")).json()
    assert out["primary"] == {"id": dan, "name": "Dan", "until": "2026-12-02T12:00:00+00:00"}
    # with the override gone, a day off makes Ana away: nobody is Primary
    gone = await cal.client.post(
        f"{API}/pto",
        json={"kind": "vacation", "start_date": "2026-12-01", "end_date": "2026-12-03"},
    )
    assert gone.status_code == 200, gone.text
    assert (await cal.client.delete(f"{API}/oncall/{over.json()[0]['id']}")).status_code == 204
    assert (await cal.client.get("/internal/oncall")).json()["primary"] is None


def test_an_overlap_with_the_same_stamp_goes_to_the_later_shift():
    from datetime import UTC, datetime, timedelta

    from omnikrux.calendar.evidence import on_now
    from omnikrux.calendar.hub_share import on_call_pieces
    from omnikrux.calendar.models import Shift

    t0 = datetime(2026, 12, 1, tzinfo=UTC)
    stamp = datetime(2026, 11, 30, tzinfo=UTC)

    def shift(name, lo, hi):
        return Shift(
            id=name, name=name, person_id=name, role="primary", added_at=stamp,
            starts_at=(t0 + timedelta(hours=lo)).replace(tzinfo=None),
            ends_at=(t0 + timedelta(hours=hi)).replace(tzinfo=None),
        )  # fmt: skip

    a, b = shift("A", 0, 25), shift("B", 24, 49)
    at = t0 + timedelta(hours=24.5)
    assert on_now([a, b], [], at)["name"] == on_now([b, a], [], at)["name"] == "B"
    for order in ([a, b], [b, a]):
        pieces = {
            w.name: (lo, hi) for w, lo, hi in on_call_pieces(order, t0, t0 + timedelta(hours=49))
        }
        assert pieces["B"][0] == t0 + timedelta(hours=24)
