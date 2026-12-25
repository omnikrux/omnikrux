"""What Compliance tells the hub's Today view: open issues and a person's own due tasks."""

import re
from datetime import UTC, date, datetime

from omnikrux.compliance.models import Task
from omnikrux.hub.across import AgendaAnswer, AttentionAnswer
from tests.compliance.test_checks import FRESH
from tests.compliance.test_process import facts_are

ME = "ada@example.com"
WINDOW = {"start": "2030-01-01T00:00:00+00:00", "end": "2030-01-08T00:00:00+00:00"}


async def add_task(comp, id, due, owner=ME, done=None):
    async with comp.app.state.sessionmaker() as session:
        session.add(Task(id=id, check_id="H1", title=f"Do {id}", owner=owner, due=due,
                         created_by="x", done_at=done))  # fmt: skip
        await session.commit()


async def test_attention_lists_issues_for_a_viewer_only(comp, app_for):
    facts_are(comp, FRESH)
    await (await app_for()).post("/api/compliance/scans")
    got = (await (await app_for("viewer")).get("/internal/hub/attention")).json()
    AttentionAnswer.model_validate(got)
    assert got["items"] and {i["label"] for i in got["items"]} <= {"Issue", "Blocker"}
    assert all(i["link"] == "#/compliance" for i in got["items"])
    assert got["items"][0]["severity"] == "critical"
    for role in ("member", None):
        nothing = await (await app_for(role)).get("/internal/hub/attention")
        assert nothing.json() == {"items": [], "partial": []}


async def test_agenda_has_my_open_tasks_due_inside_the_window(comp, app_for):
    await add_task(comp, "in", date(2030, 1, 3))
    await add_task(comp, "edge", date(2030, 1, 8))
    await add_task(comp, "other", date(2030, 1, 3), owner="bob@example.com")
    await add_task(comp, "done", date(2030, 1, 4), done=datetime.now(UTC))
    me = await app_for("member", email=ME)
    got = (await me.get("/internal/hub/agenda", params=WINDOW)).json()
    AgendaAnswer.model_validate(got)
    assert [i["id"] for i in got["items"]] == ["task:in"]
    assert got["items"][0]["start"] == "2030-01-03T00:00:00+00:00" and not got["items"][0]["shared"]
    nobody = await (await app_for(None, email=ME)).get("/internal/hub/agenda", params=WINDOW)
    assert nobody.json() == {"items": [], "partial": []}


async def test_agenda_refuses_a_time_without_a_zone(app_for):
    me = await app_for("member")
    bad = await me.get("/internal/hub/agenda", params={"start": "2030-01-01T00:00:00", "end": "x"})
    assert bad.status_code == 400


async def test_no_scan_yet_is_a_gap_not_a_clean_answer(comp, app_for):
    got = (await (await app_for("viewer")).get("/internal/hub/attention")).json()
    AttentionAnswer.model_validate(got)
    assert got["items"] == [] and [g["name"] for g in got["partial"]] == ["Compliance scan"]


async def test_agenda_compares_days_in_the_browsers_zone(comp, app_for):
    await add_task(comp, "today", date(2030, 1, 1))
    await add_task(comp, "edge", date(2030, 1, 8))
    me = await app_for("member", email=ME)
    window = {"start": "2030-01-01T00:00:00-05:00", "end": "2030-01-08T00:00:00-05:00"}
    got = (await me.get("/internal/hub/agenda", params=window)).json()
    AgendaAnswer.model_validate(got)
    assert [i["id"] for i in got["items"]] == ["task:today"]
    assert got["items"][0]["start"] == "2030-01-01T00:00:00-05:00"


