from omnikrux.compliance import checks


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


async def test_only_an_auditor_reads_who_reaches_what_in_a_scan(comp, app_for):
    admin = await app_for("admin")
    assert (await admin.post("/api/compliance/scans")).status_code == 200
    made = await admin.post("/api/compliance/scans")
    scan_id = made.json()["scan"]["id"]
    url = f"/api/compliance/scans/{scan_id}"
    viewer = await app_for("viewer")
    seen = (await viewer.get(url)).json()["facts"]
    assert not {"access", "access_area", "directory", "plain_connections"} & set(seen), seen
    assert "security" in seen
    auditor = await app_for("auditor")
    assert "access_area" in (await auditor.get(url)).json()["facts"]


def test_the_unencrypted_check_names_no_account():
    ok, said = checks._plain({"plain_connections": [{"kind": "mail", "name": "ada@example.test"}]})
    assert not ok and "ada" not in said and "1" in said
