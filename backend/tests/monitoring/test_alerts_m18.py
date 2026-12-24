"""M18 part A: caps and paging of instances, owed notices, silences, tool-limit dry runs and the
webhook hint."""

import asyncio
import json
from datetime import timedelta

import pytest
from sqlalchemy import select

from omnikrux.monitoring.alerts.contact_points.types import Notice, NoticeInstance
from omnikrux.monitoring.alerts.dry_run import _is_query_mistake
from omnikrux.monitoring.alerts.engine import AlertEngine
from omnikrux.monitoring.alerts.owed import OWED_KEEP, owe
from omnikrux.monitoring.alerts.silences import SLOW_PATTERN, pattern_problem
from omnikrux.monitoring.alerts.store import InstanceRecord
from omnikrux.monitoring.models import AlertOwedRow
from omnikrux.monitoring.models import now as models_now
from tests.monitoring.alert_env import HOUR, MIN, NAME, SENT, T0, closed_port_url, until, vector

ALERTS = "/api/monitoring/alerts"


def _instances(target_id, count):
    return [
        InstanceRecord(
            target_id=target_id,
            fingerprint=f"fp{n:04d}",
            labels={"n": str(n)},
            state="firing",
            active_since=T0,
            fired_at=T0 + n * MIN / 60,
            value=1.0,
            last_notified_at=None,
        )
        for n in range(count)
    ]


def _resolved(label, key="k"):
    gone = NoticeInstance(labels={"route": label}, value=None, starts_at=T0, ends_at=T0, message="")
    return Notice("resolved", NAME, None, "warning", "1 resolved.", (gone,), None, key)


async def _owed_rows(env):
    async with env.services.sessionmaker() as session:
        return list(await session.scalars(select(AlertOwedRow)))


async def test_rule_list_caps_instances_and_pages_the_rest(engine_env):
    env = engine_env
    _, target = await env.add_rule(for_seconds=0)
    await env.services.alerts.replace_instances(target.id, _instances(target.id, 300))
    listed = (await env.http.get(f"{ALERTS}/rules")).json()
    [out] = [t for r in listed for t in r["targets"] if t["id"] == target.id]
    assert len(out["instances"]) == 50 and out["instances_total"] == 300
    page = (
        await env.http.get(f"{ALERTS}/targets/{target.id}/instances?offset=250&limit=100")
    ).json()
    assert page["total"] == 300 and len(page["items"]) == 50
    assert (await env.http.get(f"{ALERTS}/targets/nope/instances")).status_code == 404


async def test_marking_told_never_brings_back_a_cleared_row(engine_env):
    env = engine_env
    _, target = await env.add_rule(for_seconds=0)
    alerts = env.services.alerts
    await alerts.replace_instances(target.id, _instances(target.id, 2))
    await alerts.replace_instances(target.id, [], only_existing=True)
    assert len(await alerts.instances(target.id)) == 2  # only_existing never deletes
    await alerts.replace_instances(target.id, _instances(target.id, 1))
    assert len(await alerts.instances(target.id)) == 1  # a full replace removes the missing
    await alerts.replace_instances(target.id, _instances(target.id, 3), only_existing=True)
    assert len(await alerts.instances(target.id)) == 1  # and never adds


async def test_two_owed_resolves_of_one_incident_are_merged(engine_env):
    env = engine_env
    _, target = await env.add_rule(for_seconds=0)
    async with env.services.sessionmaker.begin() as session:
        await owe(session, target.id, [env.cp_id], _resolved("/a"), T0)
        await owe(session, target.id, [env.cp_id], _resolved("/b"), T0 + MIN)
    [row] = await env.services.alerts.owed(T0 + HOUR)
    assert sorted(i.labels["route"] for i in row.notice.instances) == ["/a", "/b"]
    assert row.created_at == T0


async def test_owed_skips_busy_rows_and_prune_drops_old_ones(engine_env):
    env = engine_env
    _, target = await env.add_rule(for_seconds=0)
    async with env.services.sessionmaker.begin() as session:
        await owe(session, target.id, [env.cp_id], _resolved("/a", "k1"), T0)
        await owe(session, target.id, [env.cp_id], _resolved("/b", "k2"), T0)
    first, second = await env.services.alerts.owed(T0 + HOUR)
    assert await env.services.alerts.owed(T0 + HOUR, skip=(first.id,)) == [second]
    await env.services.alerts.prune(T0 + OWED_KEEP + timedelta(hours=1))
    assert await _owed_rows(env) == []


async def test_the_started_engine_sends_owed_notices(engine_env):
    env = engine_env
    _, target = await env.add_rule(for_seconds=0)
    async with env.services.sessionmaker.begin() as session:
        await owe(session, target.id, [env.cp_id], _resolved("/a"), models_now() - HOUR)
    engine = AlertEngine(env.services, enabled=True)
    engine._tick_seconds = 0.01
    env.services.engine = engine
    engine.start()
    try:
        await until(lambda: len(env.webhook.requests) >= 1)
        for _ in range(200):  # the row goes right after the delivery is recorded
            if not await _owed_rows(env):
                break
            await asyncio.sleep(0.01)
    finally:
        await engine.stop()
    assert [b["status"] for b in env.webhook.bodies()] == ["resolved"]
    assert await _owed_rows(env) == []


