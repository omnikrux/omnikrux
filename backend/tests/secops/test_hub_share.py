"""What Security tells the hub's Today view: the Fix first list, for people who may open Security."""

from omnikrux.hub.across import AttentionAnswer
from tests.secops.test_evidence import finding


async def seed(sec, *rows):
    async with sec.state.sessionmaker() as session:
        session.add_all(rows)
        await session.commit()


async def ask(app_for, role):
    return await (await app_for(role)).get("/internal/hub/attention")


async def test_a_viewer_gets_open_findings_with_severity_and_link(sec, app_for):
    await seed(
        sec, finding(1, "code", "high"), finding(2, "code", "medium"), finding(3, "code", "low")
    )
    got = await ask(app_for, "viewer")
    assert got.status_code == 200
    body = got.json()
    AttentionAnswer.model_validate(body)
    by = {i["id"]: i for i in body["items"]}
    assert by["finding:f1"]["severity"] == "critical" and by["finding:f1"]["label"] == "Finding"
    assert by["finding:f2"]["severity"] == "warning" and by["finding:f3"]["severity"] == "info"
    assert by["finding:f1"]["link"] == "#/secops/finding/f1"
    assert [i["severity"] for i in body["items"]] == ["critical", "warning", "info"]


async def test_a_person_without_access_gets_nothing(sec, app_for):
    await seed(sec, finding(1, "code", "critical"))
    got = await ask(app_for, None)
    assert got.status_code == 200 and got.json() == {"items": [], "partial": []}
