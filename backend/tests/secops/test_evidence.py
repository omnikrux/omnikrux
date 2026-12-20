"""What Compliance reads from Security (S8): counts only, areas with no data left out."""

import datetime as dt

import httpx

from omnikrux.secops.models import (
    ClusterSummary,
    Connection,
    Detection,
    DetectionState,
    ExposureSource,
    Finding,
    IdentityPlace,
    Repo,
    SiemDestination,
)
from tests.secops.conftest import KEY

NOW = dt.datetime.now(dt.UTC).replace(tzinfo=None)


def finding(i, area, severity, status="open", due=None, days=3, reason=None, check=None):
    return Finding(id=f"f{i}", repo_id="r1", check_id=check or ("code.secret" if area == "code" and severity == "critical" else "c"), area=area, system="s", severity=severity,
                   title="SECRET-TITLE", why="w", evidence=f"SECRET-{i}", edits=[], steps="",
                   status=status, first_seen=NOW - dt.timedelta(days=days), last_seen=NOW,
                   due=due, accept_reason=reason, path="p")  # fmt: skip


def repo(i, connection, days):
    return Repo(id=i, connection_id=connection, platform_id=i, full_name=f"o/{i}", default_branch="main", head="h", public=False,
                archived=False, url="u", state="checked", checked_at=NOW - dt.timedelta(days=days))  # fmt: skip


def detection(i, severity, state="new", days=1):
    t = NOW - dt.timedelta(days=days)
    return Detection(id=f"d{i}", source="omnikrux", source_event_id=str(i), time=t, rule_id="x",
                     severity=severity, actor_kind="user", place={}, place_key="k", fields={},
                     state=state, created_at=t)  # fmt: skip


async def read(sec) -> dict:
    async with httpx.AsyncClient(base_url=sec.base, headers={"X-OmniKrux-Join-Key": KEY}) as c:
        answer = await c.get("/internal/evidence")
    assert answer.status_code == 200, answer.text
    return answer.json()


async def test_nothing_set_up_sends_no_areas_and_null_parts(sec):
    got = await read(sec)
    assert got["areas"] == [] and got["siem"] is None and got["detections"] is None
    assert got["accepted"] == 0 and got["connections"] == 0


async def test_counts_by_area_without_any_finding_text(sec):
    yesterday = (NOW - dt.timedelta(days=1)).date()
    async with sec.state.sessionmaker() as session:
        session.add_all([
            finding(1, "code", "critical", due=yesterday, days=9),
            finding(2, "code", "high", due=NOW.date() + dt.timedelta(days=5)),
            finding(3, "images", "low"),
            finding(4, "code", "high", status="accepted", reason="  "),
            finding(5, "code", "high", status="accepted", reason="legacy"),
            finding(6, "code", "high", check="plat.secret-any-branch"),  # a setting, not a committed secret
            Connection(id="k1", kind="github", name="a", token=b"", mode="all", chosen=[], excluded=[], created_by="u"),
            Connection(id="k2", kind="github", name="b", token=b"", mode="all", chosen=[], excluded=[], created_by="u"),
            repo("r1", "k1", 1), repo("r2", "k2", 9),
            SiemDestination(id="d1", kind="syslog", name="n", created_by="u", last_sent_at=NOW),
            detection(1, "critical", days=10), detection(2, "high"), detection(3, "critical", "looked"),
            DetectionState(key="src:falco:c1", data={"last_read_at": (NOW - dt.timedelta(hours=2)).replace(tzinfo=dt.UTC).isoformat()}),
            DetectionState(key="src:wazuh", data={"last_read_at": None}),
        ])  # fmt: skip
        await session.commit()
    got = await read(sec)
    rows = {r["area"]: r for r in got["areas"]}
    assert set(rows) == {
        "code",
        "images",
        "cicd",
        "dockerfile",
        "platform",
        "runs",
        "detections",
    }  # a scanned repo gives its areas a row
    assert rows["code"]["open"] == {"critical": 1, "high": 2, "medium": 0, "low": 0}
    assert rows["code"]["overdue"] == 1 and rows["code"]["oldest_open_days"] == 9
    assert rows["images"]["last_scan_at"] is None
    assert (
        got["connections"] == 2 and got["connections_stale"] == 1
    )  # k2 was last checked 9 days ago
    assert rows["code"]["overdue_critical"] == 1 and got["secrets_open"] == 1
    assert (got["accepted"], got["accepted_without_reason"]) == (2, 1)
    assert got["siem"]["sending"] and got["siem"]["destinations"] == 1
    det = got["detections"]
    assert det["last_7_days"] == {"critical": 1, "high": 1}
    assert det["critical_new_over_7_days"] == 1 and det["falco_clusters"] == 1
    assert rows["detections"]["last_scan_at"] is not None  # the newest source read, never invented
    assert got["unread"] == {
        "repos": 0,
        "clusters": 0,
        "identity": 0,
        "exposure": 0,
        "detections": 0,
    }
    assert "SECRET" not in str(got)


async def test_unread_sources_are_counted(sec):
    async with sec.state.sessionmaker() as session:
        unread = repo("r1", "k1", 1)
        unread.state = "error"
        session.add_all([
            unread,
            IdentityPlace(id="p", kind="aws", name="a", read=False, not_checked=[]),
            ExposureSource(place="cloud:a", name="a", read=False),
            ClusterSummary(cluster_id="c1", name="prod", read_at=NOW, error="no answer"),
            DetectionState(key="src:events:c1", data={"state": "error"}),
            DetectionState(key="src:k8saudit:c1", data={"state": "not_read"}),
        ])  # fmt: skip
        await session.commit()
    assert (await read(sec))["unread"] == dict.fromkeys(
        ("repos", "clusters", "identity", "exposure", "detections"), 1
    )


async def test_out_of_scope_and_archived_repos_are_not_unread(sec):
    async with sec.state.sessionmaker() as session:
        gone, old, bad = repo("r1", "k1", 1), repo("r2", "k1", 1), repo("r3", "k1", 1)
        gone.state = old.state = bad.state = "not_checked"
        old.archived = True
        bad.state = "error"
        session.add_all([
            Connection(id="k1", kind="github", name="a", token=b"", mode="all", chosen=[],
                       excluded=["o/r1"], created_by="u"),
            gone, old, bad,
        ])  # fmt: skip
        await session.commit()
    assert (await read(sec))["unread"]["repos"] == 1
