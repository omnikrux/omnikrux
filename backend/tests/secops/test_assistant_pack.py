import datetime as dt
import re

from omnikrux.appkit_assistant import pack_path, validate_pack
from omnikrux.secops.assistant_pack import PACK
from omnikrux.secops.models import ClusterSummary, Gap
from tests.secops.test_evidence import finding


async def test_the_pack_is_valid_served_and_every_tool_is_a_get_route(sec, app_for):
    pack = validate_pack(PACK)
    assert {c.kind for c in pack.changes} >= {"finding_accept", "check_off"}
    served = {
        re.sub(r"\{[^}]+\}", "{}", p)
        for p, ops in sec.app.openapi()["paths"].items()
        if "get" in ops
    }
    for tool in pack.tools:
        assert re.sub(r"\{[^}]+\}", "{}", tool.path) in served, tool.path
    client = await app_for("operator")  # a viewer's answers hide names, `owner_id` among them
    assert (await client.get(pack_path("secops"))).json() == PACK


async def test_every_list_names_what_it_could_not_read(sec, app_for):
    async with sec.app.state.sessionmaker() as session:
        session.add_all(
            [
                finding(1, "code", "high"),
                Gap(id="g1", connection_id="c9", field="repos", need="Read access to code"),
                ClusterSummary(
                    cluster_id="k1",
                    name="prod-eu",
                    read_at=dt.datetime(2026, 12, 1),
                    error="cluster unreachable",
                ),
            ]
        )
        await session.commit()
    client = await app_for("viewer")
    got = (await client.get("/api/secops/findings")).json()
    assert got["partial"] == [{"name": "c9", "why": "repos: Read access to code"}]
    clusters = (await client.get("/api/secops/clusters")).json()
    assert clusters["partial"] == [{"name": "prod-eu", "why": "cluster unreachable"}]
    assert (await client.get("/api/secops/exposure")).json()["partial"] == []


def test_dismissing_a_detection_is_marked_destructive():
    change = next(c for c in validate_pack(PACK).changes if c.kind == "detection_state")
    assert change.destructive
