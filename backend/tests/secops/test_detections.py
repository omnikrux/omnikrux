"""Detections (S7c): rules, storing, polling and the API."""

import datetime as dt

from sqlalchemy import select

from omnikrux.appkit import HubUnreachable
from omnikrux.secops.detections import rules as R
from omnikrux.secops.detections import sources, store
from omnikrux.secops.models import Detection, Finding

NOW = dt.datetime(2026, 12, 15, 23, 0, tzinfo=dt.UTC)  # inside the default night window
DAY = dt.datetime(2026, 12, 15, 12, 0, tzinfo=dt.UTC)


def rec(action, at=NOW, **kw):
    return {"id": 1, "at": at.isoformat(), "app": "kubernetes", "actor": "ada", "action": action,
            "outcome": "succeeded", "target": kw.pop("target", {}), "detail": kw.pop("detail", {})}  # fmt: skip


def test_night_exec_needs_night_and_production():
    ctx = R.Ctx(prod={"c1"})
    t = {"cluster_id": "c1", "cluster": "prod-1", "namespace": "ns", "name": "pod"}
    assert R.omnikrux(rec("shell", target=t), ctx).rule_id == "det.omnikrux-exec-night"
    assert R.omnikrux(rec("shell", DAY, target=t), ctx) is None
    assert R.omnikrux(rec("shell", target={**t, "cluster_id": "c2"}), ctx) is None
    off = R.Ctx({"det.omnikrux-exec-night": {"production_only": False}}, set())
    assert R.omnikrux(rec("shell", target={**t, "cluster_id": "c2"}), off)


def test_omnikrux_rules_and_failed_actions():
    ctx = R.Ctx()
    assert R.omnikrux(rec("compliance_off"), ctx).severity == "high"
    assert R.omnikrux(rec("audit_keep_change", detail={"details": {"days": 30, "was": 90}}), ctx)
    assert R.omnikrux(rec("audit_keep_change", detail={"details": {"days": 30, "was": 0}}), ctx)
    assert (
        R.omnikrux(rec("audit_keep_change", detail={"details": {"days": 0, "was": 30}}), ctx)
        is None
    )
    assert (
        R.omnikrux(rec("audit_keep_change", detail={"details": {"days": 90, "was": 30}}), ctx)
        is None
    )
    assert R.omnikrux({**rec("compliance_off"), "outcome": "failed"}, ctx) is None


def test_the_trivy_operators_own_calls_are_left_out_unless_asked_for():
    c = {"id": "c1", "name": "k"}
    al = {"id": "a1", "time": NOW.isoformat(), "rule": "K8s something", "priority": "Error", "source": "k8saudit",
          "output": "x", "fields": {"ka_user": "system:serviceaccount:trivy-system:trivy-operator"}}  # fmt: skip
    assert R.falco(al, c, R.Ctx()) is None
    on = R.Ctx(settings={"det.falco-other": {"leave_out_trivy": False}})
    assert R.falco(al, c, on).rule_id == "det.falco-other"
    other = al | {"fields": {"ka_user": "system:serviceaccount:default:someone"}}
    assert R.falco(other, c, R.Ctx()).rule_id == "det.falco-other"


def test_falco_priority_and_masking():
    c = {"id": "c1", "name": "k"}
    al = {"id": "a1", "time": NOW.isoformat(), "rule": "Terminal shell in container", "priority": "Critical", "source": "syscall",
          "output": "x", "fields": {"k8s_ns": "ns", "k8s_pod": "p", "password": "hunter2"}}  # fmt: skip
    m = R.falco(al, c, R.Ctx())
    assert m and m.severity in ("critical", "high")
    assert "hunter2" not in str(m.fields) and m.place["namespace"] == "ns"


def test_is_night_wraps_midnight():
    assert R.is_night(NOW, "22:00", "06:00") and not R.is_night(DAY, "22:00", "06:00")