async def test_related_lists_the_open_issues_about_one_cluster(comp, app_for):
    from omnikrux.hub.across import RelatedAnswer

    facts_are(comp, FRESH)
    comp.hub.clusters = [{"id": "c1", "name": "prod"}]
    viewer = await app_for("viewer")
    one = "/internal/hub/related?kind=cluster&cluster=c1"
    early = (await viewer.get(one)).json()  # no scan yet: said, never "nothing"
    assert early["items"] == [] and early["partial"][0]["name"] == "Compliance scan"
    await (await app_for()).post("/api/compliance/scans")
    got = (await viewer.get(one)).json()
    RelatedAnswer.model_validate(got)
    assert got["items"] and {i["group"] for i in got["items"]} == {"Controls"}
    assert (await viewer.get("/internal/hub/related?kind=cluster&cluster=other")).json()[
        "items"
    ] == []
    assert (await viewer.get("/internal/hub/related?kind=person&email=a@b.c")).json()["items"] == []
    assert (await (await app_for(None)).get(one)).json() == {"items": [], "partial": []}


async def test_search_finds_controls_by_id_or_title(comp, app_for):
    got = (
        await (await app_for("viewer")).get("/internal/hub/search", params={"q": " gov-1 "})
    ).json()
    assert got["items"][0]["id"] == "control:GOV-1" and got["items"][0]["group"] == "Controls"
    assert re.fullmatch(r"^#(/|kind=)\S{1,500}$", got["items"][0]["link"])
    nobody = await (await app_for(None)).get("/internal/hub/search", params={"q": "gov"})
    assert nobody.json() == {"items": [], "partial": []}


async def test_work_has_given_tasks_by_role_and_each_person_their_own(comp, app_for):
    from omnikrux.hub.across import WorkAnswer

    async with comp.app.state.sessionmaker() as s:
        s.add_all([
            Task(id="m", check_id="H1", title="Mine", owner="Ada Admin", owner_id="u-ada", due=date(2030, 1, 3), created_by="x"),
            Task(id="o", check_id="H1", title="Other", owner="Bob Builder", owner_id="u-bob", created_by="x"),
            Task(id="n", check_id="H1", title="Nobody", created_by="x"),
            Task(id="d", check_id="H1", title="Done", owner="Bob Builder", owner_id="u-bob", created_by="x", done_at=datetime.now(UTC)),
            Task(id="old", check_id="H1", title="Old", owner="Bob Builder", owner_id="u-bob", created_by="x", done_at=datetime(2000, 1, 1)),
        ])  # fmt: skip
        await s.commit()
    op = await (await app_for("operator", person="u-ada", email=ME)).get("/internal/hub/work")
    WorkAnswer.model_validate(op.json())
    by = {i["id"]: i for i in op.json()["items"]}
    assert set(by) == {"task:m", "task:o", "task:d"}
    assert by["task:m"]["mine"] and not by["task:o"]["mine"] and by["task:d"]["state"] == "done"
    assert by["task:m"]["link"] == "#/compliance/task/m"
    me = await (await app_for("member", person="u-ada", email=ME)).get("/internal/hub/work")
    assert [i["id"] for i in me.json()["items"]] == ["task:m"]
    nobody = await (await app_for(None, person="u-ada", email=ME)).get("/internal/hub/work")
    assert nobody.json() == {"items": [], "partial": []}


async def test_attention_says_who_has_an_issue_only_when_asked(comp, app_for):
    facts_are(comp, FRESH)
    await (await app_for()).post("/api/compliance/scans")
    viewer = await app_for("viewer")

    async def rows(**params):
        got = (await viewer.get("/internal/hub/attention", params=params)).json()
        AttentionAnswer.model_validate(got)
        return {i["id"]: i for i in got["items"]}

    assert not any({"owner", "can_own"} & set(i) for i in (await rows()).values())  # an older hub
    before = (await rows(owners="1"))["H12:all"]
    assert before["can_own"] and "owner" not in before
    op = await app_for("operator")
    made = await op.post("/api/compliance/tasks", json={"check": "H12", "owner_id": "u-bob"})
    assert made.status_code == 200, made.text
    after = (await rows(owners="1"))["H12:all"]
    assert after["owner"] == {"id": "u-bob", "name": "Bob Builder"} and after["can_own"]
    edit = {"owner_id": None, "version": made.json()["version"]}  # taken back
    back = await op.patch(f"/api/compliance/tasks/{made.json()['id']}", json=edit)
    assert back.status_code == 200, back.text
    free = (await rows(owners="1"))["H12:all"]
    assert free["can_own"] and "owner" not in free