async def test_an_owed_row_taken_while_waiting_is_not_sent(engine_env):
    env = engine_env
    _, target = await env.add_rule(for_seconds=0)
    async with env.services.sessionmaker.begin() as session:
        await owe(session, target.id, [env.cp_id], _resolved("/a"), T0)
    [row] = await env.services.alerts.owed(T0 + HOUR)
    await env.services.alerts.owed_done(row.id)
    await env.notifier._send_owed(row, T0 + HOUR)
    assert env.webhook.requests == []


async def test_a_failed_mixed_notice_is_owed_as_a_resolve(engine_env):
    env = engine_env
    env.prom.results[SENT] = vector(({"route": "/a"}, 0.4))
    await env.add_rule(for_seconds=0)
    await env.tick(T0)
    env.webhook.mode = "error500"
    env.prom.results[SENT] = vector(({"route": "/b"}, 0.9))
    await env.tick(T0 + MIN)  # /b fires while /a resolves: one mixed notice, which fails
    rows = await _owed_rows(env)
    # /b is still firing, so what is owed for /a must not read as a resolve (it would close the
    # incident that /b keeps open).
    assert rows and all(json.loads(r.notice)["kind"] == "firing" for r in rows)


async def test_a_late_resolve_of_one_series_does_not_close_the_incident_of_another(engine_env):
    env = engine_env
    env.prom.results[SENT] = vector(({"route": "/a"}, 0.4), ({"route": "/b"}, 0.4))
    await env.add_rule(for_seconds=0)
    await env.tick(T0)
    env.webhook.mode = "error500"
    env.prom.results[SENT] = vector(({"route": "/b"}, 0.9))
    await env.tick(T0 + MIN)  # /a resolves, /b keeps firing, the delivery fails
    env.webhook.mode = "ok"
    sent = len(env.webhook.bodies())
    await env.notifier.send_owed(T0 + HOUR)
    assert await env.notifier.drain(10)
    [body] = env.webhook.bodies()[sent:]
    assert body["status"] == "firing"
    assert [a["ends_at"] is not None for a in body["alerts"]] == [True]


async def test_a_sent_resolve_does_not_drop_another_series_still_owed(engine_env):
    env = engine_env
    env.prom.results[SENT] = vector(
        ({"route": "/a"}, 0.9), ({"route": "/b"}, 0.9), ({"route": "/c"}, 0.9)
    )
    await env.add_rule(for_seconds=0)
    await env.tick(T0)
    env.webhook.mode = "error500"
    env.prom.results[SENT] = vector(({"route": "/b"}, 0.9), ({"route": "/c"}, 0.9))
    await env.tick(T0 + MIN)  # /a resolves, the delivery fails: owed
    env.webhook.mode = "ok"
    env.prom.results[SENT] = vector(({"route": "/c"}, 0.9))
    await env.tick(T0 + 2 * MIN)  # /b resolves and is sent
    assert await env.notifier.drain(10)
    assert len(await _owed_rows(env)) == 1  # /a is still owed
    sent = len(env.webhook.bodies())
    await env.notifier.send_owed(T0 + HOUR)
    assert await env.notifier.drain(10)
    [body] = env.webhook.bodies()[sent:]
    assert [a["labels"]["route"] for a in body["alerts"]] == ["/a"]


async def test_an_owed_notice_takes_its_kind_from_what_fires_when_it_is_sent(engine_env):
    env = engine_env
    env.prom.results[SENT] = vector(({"route": "/a"}, 0.4))
    await env.add_rule(for_seconds=0)
    await env.tick(T0)
    env.webhook.mode = "error500"
    env.prom.results[SENT] = vector(({"route": "/b"}, 0.9))
    await env.tick(T0 + MIN)  # /a ends (owed as firing, /b fires), the delivery fails
    del env.prom.results[SENT]
    await env.tick(T0 + 2 * MIN)  # /b ends before anyone heard of it: nothing fires now
    env.webhook.mode = "ok"
    sent = len(env.webhook.bodies())
    await env.notifier.send_owed(T0 + HOUR)
    assert await env.notifier.drain(10)
    assert [b["status"] for b in env.webhook.bodies()[sent:]] == ["resolved"]


async def test_a_resolve_is_owed_in_the_same_write(engine_env):
    env = engine_env
    env.prom.results[SENT] = vector(({"route": "/a"}, 0.4))
    await env.add_rule(for_seconds=0)
    await env.tick(T0)
    del env.prom.results[SENT]
    env.webhook.mode = "error500"  # the delivery fails: the notice must stay owed
    await env.engine.tick(T0 + MIN)
    await env.notifier.drain(10)
    rows = await _owed_rows(env)
    assert any("resolved" in r.notice for r in rows)