async def test_record_says_whether_the_notice_is_critical(sec):
    m = R.omnikrux(rec("compliance_off"), R.Ctx())
    async with sec.state.sessionmaker() as session:
        note = await store.record(sec.state, session, m, "omnikrux", "c1", NOW, set(R.RULES))
    assert note.critical is (m.severity == "critical")


async def test_record_dedupes_makes_one_finding_and_one_notice(sec):
    state = sec.state
    m = R.omnikrux(rec("compliance_off"), R.Ctx())
    on = set(R.RULES)
    async with state.sessionmaker() as session:
        first = await store.record(state, session, m, "omnikrux", "7", NOW, on)
        again = await store.record(state, session, m, "omnikrux", "7", NOW, on)  # same event
        second = await store.record(
            state, session, m, "omnikrux", "8", NOW, on
        )  # same place: no new notice
        off = await store.record(state, session, m, "omnikrux", "9", NOW, set())
        await session.commit()
        assert first and again is None and second is None and off is None
        assert len((await session.scalars(select(Detection))).all()) == 2
        assert (
            len((await session.scalars(select(Finding).where(Finding.check_id == m.rule_id))).all())
            == 1
        )


class Hub:
    def __init__(self, answers):
        self.answers, self.paths = answers, []

    async def call(self, method, path, body=None, person=None):
        self.paths.append(path)
        for key, val in self.answers.items():
            if path.startswith(key):
                if isinstance(val, Exception):
                    raise val
                return val
        raise HubUnreachable("down")


async def test_polling_keeps_cursor_and_a_failing_source_does_not_stop_others(sec, app_for):
    state = sec.state
    state.clock = lambda: NOW
    state.hub = Hub({"/internal/clusters": [],
                     "/internal/secops/audit": {"items": [rec("compliance_off") | {"id": 5}], "next_after": 5},
                     "/internal/relay/infra/audit-events": HubUnreachable("down")})  # fmt: skip
    await sources.poll(state)
    admin = await app_for("admin")
    items = (await admin.get("/api/secops/detections")).json()["items"]
    assert [i["rule_id"] for i in items] == ["det.omnikrux-compliance-off"]
    rows = {r["key"]: r for r in (await admin.get("/api/secops/detections/sources")).json()}
    assert rows["omnikrux"]["state"] == "ok" and rows["cloud"]["state"] == "error"
    async with state.sessionmaker() as session:
        assert (await store.get(session, "cur:omnikrux"))["after"] == 5


async def test_api_roles_state_rules_and_siem_event(sec, app_for):
    state = sec.state
    m = R.omnikrux(rec("compliance_off"), R.Ctx())
    async with state.sessionmaker() as session:
        await store.record(state, session, m, "omnikrux", "7", NOW, set(R.RULES))
        await session.commit()
    admin, viewer, op = await app_for("admin"), await app_for("viewer"), await app_for("operator")
    item = (await admin.get("/api/secops/detections")).json()["items"][0]
    assert item["actor"] == "ada"
    assert (await viewer.get("/api/secops/detections")).json()["items"][0]["actor"] == "a user"
    one = (await viewer.get(f"/api/secops/detections/{item['id']}")).json()
    assert "message" not in one["fields"] and one["why"]
    assert (
        await viewer.post(f"/api/secops/detections/{item['id']}/state", json={"state": "looked"})
    ).status_code == 403
    got = await op.post(f"/api/secops/detections/{item['id']}/state", json={"state": "looked"})
    assert got.status_code == 200 and got.json()["state"] == "looked"
    assert "audit:secops_detection_state" in sec.hub.events
    rid = "det.omnikrux-exec-night"
    assert (
        await op.put(f"/api/secops/detections/rules/{rid}", json={"on": False})
    ).status_code == 403
    bad = await admin.put(
        f"/api/secops/detections/rules/{rid}",
        json={"on": True, "settings": {"night": {"from": "25:00", "to": "06:00"}}},
    )
    assert bad.status_code == 422
    ok = await admin.put(f"/api/secops/detections/rules/{rid}", json={"on": False})
    assert ok.status_code == 200
    rules = {r["id"]: r for r in (await admin.get("/api/secops/detections/rules")).json()}
    assert rules[rid]["on"] is False and len(rules) >= 18
    async with state.sessionmaker() as session:
        events = await store.detection_events(session, NOW)
        assert [e["type"] for e in events] == ["detection"] and events[0]["actor"] == "a user"
        assert await store.detection_events(session, NOW) == []


