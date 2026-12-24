"""Identity (S5d): OmniKrux's people and cloud accounts, the topics, and names left out for
Viewers by the API."""

from datetime import UTC, datetime, timedelta

from omnikrux.secops.rules import identity as idn
from tests.secops.conftest import settled
from tests.secops.test_clusters import scan_all

NOW = datetime(2026, 12, 15, tzinfo=UTC)
OLD = (NOW - timedelta(days=120)).isoformat()
NEW = (NOW - timedelta(days=5)).isoformat()


def people(**over):
    base = {
        "users": [
            {"id": "u1", "kind": "sso", "email": "ada@acme.test", "name": "Ada", "totp": True,
             "created_at": OLD, "last_seen_at": OLD},
            {"id": "u2", "kind": "break_glass", "email": "root@acme.test", "name": "Root",
             "totp": False, "created_at": OLD, "last_seen_at": NEW},
        ],
        "grants": [{"user_id": "u1", "app": "kubernetes", "role": "admin", "scope": None}],
        "tokens": [{"id": "t1", "name": "ci-token", "created_at": OLD, "last_used_at": OLD,
                    "apps": ["kubernetes"]}],
    }  # fmt: skip
    return base | over


def aws(**over):
    acc = {
        "account_id": "1234", "provider": "aws", "name": "aws-prod", "read": True, "reason": None,
        "read_at": NEW, "not_checked": [],
        "root": {"last_used": NEW, "mfa": False, "keys": 1},
        "principals": [
            {"id": "p1", "kind": "user", "name": "bob", "email": "bob@acme.test", "console": True,
             "mfa": False, "admin": True, "owner": False, "guest": None, "last_used": OLD,
             "keys": [{"hint": "ab12", "created": OLD, "last_used": OLD, "active": True}]},
        ],
    }  # fmt: skip
    return acc | over


def test_omnikrux_checks():
    ids = {h.check: h for h in idn.check_omnikrux(people(), NOW)}
    assert set(ids) == {"idn.break-glass-no-totp", "idn.admin-unused", "idn.token-unused"}
    assert "Root" in ids["idn.break-glass-no-totp"].evidence
    assert "kubernetes" in ids["idn.admin-unused"].evidence
    assert idn.check_omnikrux({"users": [], "grants": [], "tokens": []}, NOW) == []


def test_too_many_admins_is_one_per_app():
    users = [{"id": f"u{i}", "kind": "sso", "name": f"n{i}", "totp": True, "created_at": NEW,
              "last_seen_at": NEW} for i in range(5)]  # fmt: skip
    grants = [{"user_id": u["id"], "app": a, "role": "admin"} for u in users for a in ("k", "m")]
    hits = [h for h in idn.check_omnikrux({"users": users, "grants": grants}, NOW)
            if h.check == "idn.too-many-admins"]  # fmt: skip
    assert sorted(h.path for h in hits) == ["k", "m"]


def test_cloud_checks_and_null_means_not_read():
    got = {h.check for h in idn.check_cloud(aws(), NOW)}
    assert got == {"idn.root-used", "idn.root-keys", "idn.root-no-mfa", "idn.user-no-mfa",
                   "idn.key-old", "idn.key-unused", "idn.cloud-admin-unused"}  # fmt: skip
    blank = aws(root=None)
    blank["principals"][0] |= {"mfa": None, "last_used": None, "keys": []}
    assert idn.check_cloud(blank, NOW) == []


def test_azure_mfa_is_always_not_checked_and_holds_findings():
    nc = idn.cloud_not_checked({"provider": "azure", "not_checked": []})
    assert [n["check"] for n in nc] == ["mfa"]
    assert "idn.user-no-mfa" in idn.held_by(nc)


def test_names_are_counted_not_shown():
    ev = "no MFA: bob (a, b), carol@x.test and 3 more"
    assert idn.count_items(ev) == 5
    hidden = idn.hide_names(ev)
    assert "bob" not in hidden and "carol" not in hidden and "5" in hidden
    assert "carol@x.test" not in idn.hide_names("see carol@x.test")


async def test_a_topic_that_could_not_be_checked_says_so(sec, app_for):
    unread = aws() | {"root": None, "not_checked": [{"check": "root", "reason": "no report"}]}
    sec.hub.clusters = [{"id": "c1", "name": "kind"}]
    sec.hub.people, sec.hub.identity = people(), {"accounts": [unread]}
    admin = await app_for("admin")
    await scan_all(admin)
    got = (await admin.get("/api/secops/identity")).json()
    assert got["unchecked"]["root_used"] == ["idn:cloud:1234"]
    assert got["unchecked"]["too_many_owners"] == []