async def test_backoff_forgets_deleted_targets(engine_env):
    env = engine_env
    env.notifier._backoff[("gone", "cp")] = (T0, 1)
    env.notifier._backoff[("live", "cp")] = (T0, 1)
    env.notifier.forget_targets({"live"})
    assert list(env.notifier._backoff) == [("live", "cp")]


async def test_a_pause_during_a_check_drops_the_result(engine_env, monkeypatch):
    env = engine_env
    env.prom.results[SENT] = vector(({"route": "/a"}, 0.4))
    rule, _ = await env.add_rule(for_seconds=0)
    alerts = env.services.alerts
    real = alerts.get_target
    paused = []

    async def pause_first(id):  # after the source answered, before the result is written
        if not paused:
            paused.append(await alerts.set_paused(rule.id, True))
        return await real(id)

    monkeypatch.setattr(alerts, "get_target", pause_first)
    await env.tick(T0)
    assert paused and await env.instances(rule) == []


@pytest.mark.parametrize("pattern", ["(a?){40}a{40}", "(a?){2,}"])
def test_optional_groups_with_a_count_are_slow(pattern):
    assert pattern_problem("x", pattern) == SLOW_PATTERN


@pytest.mark.parametrize("pattern", ["(a?)", "a{2}", "(ab){3}", "(a{1})+"])
def test_plain_counts_stay_allowed(pattern):
    assert pattern_problem("x", pattern) is None


def test_tool_limits_are_not_query_mistakes():
    assert _is_query_mistake("The query doesn't read at line 1, column 3: a bracket is open.")
    assert not _is_query_mistake("query processing would load too many samples into memory")


async def test_webhook_hint_hides_the_token(monitoring_app, fake_webhook):
    http, _ = monitoring_app
    body = {
        "name": "Hook",
        "type": "webhook",
        "secrets": {"url": f"{fake_webhook.url}/hook/SECRET-TOKEN?x=1"},
    }
    made = (await http.post(f"{ALERTS}/contact-points", json=body)).json()
    assert (
        made["address_hint"].startswith(f"{fake_webhook.url}/hook/")
        and "SECRET" not in made["address_hint"]
    )
    slack = {
        "name": "S",
        "type": "slack",
        "secrets": {"webhook_url": "https://hooks.slack.com/services/T/B/X"},
    }
    other = await http.post(f"{ALERTS}/contact-points", json=slack)
    assert other.json()["address_hint"] is None


def _rule(project_id, expr, name="Parse check"):
    return {
        "name": name,
        "scope": {"kind": "project", "id": project_id},
        "source": {"type": "prometheus", "id": None},
        "expr": expr,
        "condition": {"op": "above", "threshold": 0.3, "for": "5m", "every": "1m"},
    }


async def test_a_rule_that_does_not_parse_is_refused_on_create_and_save(
    monitoring_app, fake_prometheus, linked_project
):
    http, _ = monitoring_app
    fake_prometheus.errors['sum(up{cluster="a"})'] = "1:7: parse error: unclosed left parenthesis"
    refused = await http.post(f"{ALERTS}/rules", json=_rule(linked_project.project_id, "sum(up)"))
    assert refused.status_code == 422 and refused.json()["detail"]["code"] == "bad_query"
    made = await http.post(f"{ALERTS}/rules", json=_rule(linked_project.project_id, "up"))
    assert made.status_code == 201, made.text
    rule = made.json()["rule"]
    save = _rule(linked_project.project_id, "sum(up)") | {"base_version": rule["version"]}
    saved = await http.put(f"{ALERTS}/rules/{rule['id']}", json=save)
    assert saved.status_code == 422 and saved.json()["detail"]["code"] == "bad_query"


async def test_a_tool_limit_or_a_down_source_does_not_block_a_save(
    monitoring_app, fake_prometheus, linked_project
):
    http, _ = monitoring_app
    fake_prometheus.errors['big{cluster="a"}'] = (
        "query processing would load too many samples into memory"
    )
    big = await http.post(f"{ALERTS}/rules", json=_rule(linked_project.project_id, "big"))
    assert big.status_code == 201, big.text
    fake_prometheus.errors['x{cluster="a"}'] = "1:1: parse error: boom"
    await http.patch(
        f"/api/monitoring/sources/{linked_project.source_id}", json={"url": closed_port_url()}
    )
    down = await http.post(f"{ALERTS}/rules", json=_rule(linked_project.project_id, "x", "Down"))
    assert down.status_code == 201, down.text


async def test_an_unclosed_query_is_refused_in_a_project_with_a_filter(
    monitoring_app, linked_project
):
    http, _ = monitoring_app
    refused = await http.post(f"{ALERTS}/rules", json=_rule(linked_project.project_id, "sum(up"))
    assert refused.status_code == 422 and refused.json()["detail"]["code"] == "bad_query"


def test_a_token_as_the_first_path_segment_is_hidden():
    from omnikrux.monitoring.alerts.contact_points.types import url_hint

    assert url_hint("https://h.example/hook/tok") == "https://h.example/hook/••••"
    assert url_hint("https://h.example/T0123456789ABCDEF/x") == "https://h.example/••••"
    assert url_hint("https://h.example/") == "https://h.example"