def test_offsets_become_utc_and_cloud_resource_is_not_in_place_text():
    assert R.parse_time("2026-12-15T11:00:00+01:00").hour == 10
    cloud = {"kind": "cloud", "resource": "alice"}
    assert "alice" not in store.safe_place("cloud", cloud)


FALCO = {"installed": True, "k8saudit": None, "last_alert_at": None}
ALERT = {"id": "a1", "time": NOW.isoformat(), "rule": "Terminal shell in container", "priority": "Notice",
         "source": "syscall", "output": "x", "fields": {"k8s_ns": "ns", "k8s_pod": "p"}}  # fmt: skip


class Order(Hub):
    """A hub that records, per relay call, whether the database was free to write (no open write)."""

    def __init__(self, answers):
        super().__init__(answers)
        self.writer_open = []

    async def call(self, method, path, body=None, person=None):
        self.writer_open.append(path)
        return await super().call(method, path, body, person)


async def test_cluster_poll_reads_s7a_shapes_before_it_writes(sec, app_for):
    state = sec.state
    state.clock = lambda: NOW
    old = {**ALERT, "id": "a0", "time": (NOW - dt.timedelta(hours=30)).isoformat()}
    state.hub = Order({"/internal/clusters": [{"id": "c1", "name": "k", "environment": "dev"}],
                       "/internal/secops/audit": {"items": [], "next_after": 0},
                       "/internal/relay/kubernetes/events/c1": {"events": [], "cursor": "t|1"},
                       "/internal/relay/kubernetes/falco/c1/state": FALCO,
                       "/internal/relay/kubernetes/falco/c1/alerts": {"alerts": [old, ALERT], "cursor": "t|2"},
                       "/internal/relay/infra/audit-events": HubUnreachable("down")})  # fmt: skip
    await sources.poll(state)
    admin = await app_for("admin")
    items = (await admin.get("/api/secops/detections?source=falco")).json()["items"]
    assert [i["place"]["namespace"] for i in items] == [
        "ns"
    ]  # the 30 h old alert on a first read is counted
    rows = {r["key"]: r for r in (await admin.get("/api/secops/detections/sources")).json()}
    assert rows["falco:c1"]["skipped_old"] == 1
    async with state.sessionmaker() as session:
        assert (await store.get(session, "cur:falco:c1"))["after"] == "t|2"


async def test_after_an_outage_old_matches_are_kept_and_gone_cloud_rows_removed(sec, app_for):
    state = sec.state
    state.clock = lambda: NOW
    async with state.sessionmaker() as session:
        await store.put(session, "cur:omnikrux", {"after": 3})
        await sources.set_row(session, "cloud:gone", NOW, source="cloud", place="Old account")
        await session.commit()
    stale = rec("compliance_off", NOW - dt.timedelta(hours=30)) | {"id": 4}
    state.hub = Hub({"/internal/clusters": [],
                     "/internal/secops/audit": {"items": [stale], "next_after": 4},
                     "/internal/relay/infra/audit-events": {"events": [], "cursors": {"a1": "x"}, "errors": []},
                     "/internal/relay/infra/identity": {"accounts": [{"id": "a1", "name": "Prod AWS"}]}})  # fmt: skip
    await sources.poll(state)
    admin = await app_for("admin")
    assert len((await admin.get("/api/secops/detections")).json()["items"]) == 1
    keys = {r["key"] for r in (await admin.get("/api/secops/detections/sources")).json()}
    assert "cloud:a1" in keys and "cloud:gone" not in keys


