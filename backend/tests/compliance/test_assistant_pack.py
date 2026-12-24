import re

from omnikrux.appkit_assistant import pack_path, validate_pack
from omnikrux.compliance.assistant_pack import PACK
from tests.compliance.test_checks import FRESH
from tests.compliance.test_process import facts_are


async def test_the_pack_is_valid_served_and_every_tool_is_a_get_route(comp, app_for):
    pack = validate_pack(PACK)
    assert {c.kind for c in pack.changes} >= {"scan_start", "risk_accept"}
    served = {
        re.sub(r"\{[^}]+\}", "{}", p)
        for p, ops in comp.app.openapi()["paths"].items()
        if "get" in ops
    }
    for tool in pack.tools:
        assert re.sub(r"\{[^}]+\}", "{}", tool.path) in served, tool.path
    assert (await (await app_for("viewer")).get(pack_path("compliance"))).json() == PACK


async def test_no_scan_is_a_gap_and_unread_checks_are_named(comp, app_for):
    viewer = await app_for("viewer")
    early = (await viewer.get("/api/compliance/process")).json()
    assert early["partial"] == [{"name": "Compliance scan", "why": "No scan has run yet."}]
    facts_are(comp, FRESH)
    await (await app_for()).post("/api/compliance/scans")
    later = (await viewer.get("/api/compliance/process")).json()
    assert later["scan"] and all(g["name"] and g["why"] for g in later["partial"])
