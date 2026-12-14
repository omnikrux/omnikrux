"""The on-call summary Compliance takes through the hub relay."""

from tests.calendar.test_oncall import API, person, shifts


async def test_no_rota_is_not_configured(cal):
    out = (await cal.client.get("/internal/evidence")).json()
    assert out["configured"] is False and out["people"] == []


async def test_gaps_count_days_off_and_overrides(cal):
    me = await person(cal, "Ana", is_me=True, email="ana@x.io")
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