async def test_scan_topics_and_viewer_masking(sec, app_for):
    sec.hub.clusters = [{"id": "c1", "name": "kind"}]  # Scan now needs something connected
    sec.hub.people, sec.hub.identity = people(), {"accounts": [aws()]}
    admin, viewer = await app_for("admin"), await app_for("viewer", "u-vi")
    await scan_all(admin)
    full = (await admin.get("/api/secops/identity")).json()
    assert full["names_hidden"] is False
    assert {"no_mfa", "old_keys", "unused_admins", "root_used"} <= {
        f["topic"] for f in full["findings"]}  # fmt: skip
    assert any("bob" in f["evidence"] for f in full["findings"])
    assert {p["id"] for p in full["places"]} == {"idn:omnikrux", "idn:cloud:1234"}
    seen = (await viewer.get("/api/secops/identity")).text
    assert (await viewer.get("/api/secops/identity")).json()["names_hidden"] is True
    for name in ("bob", "Ada", "Root", "ci-token", "acme.test", "ab12"):
        assert name not in seen
    assert (await viewer.get("/api/secops/identity")).json()["topics"]["no_mfa"] >= 2
    listed = (await viewer.get("/api/secops/findings?area=identity")).text
    assert "bob" not in listed and "acme.test" not in listed
    one = (await admin.get("/api/secops/findings?area=identity")).json()["findings"][0]["id"]
    assert "acme.test" not in (await viewer.get(f"/api/secops/findings/{one}")).text


async def test_fix_first_hides_names_for_viewers(sec, app_for):
    sec.hub.clusters = [{"id": "c1", "name": "kind"}]
    sec.hub.people, sec.hub.identity = people(), {"accounts": [aws()]}
    admin, viewer = await app_for("admin"), await app_for("viewer", "u-vi")
    await scan_all(admin)
    mine = [i for i in (await admin.get("/api/secops/fix-first")).json()["items"] if i["area"] == "identity"]  # fmt: skip
    assert mine and all(i["owner"] is None for i in mine)
    text = (await viewer.get("/api/secops/fix-first")).text
    for name in ("bob", "Ada", "Root", "ci-token", "acme.test", "ab12"):
        assert name not in text


async def test_scan_is_done_only_after_every_part_ran(sec, app_for, monkeypatch):
    from omnikrux.secops import exposure, scanner
    from omnikrux.secops.models import Scan

    sec.hub.clusters = [{"id": "c1", "name": "kind"}]
    sec.hub.people, sec.hub.identity = people(), {"accounts": [aws()]}
    admin = await app_for("admin")
    seen = []
    real = exposure.run

    async def probe(state, scan_id):
        async with state.sessionmaker() as session:
            seen.append((await session.get(Scan, scan_id)).state)
        return await real(state, scan_id)

    monkeypatch.setattr(exposure, "run", probe)
    await scan_all(admin)
    assert seen and set(seen) == {"running"}  # not done while exposure still writes
    assert (await admin.get("/api/secops/identity")).json()["findings"]

    async def boom(state, scan_id):
        raise RuntimeError("images broke")

    monkeypatch.setattr(scanner.images, "run", boom)
    answer = await admin.post("/api/secops/scans", json={})
    done = [await settled(admin, s["id"]) for s in answer.json()["scans"]]
    assert len(seen) == 2  # exposure still ran after images broke
    assert "failed" in {s["state"] for s in done}
    assert any(
        "images" in (s.get("error") or "") for s in done
    )  # the sentence names the broken part


async def test_unread_place_keeps_findings_and_says_why(sec, app_for):
    sec.hub.clusters = [{"id": "c1", "name": "kind"}]  # Scan now needs something connected
    sec.hub.people, sec.hub.identity = people(), {"accounts": [aws()]}
    admin = await app_for("admin")
    await scan_all(admin)
    before = (await admin.get("/api/secops/identity")).json()["findings"]
    sec.hub.people = None
    sec.hub.identity = {"accounts": [aws(read=False, reason="No access to the account.")]}
    await scan_all(admin)
    after = (await admin.get("/api/secops/identity")).json()
    assert len(after["findings"]) == len(before)
    places = {p["id"]: p for p in after["places"]}
    assert places["idn:omnikrux"]["read"] is False
    assert "No access" in places["idn:cloud:1234"]["reason"]


async def test_removed_account_closes_its_findings(sec, app_for):
    sec.hub.clusters = [{"id": "c1", "name": "kind"}]  # Scan now needs something connected
    sec.hub.people, sec.hub.identity = people(), {"accounts": [aws()]}
    admin = await app_for("admin")
    await scan_all(admin)
    sec.hub.identity = {"accounts": []}
    await scan_all(admin)
    ids = {f["place_id"] for f in (await admin.get("/api/secops/identity")).json()["findings"]}
    assert ids == {"idn:omnikrux"}


