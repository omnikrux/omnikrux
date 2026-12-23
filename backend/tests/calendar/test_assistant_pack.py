import re

from omnikrux.appkit_assistant import pack_path, validate_pack
from omnikrux.calendar.assistant_pack import PACK


async def test_the_pack_is_valid_served_and_every_tool_is_a_get_route(cal):
    pack = validate_pack(PACK)
    assert all(t.shape.coverage or t.shape.items != "events" for t in pack.tools)
    assert len(pack.changes) == 17
    served = {
        re.sub(r"\{[^}]+\}", "{}", p)
        for p, ops in cal.app.openapi()["paths"].items()
        if "get" in ops
    }
    for tool in pack.tools:
        assert re.sub(r"\{[^}]+\}", "{}", tool.path) in served, tool.path
    posts = {
        re.sub(r"\{[^}]+\}", "{}", p)
        for p, ops in cal.app.openapi()["paths"].items()
        if "post" in ops
    }
    for change in pack.changes:
        assert re.sub(r"\{[^}]+\}", "{}", change.plan.path) in posts, change.kind
    assert (await cal.client.get(pack_path("calendar"))).json() == PACK
