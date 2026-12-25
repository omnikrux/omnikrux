"""Website checks (M22): the states, the runner against a fake network, the incidents they
open, and the API. Times are fixed: nothing here sleeps."""

import asyncio
import socket
import ssl
from datetime import timedelta

import httpx
import pytest

from omnikrux.monitoring.checks.api import CheckIn, _out
from omnikrux.monitoring.checks.runner import CheckRunner, run_check
from omnikrux.monitoring.checks.store import Result, overdue
from omnikrux.monitoring.incidents.store import IncidentSettings
from omnikrux.monitoring.incidents.watch import SETTLE, IncidentWatch
from omnikrux.monitoring.models import CheckRow, now, utc
from tests.monitoring.test_rules_api import monitoring_records

API = "/api/monitoring/checks"
T0 = now().replace(microsecond=0)
GOOD = Result(True, 200, 40)
BAD = Result(False, error="The connection was refused")


def row(**more) -> CheckRow:
    values = {"url": "https://site.test/", "expect_status": None, "expect_text": None} | more
    return CheckRow(id="c", name="Site", every_minutes=5, cert_days=14, **values)


async def made(services, **more):
    values = {
        "name": "Site",
        "url": "https://site.test/",
        "every_minutes": 5,
        "expect_status": None,
        "expect_text": None,
        "cert_days": 14,
        "severity": "critical",
        "paused": False,
    } | more
    return await services.checks.add(values, T0)


# The states


async def test_two_failures_in_a_row_make_it_fail_and_one_answer_heals_it(monitoring_app):
    _, app = monitoring_app
    store = app.state.monitoring.checks
    c = await made(app.state.monitoring)
    await store.record(c.id, BAD, T0)
    after = await store.get(c.id)
    assert after.state == "new"
    assert after.next_at.replace(tzinfo=None) == (T0 + timedelta(seconds=30)).replace(tzinfo=None)
    assert await store.changes(c.id) == []
    await store.record(c.id, BAD, T0 + timedelta(seconds=30))
    assert (await store.get(c.id)).state == "failing"
    assert [x.state for x in await store.changes(c.id)] == ["failing"]
    await store.record(c.id, GOOD, T0 + timedelta(minutes=5))
    assert (await store.get(c.id)).state == "ok"


async def test_a_failure_between_good_answers_changes_nothing(monitoring_app):
    _, app = monitoring_app
    store = app.state.monitoring.checks
    c = await made(app.state.monitoring)
    await store.record(c.id, GOOD, T0)
    await store.record(c.id, BAD, T0 + timedelta(minutes=5))
    await store.record(c.id, GOOD, T0 + timedelta(minutes=5, seconds=30))
    after = await store.get(c.id)
    assert (after.state, after.fails) == ("ok", 0)


async def test_a_certificate_inside_the_days_is_a_warning_not_a_down_site(monitoring_app):
    _, app = monitoring_app
    store = app.state.monitoring.checks
    c = await made(app.state.monitoring)
    await store.record(c.id, Result(True, 200, 5, None, T0 + timedelta(days=5)), T0)
    assert (await store.get(c.id)).state == "cert_soon"
    later = T0 + timedelta(minutes=5)
    await store.record(c.id, Result(True, 200, 5, None, T0 + timedelta(days=60)), later)
    assert (await store.get(c.id)).state == "ok"


async def test_a_stop_is_written_down_and_never_read_as_fine(monitoring_app):
    _, app = monitoring_app
    store = app.state.monitoring.checks
    c = await made(app.state.monitoring)
    await store.record(c.id, GOOD, T0)
    await store.record(c.id, GOOD, T0 + timedelta(hours=1))
    texts = [x.text for x in await store.changes(c.id)]
    assert any("Not checked from" in t and "OmniKrux was not running" in t for t in texts)
    late = _out(await store.get(c.id), True, T0 + timedelta(hours=3))
    assert late.overdue


async def test_only_the_newest_200_changes_are_kept(monitoring_app):
    _, app = monitoring_app
    store = app.state.monitoring.checks
    c = await made(app.state.monitoring, every_minutes=1)
    at = T0
    for _ in range(130):  # fail, fail, good: two changes each round
        for result in (BAD, BAD, GOOD):
            await store.record(c.id, result, at)
            at += timedelta(minutes=1)
    assert len(await store.changes(c.id)) == 200


# The runner


def fake(handler):
    return httpx.MockTransport(handler)


async def run(transport, **more):
    async with httpx.AsyncClient(transport=transport, follow_redirects=False) as http:
        return await run_check(http, row(**more))


