async def test_heartbeat_says_who_it_is(comp):
    beat = comp.hub.heartbeats[0]
    assert (beat["id"], beat["title"], beat["prefixes"]) == (
        "compliance",
        "Compliance",
        ["/api/compliance"],
    )
    assert beat["needs"] == []
    assert beat["ui_entry"] == "/apps/compliance/entry.js"


async def test_member_cannot_read_and_other_sites_are_refused(comp, app_for):
    member = await app_for("member")
    assert (await member.get("/api/compliance/controls")).status_code == 403
    viewer = await app_for("viewer")
    other = await viewer.get("/api/compliance/controls", headers={"Origin": "https://evil.example"})
    assert other.status_code == 403