async def test_a_failed_cloud_read_leaves_no_row_once_a_later_read_works(sec, app_for):
    state = sec.state
    state.clock = lambda: NOW
    routes = {"/internal/clusters": [], "/internal/secops/audit": {"items": [], "next_after": 0},
              "/internal/relay/infra/identity": {"accounts": []}}  # fmt: skip
    state.hub = Hub({**routes, "/internal/relay/infra/audit-events": HubUnreachable("down")})
    await sources.poll(state)
    admin = await app_for("admin")
    keys = {r["key"] for r in (await admin.get("/api/secops/detections/sources")).json()}
    assert "cloud" in keys
    state.hub = Hub(
        {
            **routes,
            "/internal/relay/infra/audit-events": {"events": [], "cursors": {}, "errors": []},
        }
    )
    state.clock = lambda: NOW + dt.timedelta(days=1)  # the cloud read is due again
    await sources.poll(state)
    keys = {r["key"] for r in (await admin.get("/api/secops/detections/sources")).json()}
    assert "cloud" not in keys


async def test_a_catch_all_falco_row_carries_the_alerts_own_rule_name(sec, app_for):
    state = sec.state
    state.clock = lambda: NOW
    other = {**ALERT, "rule": "Contact K8S API Server From Container", "priority": "Warning"}
    state.hub = Hub({"/internal/clusters": [{"id": "c1", "name": "k", "environment": "dev"}],
                     "/internal/secops/audit": {"items": [], "next_after": 0},
                     "/internal/relay/kubernetes/events/c1": {"events": [], "cursor": "t|1"},
                     "/internal/relay/kubernetes/falco/c1/state": FALCO,
                     "/internal/relay/kubernetes/falco/c1/alerts": {"alerts": [other], "cursor": "t|2"},
                     "/internal/relay/infra/audit-events": HubUnreachable("down")})  # fmt: skip
    await sources.poll(state)
    admin = await app_for("admin")
    items = (await admin.get("/api/secops/detections?source=falco")).json()["items"]
    assert [i["rule_title"] for i in items] == ["Contact K8S API Server From Container"]


def test_place_text_is_readable_for_a_workload_and_for_the_cluster_itself():
    assert (
        store.place_text({"cluster": "prod", "namespace": "demo", "resource": "logger"})
        == "prod, demo / logger"
    )
    assert store.place_text({"cluster": "prod"}) == "prod, the cluster itself"
    assert store.place_text({"account": "acme"}) == "acme"


def test_a_cluster_error_says_cluster_once():
    from omnikrux.secops.detections.sources import say

    assert (
        say(
            "Can't reach the cluster while trying to read the cluster. Check the network and retry."
        )
        == "Can't reach the cluster. Check the network and retry."
    )
    assert say("not_installed") == "The Kubernetes app is not installed."


async def test_a_detection_finding_shows_the_event_as_named_fields(sec, app_for):
    state = sec.state
    m = R.omnikrux(rec("compliance_off"), R.Ctx())
    async with state.sessionmaker() as session:
        await store.record(state, session, m, "omnikrux", "7", NOW, set(R.RULES))
        await session.commit()
        fid = (await session.scalars(select(Finding).where(Finding.check_id == m.rule_id))).one().id
        det = (await session.scalars(select(Detection))).one()
        det.fields = {"command": "ls", "message": "who did it", "api_token": "[hidden]"}
        await session.commit()
    url = f"/api/secops/findings/{fid}"
    seen = (await (await app_for("operator")).get(url)).json()["found"]
    assert seen["kind"] == "event"
    rows = {r["name"]: r for r in seen["fields"]}
    assert rows["command"]["value"] == "ls" and not rows["command"]["masked"]
    assert rows["api_token"]["masked"] and rows["message"]["value"] == "who did it"
    viewer = (await (await app_for("viewer")).get(url)).json()["found"]
    hidden = {r["name"]: r for r in viewer["fields"]}
    assert hidden["message"]["value"] is None and hidden["message"]["masked"]
    assert "who did it" not in str(viewer)