async def test_answers_and_wrong_answers():
    ok = await run(fake(lambda r: httpx.Response(200, text="hello shop")), expect_text="shop")
    assert ok.ok and ok.status == 200
    bad = await run(fake(lambda r: httpx.Response(500)))
    assert (bad.ok, bad.error) == (False, "The site answered 500")
    no_text = await run(fake(lambda r: httpx.Response(200, text="hello")), expect_text="shop")
    assert no_text.error == "The page does not hold the expected text"
    exact = await run(fake(lambda r: httpx.Response(204)), expect_status=204)
    assert exact.ok


async def test_no_cookies_no_own_headers_and_a_good_redirect_is_followed():
    seen = []

    def handler(request):
        seen.append(request)
        if request.url.path == "/":
            return httpx.Response(302, headers={"location": "/home", "set-cookie": "a=b"})
        return httpx.Response(200)

    assert (await run(fake(handler))).ok
    assert [r.url.path for r in seen] == ["/", "/home"]
    assert "cookie" not in seen[1].headers and "authorization" not in seen[1].headers


async def test_a_redirect_to_a_metadata_address_is_refused_and_never_called():
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(302, headers={"location": "http://169.254.169.254/latest"})

    result = await run(fake(handler))
    assert not result.ok and "metadata" in result.error
    assert seen == ["https://site.test/"]
    assert not (await run(fake(handler), url="http://169.254.169.254/")).ok


async def test_a_redirect_loop_ends():
    result = await run(fake(lambda r: httpx.Response(302, headers={"location": "/"})))
    assert result.error == "The site redirects too many times"


@pytest.mark.parametrize(
    ("cause", "words"),
    [
        (ConnectionRefusedError(), "The connection was refused"),
        (socket.gaierror(), "The name of the site could not be found"),
    ],
)
async def test_errors_are_plain_words_without_the_address(cause, words):
    def handler(request):
        error = httpx.ConnectError("boom https://site.test/secret?key=1")
        error.__cause__ = cause
        raise error

    result = await run(fake(handler))
    assert result.error == words and "site.test" not in result.error


async def test_an_expired_certificate_and_a_timeout_say_so():
    def expired(request):
        cause = ssl.SSLCertVerificationError(1, "certificate has expired")
        cause.verify_code = 10
        error = httpx.ConnectError("x")
        error.__cause__ = cause
        raise error

    assert (await run(fake(expired))).error == "The certificate has expired"

    def slow(request):
        raise httpx.ReadTimeout("slow")

    assert (await run(fake(slow))).error == "The site did not answer in time"


