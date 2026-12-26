"""Job checks (M23): a job calls in, and the silence is judged. Times are fixed: nothing sleeps."""

import asyncio
import hashlib
from datetime import timedelta
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from omnikrux.appkit import HubAnswered, HubUnreachable
from omnikrux.config import Settings
from omnikrux.monitoring.app import create_app
from omnikrux.monitoring.checks.api import CheckIn
from omnikrux.monitoring.checks.store import SAID, overdue
from omnikrux.monitoring.hub_share import Ping, ping
from omnikrux.monitoring.incidents.watch import SETTLE
from omnikrux.monitoring.models import now
from tests.monitoring.test_checks import API, BAD, GOOD, T0, body, made, watching
from tests.monitoring.test_rules_api import monitoring_records

EVERY, GRACE = 60, 30
ADDRESS = "https://omni.example.com"


def digest(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


class FakeHub:
    def __init__(self, answer=None, error=None):
        self.answer = (
            {"address": ADDRESS, "saved": True, "ping": True} if answer is None else answer
        )
        self.error, self.calls = error, 0

    async def call(self, method, path, body=None, *, person=None):
        self.calls += 1
        if self.error:
            raise self.error
        return self.answer


async def job(services, **more):
    values = {
        "kind": "job",
        "name": "Backup",
        "url": "",
        "every_minutes": EVERY,
        "grace_minutes": GRACE,
        "severity": "critical",
        "paused": False,
        "secret_digest": digest("s1"),
    } | more
    return await services.checks.add(values, T0)


def after(minutes: float):
    return T0 + timedelta(minutes=minutes)


def same(a, b) -> bool:
    return a.replace(tzinfo=None) == b.replace(tzinfo=None)


# The store


async def test_a_job_waits_for_its_first_call_then_is_ok_late_failing_and_ok_again(monitoring_app):
    _, app = monitoring_app
    store = app.state.monitoring.checks
    c = await job(app.state.monitoring)
    await store.late(after(10_000))
    assert (await store.get(c.id)).state == "new"  # never judged without a call
    assert await store.ping(digest("s1"), False, T0)
    row = await store.get(c.id)
    assert row.state == "ok" and same(row.next_at, after(EVERY + GRACE))
    await store.late(after(EVERY + GRACE - 1))
    assert (await store.get(c.id)).state == "ok"
    await store.late(after(EVERY + GRACE))
    row = await store.get(c.id)
    assert (row.state, row.last_error) == ("failing", f"No call since {T0:%Y-%m-%d %H:%M} UTC")
    await store.late(after(EVERY + GRACE + 5))  # no second change
    assert [x.state for x in await store.changes(c.id)] == ["failing", "ok"]
    await store.ping(digest("s1"), False, after(EVERY + GRACE + 40))
    assert (await store.get(c.id)).state == "ok"
    assert (await store.changes(c.id))[0].text == "Called again, 40 min late"


async def test_a_call_that_says_failed_fails_at_once_and_unknown_or_paused_are_told(monitoring_app):
    _, app = monitoring_app
    store = app.state.monitoring.checks
    c = await job(app.state.monitoring)
    assert not await store.ping(digest("other"), False, T0)
    await store.ping(digest("s1"), True, T0)
    row = await store.get(c.id)
    assert (row.state, row.last_error) == ("failing", SAID)
    await store.change(c.id, {"paused": True}, T0)
    assert await store.ping(digest("s1"), False, after(1))  # paused: known, nothing recorded
    assert same((await store.get(c.id)).last_at, T0)


async def test_the_same_answer_inside_five_seconds_writes_once(monitoring_app):
    _, app = monitoring_app
    store = app.state.monitoring.checks
    c = await job(app.state.monitoring)
    await store.ping(digest("s1"), False, T0)
    await store.ping(digest("s1"), False, T0 + timedelta(seconds=3))
    assert same((await store.get(c.id)).last_at, T0)
    await store.ping(digest("s1"), True, T0 + timedelta(seconds=4))  # another result: written
    assert (await store.get(c.id)).state == "failing"
    await store.ping(digest("s1"), False, T0 + timedelta(seconds=6))
    assert (await store.get(c.id)).state == "ok"


async def test_changing_how_often_or_the_grace_moves_the_moment_and_web_checks_stay_apart(
    monitoring_app,
):
    _, app = monitoring_app
    services = app.state.monitoring
    store = services.checks
    c = await job(services)
    await store.ping(digest("s1"), False, T0)
    await store.change(c.id, {"every_minutes": 10, "grace_minutes": 5}, after(1))
    assert same((await store.get(c.id)).next_at, after(15))
    web = await made(services)
    assert [r.id for r in await store.due(after(10_000))] == [web.id]  # never a job
    assert not overdue(await store.get(c.id), after(10_000))


async def test_a_lost_call_is_not_a_late_job_and_the_page_says_when_nobody_listened(monitoring_app):
    _, app = monitoring_app
    store = app.state.monitoring.checks
    near = await job(app.state.monitoring)
    far = await job(
        app.state.monitoring, every_minutes=1440, secret_digest=digest("s2"), name="Weekly"
    )
    for secret in ("s1", "s2"):
        await store.ping(digest(secret), False, T0)
    await store.listening(after(1))
    await store.listening(after(3))  # under 3 minutes since the last look: nothing
    before = len(await store.changes(near.id))
    await store.listening(after(45))  # 42 minutes of silence, "near" was expected inside it
    row = await store.get(near.id)
    assert same(row.next_at, after(45 + EVERY + GRACE))
    [said, *_] = await store.changes(near.id)
    assert said.text.startswith("Not listening from ") and said.text.endswith(
        "OmniKrux could not be reached"
    )
    assert len(await store.changes(near.id)) == before + 1
    # any job may have called early inside the gap, so every one gets the fresh moment
    assert same((await store.get(far.id)).next_at, after(45 + 1440 + GRACE))
    await store.late(after(45 + EVERY))
    assert (await store.get(near.id)).state == "ok"  # not judged for the silence


async def test_a_gap_under_three_minutes_changes_nothing(monitoring_app):
    _, app = monitoring_app
    store = app.state.monitoring.checks
    c = await job(app.state.monitoring)
    await store.ping(digest("s1"), False, T0)
    await store.listening(after(2.9))
    assert same((await store.get(c.id)).next_at, after(EVERY + GRACE))
    assert [x.text for x in await store.changes(c.id)] == ["Called"]


async def test_a_job_that_was_late_before_the_gap_stays_late(monitoring_app):
    _, app = monitoring_app
    store = app.state.monitoring.checks
    c = await job(app.state.monitoring)
    await store.ping(digest("s1"), False, T0)
    await store.listening(after(1))
    await store.late(after(EVERY + GRACE))
    await store.listening(after(EVERY + GRACE + 40))
    assert (await store.get(c.id)).state == "failing"


# The runner and the incidents


async def test_a_restart_inside_a_short_grace_is_not_late(monitoring_app):
    _, app = monitoring_app
    services = app.state.monitoring
    c = await job(services, every_minutes=5, grace_minutes=1)
    await services.checks.ping(digest("s1"), False, T0)
    for m in (1, 3.5, 4.5):
        await services.checks.listening(after(m))
    # Monitoring stops here, 2 minutes before the tick
    services.hub = FakeHub()
    runner = services.check_runner  # a restart: its first answer comes after the call was lost
    runner._judged_once = False
    await runner.tick(after(6.5))
    assert (await services.checks.get(c.id)).state == "ok"
    assert (await services.checks.changes(c.id))[0].text.startswith("Not listening from ")


async def test_a_restart_before_a_call_is_expected_changes_nothing(monitoring_app):
    _, app = monitoring_app
    services = app.state.monitoring
    c = await job(services, every_minutes=1440, grace_minutes=30)
    await services.checks.ping(digest("s1"), False, T0)
    before = (await services.checks.get(c.id)).next_at
    for m in (1, 2, 3):
        await services.checks.listening(after(m))
    await services.checks.listening(after(4), restarted=True)  # a restart 1 minute later
    assert (await services.checks.get(c.id)).next_at == before
    assert not [
        x for x in await services.checks.changes(c.id) if x.text.startswith("Not listening")
    ]


async def test_jobs_are_judged_only_while_the_hub_answers_and_the_gap_comes_first(monitoring_app):
    _, app = monitoring_app
    services = app.state.monitoring
    c = await job(services)
    await services.checks.ping(digest("s1"), False, T0)
    services.hub = hub = FakeHub()
    runner = services.check_runner
    await runner.tick(after(1))
    await runner.tick(after(1.5))
    assert hub.calls == 1  # once a minute
    hub.error = HubUnreachable("down")
    await runner.tick(after(EVERY + 2))  # asks again, no answer: nothing judged
    await runner.tick(after(EVERY + GRACE + 20))
    assert (await services.checks.get(c.id)).state == "ok"
    hub.error = None
    await runner.tick(after(EVERY + GRACE + 25))  # answers: the gap first, so no late call
    assert (await services.checks.get(c.id)).state == "ok"
    assert (await services.checks.changes(c.id))[0].text.startswith("Not listening from ")
    hub.error = HubAnswered(500, None)  # an answer of any kind is listening
    await runner.tick(after(EVERY + GRACE + 100))
    assert (await services.checks.get(c.id)).state == "ok"


async def test_a_late_job_opens_one_incident_that_settles_with_the_next_good_call(monitoring_app):
    _, app = monitoring_app
    services = app.state.monitoring
    watch = await watching(services)
    c = await job(services)
    await services.checks.ping(digest("s1"), False, T0)
    await services.checks.late(after(EVERY + GRACE))
    for _ in range(2):
        await watch.tick(after(EVERY + GRACE + 1))
    [inc] = await services.incidents.watched()
    assert inc.target_id == f"check:{c.id}"
    first = (await services.incidents.events(inc.id))[0].text
    assert first.startswith(f"Last call {T0:%H:%M} UTC. Expected by ")
    await services.checks.ping(digest("s1"), False, after(EVERY + GRACE + 5))
    await watch.tick(after(EVERY + GRACE + 5))
    assert "Back to OK" in [e.text for e in await services.incidents.events(inc.id)]
    await services.checks.ping(digest("s1"), False, after(EVERY + GRACE + 5) + SETTLE)
    await watch.tick(after(EVERY + GRACE + 5) + SETTLE)
    assert (await services.incidents.get(inc.id)).closed_at is not None


async def test_a_job_that_said_it_failed_says_so_in_the_incident(monitoring_app):
    _, app = monitoring_app
    services = app.state.monitoring
    watch = await watching(services)
    await job(services)
    await services.checks.ping(digest("s1"), True, T0)
    await watch.tick(after(1))
    [inc] = await services.incidents.watched()
    assert (await services.incidents.events(inc.id))[0].text == "The job said that it failed."


# Monitoring's side of the public address


async def test_the_internal_ping_takes_a_digest_and_never_a_secret_shape(monitoring_app):
    _, app = monitoring_app
    await job(app.state.monitoring)
    asked = await ping(Ping(digest=digest("s1"), failed=False), SimpleNamespace(app=app))
    assert asked == {"known": True}
    assert await ping(Ping(digest=digest("zz")), SimpleNamespace(app=app)) == {"known": False}
    for bad in ("s1", "A" * 64):
        with pytest.raises(ValidationError):
            Ping(digest=bad)
    with pytest.raises(ValidationError):
        Ping(digest=digest("s1"), secret="s1")


async def test_the_internal_ping_is_a_route_of_the_hub_side_only(tmp_path):
    app = create_app(Settings(data_dir=tmp_path, in_container=False, join_key="k" * 40))
    assert "/internal/hub/ping" in app.openapi()["paths"]


# The API


JOB = {"kind": "job", "name": "Backup", "every_minutes": 1440, "grace_minutes": 30}


async def test_a_job_is_made_with_its_address_shown_once_and_nowhere_else(monitoring_app):
    http, app = monitoring_app
    app.state.monitoring.hub = FakeHub()
    made_ = await http.post(API, json=JOB)
    assert made_.status_code == 201
    out = made_.json()
    address = out["ping_url"]
    secret = address.rsplit("/", 1)[1]
    assert address.startswith(f"{ADDRESS}/ping/") and len(secret) == 43
    row = await app.state.monitoring.checks.get(out["id"])
    assert row.secret_digest == digest(secret) and secret not in str(row.__dict__)
    for later in (await http.get(API), await http.get(f"{API}/{out['id']}")):
        assert secret not in later.text and "ping_url" not in later.text
    changed = await http.put(f"{API}/{out['id']}", json=JOB | {"name": "Backup 2"})
    assert changed.status_code == 200 and secret not in changed.text
    # a new address: the old one stops at once
    new = (await http.post(f"{API}/{out['id']}/address")).json()["ping_url"]
    other = new.rsplit("/", 1)[1]
    assert other != secret
    store = app.state.monitoring.checks
    assert not await store.ping(digest(secret), False, now())
    assert await store.ping(digest(other), False, now())
    records = str(await monitoring_records(http))
    assert secret not in records and other not in records


async def test_a_job_cannot_be_called_by_omnikrux_or_mixed_with_a_website_check(monitoring_app):
    http, app = monitoring_app
    app.state.monitoring.hub = FakeHub()
    job_id = (await http.post(API, json=JOB)).json()["id"]
    assert (await http.post(f"{API}/{job_id}/run")).status_code == 409
    web_id = (await http.post(API, json=body())).json()["id"]
    assert (await http.post(f"{API}/{web_id}/address")).status_code == 409
    assert (await http.put(f"{API}/{web_id}", json=JOB)).status_code == 422
    assert (await http.put(f"{API}/{job_id}", json=body())).status_code == 422


@pytest.mark.parametrize(
    "bad",
    [
        {"every_minutes": 4},
        {"every_minutes": 50401},
        {"grace_minutes": 0},
        {"grace_minutes": 1441},
        {"grace_minutes": None},
        {"url": "https://site.test/"},
        {"expect_status": 200},
        {"cert_days": 5},
    ],
)
async def test_a_job_takes_only_its_own_settings(monitoring_app, bad):
    http, app = monitoring_app
    app.state.monitoring.hub = FakeHub()
    assert (await http.post(API, json=JOB | bad)).status_code == 422


@pytest.mark.parametrize(
    ("hub", "words"),
    [
        (FakeHub({"address": ADDRESS}), "Update the hub first"),
        (FakeHub({"address": ADDRESS, "ping": True, "saved": False}), "Set the public address"),
        (None, "Update the hub first"),
    ],
)
async def test_no_address_or_an_old_hub_says_what_to_do(monitoring_app, hub, words):
    http, app = monitoring_app
    app.state.monitoring.hub = hub
    refused = await http.post(API, json=JOB)
    assert refused.status_code == 409 and words in refused.json()["detail"]["message"]
    assert await app.state.monitoring.checks.list() == []


async def test_a_website_check_is_unchanged_and_the_limit_counts_both_kinds(monitoring_app):
    http, app = monitoring_app
    app.state.monitoring.hub = FakeHub()
    out = (await http.post(API, json=body())).json()
    assert (out["kind"], out["grace_minutes"], out["ping_url"]) == ("web", None, None)
    assert CheckIn(**body()).every_minutes == 5
    with pytest.raises(ValueError):
        CheckIn(**body(every_minutes=7))
    for i in range(199):
        await job(app.state.monitoring, secret_digest=digest(f"x{i}"))
    full = await http.post(API, json=JOB)
    assert (full.status_code, full.json()["detail"]["code"]) == (422, "too_many")


async def test_saving_a_job_after_a_gap_keeps_the_fresh_moment(monitoring_app):
    _, app = monitoring_app
    store = app.state.monitoring.checks
    c = await job(app.state.monitoring)
    await store.ping(digest("s1"), False, T0)
    await store.listening(after(1))
    await store.listening(after(45))
    fresh = (await store.get(c.id)).next_at
    await store.change(c.id, {"name": "Renamed"}, after(46))
    assert same((await store.get(c.id)).next_at, fresh)
    await store.change(c.id, {"grace_minutes": GRACE + 10}, after(46))
    assert same((await store.get(c.id)).next_at, fresh + timedelta(minutes=10))
    await store.late(after(EVERY + GRACE + 1))
    assert (await store.get(c.id)).state == "ok"


async def test_a_call_and_the_judging_at_the_same_moment_never_lose_the_call(monitoring_app):
    _, app = monitoring_app
    store = app.state.monitoring.checks
    ids = []
    for i in range(20):
        c = await job(app.state.monitoring, secret_digest=digest(f"j{i}"), name=f"J{i}")
        await store.ping(digest(f"j{i}"), False, T0)
        ids.append(c.id)
    deadline = after(EVERY + GRACE)
    await asyncio.gather(
        store.late(deadline), *(store.ping(digest(f"j{i}"), False, deadline) for i in range(20))
    )
    assert {(await store.get(i)).state for i in ids} == {"ok"}


async def test_a_late_job_behind_a_router_that_goes_down_in_the_same_minute_joins_it(
    monitoring_app,
):
    _, app = monitoring_app
    services = app.state.monitoring
    watch = await watching(services)
    router = await made(services, name="Router", every_minutes=15)
    c = await job(services, through_id=router.id)
    await services.checks.record(router.id, GOOD, T0)
    await services.checks.ping(digest("s1"), False, T0)
    await services.checks.late(after(EVERY + GRACE + 1))
    for s in (0, 30):
        await services.checks.record(
            router.id, BAD, after(EVERY + GRACE + 1) + timedelta(seconds=s)
        )
    await watch.tick(after(EVERY + GRACE + 2))
    inc = [i for i in await services.incidents.watched() if i.closed_at is None]
    assert [i.target_id for i in inc] == [f"check:{router.id}"]
    assert c.id and any(
        t.startswith("Also down: Backup")
        for t in [e.text for e in await services.incidents.events(inc[0].id)]
    )