async def test_null_read_never_closes_findings(sec, app_for):
    sec.hub.clusters = [{"id": "c1", "name": "kind"}]
    sec.hub.people, sec.hub.identity = people(), {"accounts": [aws()]}
    admin = await app_for("admin")
    await scan_all(admin)
    before = len((await admin.get("/api/secops/identity")).json()["findings"])
    blank = aws(root=None)
    blank["principals"][0] |= {"mfa": None, "last_used": None}
    sec.hub.identity = {"accounts": [blank]}
    await scan_all(admin)
    assert len((await admin.get("/api/secops/identity")).json()["findings"]) >= before - 2
    codes = {f["check"] for f in (await admin.get("/api/secops/identity")).json()["findings"]}
    assert {"idn.root-keys", "idn.root-no-mfa", "idn.user-no-mfa"} <= codes


async def test_scan_now_with_only_a_cloud_account(sec, app_for):
    sec.hub.people, sec.hub.identity = people(), {"accounts": [aws()]}
    admin = await app_for("admin")
    await scan_all(admin)
    assert (await admin.get("/api/secops/identity")).json()["findings"]


def test_count_survives_long_lists_and_arns_are_scrubbed():
    ev = idn._ev("older than 90 days", [f"person{i}@acme.test (…ab12)" for i in range(30)])
    assert idn.count_items(ev[:300]) == 30
    assert "bob" not in idn.scrub("denied for arn:aws:iam::1:user/bob")


def test_gcp_owner_rows_and_unknown_key_use() -> None:
    owner = {"kind": "user", "name": "a@x.io", "owner": True, "admin": True, "keys": []}
    acc = {
        "account_id": "g", "name": "proj", "provider": "gcp", "principals": [
            *({**owner, "id": "p0#a"} for _ in range(2)),
            *({**owner, "name": f"{n}@x.io", "id": f"p0#{n}"} for n in "bcd"),
            {"kind": "service_account", "name": "sa", "keys": [
                {"hint": "1234", "created": "2020-01-01T00:00:00Z", "last_used": None, "active": True}]},
        ],
        "not_checked": [{"check": "key_use", "reason": "Google does not say when a key was used."}],
    }  # fmt: skip
    hits = {h.check: h for h in idn.check_cloud(acc, datetime(2026, 12, 1, tzinfo=UTC))}
    assert "idn.key-unused" not in hits and "idn.key-old" in hits
    assert hits["idn.cloud-owners"].evidence.startswith("4 owners")
    assert "(p0)" in hits["idn.cloud-owners"].evidence
    spread = {
        **acc,
        "principals": [{**owner, "name": f"{i}@x.io", "id": f"proj{i}#{i}"} for i in range(4)],
    }
    assert "idn.cloud-owners" not in {
        h.check for h in idn.check_cloud(spread, datetime(2026, 12, 1, tzinfo=UTC))
    }
    one = {
        **acc,
        "principals": [{**owner, "name": f"{i}@x.io", "id": f"projA#{i}"} for i in range(4)],
    }
    ev = {h.check: h for h in idn.check_cloud(one, datetime(2026, 12, 1, tzinfo=UTC))}[
        "idn.cloud-owners"
    ].evidence
    assert ev.startswith("4 owners") and "(projA)" in ev


def test_removed_people_are_left_out_of_the_omnikrux_checks():
    gone = {"id": "u9", "kind": "removed", "email": "root@acme.test", "name": "Old", "totp": False,
            "created_at": OLD, "last_seen_at": OLD}  # fmt: skip
    users = [u for u in people()["users"] if u["id"] != "u2"] + [{**gone, "kind": "break_glass"}]
    assert "idn.break-glass-no-totp" in {
        h.check for h in idn.check_omnikrux(people(users=users), NOW)
    }
    users[-1]["kind"] = "removed"
    assert "idn.break-glass-no-totp" not in {
        h.check for h in idn.check_omnikrux(people(users=users), NOW)
    }


def test_a_reason_is_scrubbed_for_viewers_like_the_rest_of_an_identity_finding():
    from omnikrux.secops.models import Finding
    from omnikrux.secops.router import finding_out

    f = Finding(id="f1", repo_id="idn:omnikrux", check_id="idn.no-mfa", area="identity",
                system="omnikrux", severity="medium", title="t", path="", why="ada@acme.test has no MFA",
                target_kind="cluster", target={}, evidence="", edits=[], steps="", status="open", first_seen=NOW, last_seen=NOW, place="")  # fmt: skip
    assert "acme.test" not in finding_out(f, None, hide=True, reason=True)["reason"]
    assert "ada@acme.test" in finding_out(f, None, hide=False, reason=True)["reason"]
    assert "reason" not in finding_out(f, None)