async def test_a_closed_local_port_is_refused_for_real():
    server = await asyncio.start_server(lambda r, w: None, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    server.close()
    await server.wait_closed()
    async with httpx.AsyncClient() as http:
        result = await run_check(http, row(url=f"http://127.0.0.1:{port}/"))
    assert (result.ok, result.error) == (False, "The connection was refused")


async def test_the_runner_runs_what_is_due_and_not_what_is_paused(monitoring_app):
    _, app = monitoring_app
    services = app.state.monitoring
    live = await made(services, name="Live")
    paused = await made(services, name="Paused", paused=True)
    runner = CheckRunner(
        services, services.checks, clock=lambda: T0, transport=fake(lambda r: httpx.Response(200))
    )
    await runner.tick(T0)
    assert (await services.checks.get(live.id)).state == "ok"
    assert (await services.checks.get(paused.id)).state == "new"


# Incidents


async def watching(services, **settings):
    await services.incidents.put_settings(IncidentSettings(channel_id=None, **settings))
    return IncidentWatch(services, services.incidents, enabled=False)


async def fail(services, c, at):
    await services.checks.record(c.id, BAD, at)
    await services.checks.record(c.id, BAD, at + timedelta(seconds=30))


async def test_a_failing_check_opens_one_incident_and_it_settles_when_back(monitoring_app):
    _, app = monitoring_app
    services = app.state.monitoring
    watch = await watching(services)
    c = await made(services)
    await fail(services, c, T0)
    for _ in range(2):
        await watch.tick(T0 + timedelta(minutes=1))
    [inc] = await services.incidents.watched()
    assert (inc.target_id, inc.holds, inc.rule_id) == (f"check:{c.id}", f"check:{c.id}", None)
    first = (await services.incidents.events(inc.id))[0].text
    assert first.startswith("The check failed: The connection was refused. Never fine yet")
    await services.checks.record(c.id, GOOD, T0 + timedelta(minutes=5))
    await watch.tick(T0 + timedelta(minutes=5))
    assert "Back to OK" in [e.text for e in await services.incidents.events(inc.id)]
    await services.checks.record(c.id, GOOD, T0 + timedelta(minutes=5) + SETTLE)  # still looked at
    await watch.tick(T0 + timedelta(minutes=5) + SETTLE)
    assert (await services.incidents.get(inc.id)).closed_at is not None


async def test_a_certificate_about_to_end_is_a_warning_incident_when_warnings_open(monitoring_app):
    _, app = monitoring_app
    services = app.state.monitoring
    watch = await watching(services, open_for="warning")
    c = await made(services)
    await services.checks.record(c.id, Result(True, 200, 5, None, T0 + timedelta(days=5)), T0)
    await watch.tick(T0)
    [inc] = await services.incidents.watched()
    assert inc.severity == "warning" and "the certificate ends on" in inc.title
    quiet = await watching(services, open_for="critical")
    await services.incidents.change(inc.id, {"closed_at": T0, "holds": None})
    await quiet.tick(T0)
    assert await services.incidents.watched() == []


@pytest.mark.parametrize(
    ("how", "words"), [("delete", "The check was deleted"), ("pause", "The check was paused")]
)
async def test_deleting_or_pausing_a_check_settles_its_incident_and_says_why(
    monitoring_app, how, words
):
    _, app = monitoring_app
    services = app.state.monitoring
    watch = await watching(services)
    c = await made(services)
    await fail(services, c, T0)
    await watch.tick(T0)
    [inc] = await services.incidents.watched()
    if how == "delete":
        await services.checks.remove(c.id)
    else:
        await services.checks.change(c.id, {"paused": True}, T0)
    await watch.tick(T0 + timedelta(minutes=1))
    assert words in [e.text for e in await services.incidents.events(inc.id)]
    await watch.tick(T0 + timedelta(minutes=1) + SETTLE)
    assert (await services.incidents.get(inc.id)).closed_at is not None


# The API


def body(**more):
    return {"name": "Site", "url": "https://omnikrux.com"} | more


async def test_make_change_run_and_delete_with_the_audit_keeping_the_path_out(monitoring_app):
    http, _ = monitoring_app
    made_ = await http.post(API, json=body(url="https://omnikrux.com/private/path?key=SECRET"))
    assert made_.status_code == 201
    id = made_.json()["id"]
    changed = await http.put(f"{API}/{id}", json=body(every_minutes=15, paused=True))
    assert changed.json()["every_minutes"] == 15 and changed.json()["paused"]
    assert (await http.post(f"{API}/{id}/run")).status_code == 409  # paused
    detail = (await http.get(f"{API}/{id}")).json()
    assert detail["incident_id"] is None and detail["state"] == "new"
    assert (await http.delete(f"{API}/{id}")).status_code == 204
    assert (await http.get(f"{API}/{id}")).status_code == 404
    records = await monitoring_records(http)
    assert [r["action"] for r in records[-3:]] == ["check_add", "check_change", "check_remove"]
    assert "SECRET" not in str(records) and "private" not in str(records)


async def test_run_now_is_limited_to_once_in_ten_seconds(monitoring_app):
    http, app = monitoring_app
    app.state.monitoring.check_runner._transport = fake(lambda r: httpx.Response(200))
    id = (await http.post(API, json=body())).json()["id"]
    assert (await http.post(f"{API}/{id}/run")).json()["state"] == "ok"
    again = await http.post(f"{API}/{id}/run")
    assert (again.status_code, again.json()["detail"]["code"]) == (429, "too_soon")


@pytest.mark.parametrize(
    "bad",
    [
        {"url": "http://169.254.169.254/latest"},
        {"url": "ftp://site.test/"},
        {"url": "not a url"},
        {"every_minutes": 7},
        {"cert_days": 91},
        {"expect_status": 99},
        {"name": " "},
        {"severity": "info"},
    ],
)
async def test_bad_input_is_refused(monitoring_app, bad):
    http, _ = monitoring_app
    assert (await http.post(API, json=body(**bad))).status_code == 422


async def test_at_most_200_checks(monitoring_app):
    http, app = monitoring_app
    for i in range(200):
        await made(app.state.monitoring, name=f"c{i}")
    refused = await http.post(API, json=body())
    assert (refused.status_code, refused.json()["detail"]["code"]) == (422, "too_many")


async def test_below_admin_the_address_shows_only_scheme_and_host(monitoring_app):
    _, app = monitoring_app
    c = await made(app.state.monitoring, url="https://user:pw@site.test/p?key=SECRET")
    shown = _out(c, False, T0)
    assert shown.url == "https://site.test" and shown.url_hidden
    assert _out(c, True, T0).url.endswith("key=SECRET")


def test_the_input_trims_and_needs_a_web_address():
    assert CheckIn(name=" a ", url=" https://x.test ").url == "https://x.test"


async def test_two_failures_ten_seconds_apart_count_once(monitoring_app):
    _, app = monitoring_app
    store = app.state.monitoring.checks
    c = await made(app.state.monitoring)
    await store.record(c.id, BAD, T0)
    await store.record(c.id, BAD, T0 + timedelta(seconds=10))
    assert (await store.get(c.id)).state != "failing"
    await store.record(c.id, BAD, T0 + timedelta(seconds=40))
    assert (await store.get(c.id)).state == "failing"


async def test_a_rename_keeps_what_the_check_knows(monitoring_app):
    _, app = monitoring_app
    services = app.state.monitoring
    c = await made(services)
    await fail(services, c, T0)
    await services.checks.change(c.id, {"name": "Shop"}, T0 + timedelta(minutes=1))
    assert (await services.checks.get(c.id)).state == "failing"


async def test_nobody_looking_is_not_fine_and_does_not_settle(monitoring_app):
    _, app = monitoring_app
    services = app.state.monitoring
    watch = await watching(services)
    c = await made(services)
    await fail(services, c, T0)
    await watch.tick(T0 + timedelta(minutes=1))
    [inc] = await services.incidents.watched()
    await services.checks.record(c.id, GOOD, T0 + timedelta(minutes=5))
    await watch.tick(T0 + timedelta(minutes=5))
    await watch.tick(T0 + timedelta(hours=3))  # OmniKrux was off: no answer since
    assert (await services.incidents.get(inc.id)).closed_at is None


async def test_a_site_down_and_its_certificate_are_two_incidents(monitoring_app):
    _, app = monitoring_app
    services = app.state.monitoring
    watch = await watching(services, open_for="warning")
    c = await made(services)
    soon = Result(True, 200, 5, None, T0 + timedelta(days=5))
    await services.checks.record(c.id, soon, T0)
    await watch.tick(T0)
    await fail(services, c, T0 + timedelta(minutes=1))
    await watch.tick(T0 + timedelta(minutes=2))
    assert len(await services.incidents.watched()) == 2


async def test_the_expected_redirect_is_the_answer():
    def go(request):
        return httpx.Response(301, headers={"location": "http://169.254.169.254/"})

    assert (await run(fake(go), expect_status=301)).ok


async def test_resuming_a_paused_check_starts_from_nothing(monitoring_app):
    _, app = monitoring_app
    services = app.state.monitoring
    watch = await watching(services)
    c = await made(services)
    await fail(services, c, T0)
    await services.checks.change(c.id, {"paused": True}, T0 + timedelta(minutes=1))
    at = T0 + timedelta(minutes=10)
    await services.checks.change(c.id, {"paused": False}, at)
    await watch.tick(at)
    assert await services.incidents.watched() == []
    await services.checks.record(c.id, BAD, at)
    await watch.tick(at)
    assert await services.incidents.watched() == []
    await services.checks.record(c.id, BAD, at + timedelta(seconds=30))
    await watch.tick(at + timedelta(seconds=30))
    assert len(await services.incidents.watched()) == 1


async def test_a_shorter_interval_looks_again_and_writes_no_false_gap(monitoring_app):
    _, app = monitoring_app
    services = app.state.monitoring
    c = await made(services, every_minutes=60)
    await services.checks.record(c.id, GOOD, T0)
    at = T0 + timedelta(minutes=30)
    await services.checks.change(c.id, {"every_minutes": 1}, at)
    row = await services.checks.get(c.id)
    assert not overdue(row, at) and utc(row.next_at) <= at
    await services.checks.record(c.id, GOOD, at)
    assert not [x for x in await services.checks.changes(c.id) if "Not checked" in x.text]


async def test_a_stored_failure_nobody_looked_at_lately_opens_nothing(monitoring_app):
    _, app = monitoring_app
    services = app.state.monitoring
    watch = await watching(services)
    c = await made(services)
    await fail(services, c, T0)
    await watch.tick(T0 + timedelta(hours=5))
    assert await services.incidents.watched() == []
