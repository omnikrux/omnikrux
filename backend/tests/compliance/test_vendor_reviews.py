"""A vendor's next review date: the list, the weekly notice and Today."""

from datetime import UTC, date, datetime, timedelta

from omnikrux.compliance import reminders
from omnikrux.compliance.models import Policy
from tests.compliance.test_followups import API, clock
from tests.compliance.test_isms import facts

NOW = datetime(2030, 1, 4, 12, tzinfo=UTC)
WINDOW = {"start": "2030-01-01T00:00:00+00:00", "end": "2030-01-08T00:00:00+00:00"}
ME = "ada@example.com"


def vendor(title, **more):
    return {"fields": {"title": title, "service": "Hosting", "risk": "low"} | more}


async def test_an_old_vendor_without_the_date_still_saves_and_a_bad_date_is_refused(app_for):
    admin = await app_for("admin")
    old = await admin.post(f"{API}/records/supplier", json=vendor("Old"))
    assert old.status_code == 201 and "review_due" not in old.json()["fields"]
    assert (
        await admin.post(f"{API}/records/supplier", json=vendor("Bad", review_due="soon"))
    ).status_code == 422
    kinds = (await admin.get(f"{API}/record-kinds")).json()
    assert "review_due" in [f["name"] for k in kinds if k["id"] == "supplier" for f in k["fields"]]


async def test_one_notice_for_all_late_vendors_and_policies_and_a_gone_owner_still_counts(
    comp, app_for
):
    facts(comp)
    clock(comp, NOW)
    admin = await app_for("admin")
    for n in range(3):
        await admin.post(
            f"{API}/records/supplier",
            json=vendor(f"V{n}", owner="Left Company", review_due="2029-12-01"),
        )
    await admin.post(f"{API}/records/supplier", json=vendor("Fine", review_due="2030-06-01"))
    async with comp.app.state.sessionmaker() as session:
        session.add(
            Policy(
                id="supplier",
                draft="x",
                owner="Nobody",
                review_due=date(2029, 11, 1),
                updated_by="x",
            )
        )
        await session.commit()
    await reminders.remind(comp.app.state)
    assert len(comp.hub.notices) == 1  # one notice, not one per vendor
    await reminders.remind(comp.app.state)
    assert len(comp.hub.notices) == 1
    clock(comp, NOW + timedelta(days=7))
    await reminders.remind(comp.app.state)
    assert len(comp.hub.notices) == 2  # weekly while they stay late


async def test_a_late_review_is_on_the_owners_today_only(comp, app_for):
    clock(comp, NOW)
    admin = await app_for("admin")
    await admin.post(
        f"{API}/records/supplier", json=vendor("Mine", owner=ME, review_due="2029-12-01")
    )
    await admin.post(
        f"{API}/records/supplier",
        json=vendor("Theirs", owner="bob@example.com", review_due="2029-12-01"),
    )
    await admin.post(
        f"{API}/records/supplier", json=vendor("Later", owner=ME, review_due="2030-03-01")
    )
    got = (
        await (await app_for("member", email=ME)).get("/internal/hub/agenda", params=WINDOW)
    ).json()
    assert [i["title"] for i in got["items"]] == ["Review vendor Mine"]
    away = {"start": "2030-02-01T00:00:00+00:00", "end": "2030-02-08T00:00:00+00:00"}
    assert (
        await (await app_for("member", email=ME)).get("/internal/hub/agenda", params=away)
    ).json()["items"] == []


async def test_the_notice_names_a_late_review_and_says_when_it_has_no_owner(comp, app_for):
    facts(comp)
    clock(comp, NOW)
    admin = await app_for("admin")
    await admin.post(f"{API}/records/supplier", json=vendor("Nobody's", review_due="2029-12-01"))
    await reminders.remind(comp.app.state)
    notice = comp.hub.notices[0]
    assert notice["title"] == "Reminder: a review past due has no owner"
    assert notice["link"] == "/#/compliance/mine" and len(notice["title"]) <= 200
    await admin.post(
        f"{API}/records/supplier", json=vendor("Owned", owner=ME, review_due="2029-12-01")
    )
    clock(comp, NOW + timedelta(days=7))
    await reminders.remind(comp.app.state)
    assert comp.hub.notices[1]["title"].startswith("Reminder: 1 person has a review past due")
    assert comp.hub.notices[1]["title"].endswith("(and some with no owner)")


async def test_my_tasks_lists_my_late_reviews_and_not_other_peoples(comp, app_for):
    clock(comp, NOW)
    admin = await app_for("admin")
    await admin.post(
        f"{API}/records/supplier", json=vendor("Mine", owner=ME, review_due="2029-12-01")
    )
    await admin.post(
        f"{API}/records/supplier",
        json=vendor("Theirs", owner="bob@example.com", review_due="2029-12-01"),
    )
    got = (await (await app_for("member", email=ME)).get(f"{API}/me")).json()
    assert [r["title"] for r in got["late"]] == ["Review vendor Mine"]
    assert got["late"][0]["link"] == "#/compliance/records"


def test_a_next_review_in_the_future_does_not_date_the_vendor():
    from omnikrux.compliance.isms import record_date
    from omnikrux.compliance.models import Record

    r = Record(kind="supplier", fields={"title": "V", "review_due": "2031-01-01"}, created_at=NOW)
    assert record_date(r) == NOW.date()


def test_the_notice_wording_for_each_mix_of_late_things():
    t = reminders._title
    assert t([reminders.NOOWNER], {"review-vendor:1"}) == "Reminder: a review past due has no owner"
    assert (
        t(["Ann"], {"policy:a:1", "task:2"})
        == "Reminder: 1 person has a policy to accept or a task past due: Ann"
    )
    assert t(["Ann", reminders.NOOWNER], {"review-policy:1"}).endswith(
        "a review past due: Ann (and some with no owner)"
    )
    assert len(t([f"Person {n}" * 20 for n in range(9)], {"task:1"})) <= 200


async def test_a_next_review_before_the_last_review_is_refused(app_for):
    admin = await app_for("admin")
    bad = vendor("Odd", reviewed="2030-01-10", review_due="2030-01-02")
    got = await admin.post(f"{API}/records/supplier", json=bad)
    assert got.status_code == 422 and got.json()["detail"]["code"] == "bad_range"
    same = vendor("Same", reviewed="2030-01-10", review_due="2030-01-10")
    assert (await admin.post(f"{API}/records/supplier", json=same)).status_code == 201
