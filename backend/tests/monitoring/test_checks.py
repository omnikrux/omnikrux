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
from omnikrux.monitoring.checks.store import Result, clean, overdue
from omnikrux.monitoring.incidents.store import IncidentSettings, incident_out, proof_out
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
    assert first.startswith("Never fine yet. Failing since ") and first.endswith(
        ": The connection was refused."
    )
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


# M28: proof on the incident and "Reached through"


async def events(services, inc):
    return [e.text for e in await services.incidents.events(inc.id)]


async def test_an_incident_keeps_the_proof_and_a_second_error_only_adds_a_line(monitoring_app):
    _, app = monitoring_app
    services = app.state.monitoring
    watch = await watching(services)
    c = await made(services)
    await services.checks.record(c.id, GOOD, T0)
    await fail(services, c, T0 + timedelta(minutes=5))
    await watch.tick(T0 + timedelta(minutes=6))
    [inc] = await services.incidents.watched()
    first = await services.incidents.get(inc.id)
    proof = proof_out(first)
    assert proof.error == "The connection was refused" and proof.last_ok_at is not None
    assert (await events(services, inc))[0].startswith("Last fine ")
    await services.checks.record(
        c.id, Result(False, 502, error="The site answered 502"), T0 + timedelta(minutes=11)
    )
    await watch.tick(T0 + timedelta(minutes=12))
    assert proof_out(await services.incidents.get(inc.id)).error == "The connection was refused"
    await services.checks.record(c.id, GOOD, T0 + timedelta(minutes=20))
    await watch.tick(T0 + timedelta(minutes=20))
    await services.checks.record(c.id, GOOD, T0 + timedelta(minutes=20) + SETTLE)  # still looked at
    await watch.tick(T0 + timedelta(minutes=20) + SETTLE)
    done = await services.incidents.get(inc.id)
    assert incident_out(done).down_seconds == 14 * 60 + 30
    assert any(
        t.startswith("Closed by itself") and "From the first failure to the end: 14 minutes" in t
        for t in await events(services, inc)
    )


async def test_the_error_text_is_cleaned_before_it_is_kept():
    dirty = (
        "boom\x00\x1b[31m https://bob:hunter2@host.test/x Authorization: Bearer abc.def Cookie: sid=1; a=2 "
        + "z" * 500
    )
    out = clean(dirty)
    assert "hunter2" not in out and "abc.def" not in out and "sid=1" not in out
    assert "\x00" not in out and len(out) <= 300


async def test_a_site_behind_a_down_router_joins_its_incident_and_sends_nothing(monitoring_app):
    _, app = monitoring_app
    services = app.state.monitoring
    watch = await watching(services)
    router = await made(services, name="Router", every_minutes=15)
    site = await made(services, name="Site A", url="https://a.test/", through_id=router.id)
    await services.checks.record(router.id, GOOD, T0)
    await services.checks.record(site.id, GOOD, T0)
    await fail(services, router, T0 + timedelta(minutes=1))
    await fail(services, site, T0 + timedelta(minutes=1))
    await watch.tick(T0 + timedelta(minutes=2))
    [inc] = await services.incidents.watched()
    assert inc.target_id == f"check:{router.id}"
    assert any(t.startswith("Also down: Site A, since") for t in await events(services, inc))
    assert (await services.checks.behind(router.id)) == ["Site A"]


async def test_the_also_down_line_says_when_the_others_are_back(monitoring_app):
    _, app = monitoring_app
    services = app.state.monitoring
    watch = await watching(services)
    router = await made(services, name="Router", every_minutes=15)
    site = await made(services, name="Site A", url="https://a.test/", through_id=router.id)
    await services.checks.record(router.id, GOOD, T0)
    await services.checks.record(site.id, GOOD, T0)
    await fail(services, router, T0 + timedelta(minutes=1))
    await fail(services, site, T0 + timedelta(minutes=1))
    await watch.tick(T0 + timedelta(minutes=2))
    await services.checks.record(site.id, GOOD, T0 + timedelta(minutes=3))
    await watch.tick(T0 + timedelta(minutes=4))
    [inc] = await services.incidents.watched()
    assert (await events(services, inc))[-1] == "The others are back"


async def test_no_others_are_back_line_while_the_router_still_stands(monitoring_app):
    _, app = monitoring_app
    services = app.state.monitoring
    watch = await watching(services)
    router = await made(services, name="Router", every_minutes=15)
    site = await made(services, name="Site A", url="https://a.test/", through_id=router.id)
    await services.checks.record(router.id, GOOD, T0)
    await services.checks.record(site.id, GOOD, T0)
    await fail(services, router, T0 + timedelta(minutes=1))
    await fail(services, site, T0 + timedelta(minutes=1))
    await watch.tick(T0 + timedelta(minutes=2))
    await watch.tick(T0 + timedelta(minutes=4))
    for inc in await services.incidents.watched():
        assert "The others are back" not in await events(services, inc)


async def test_the_check_page_ignores_a_parent_incident_inside_a_quiet_window(
    monitoring_app, monkeypatch
):
    http, app = monitoring_app
    services = app.state.monitoring
    watch = await watching(services)
    router = await made(services, name="Router", every_minutes=15)
    site = await made(services, name="Site A", url="https://a.test/", through_id=router.id)
    await services.checks.record(router.id, GOOD, T0)
    await services.checks.record(site.id, GOOD, T0)
    await fail(services, router, T0 + timedelta(minutes=1))
    await fail(services, site, T0 + timedelta(minutes=1))
    await watch.tick(T0 + timedelta(minutes=2))
    assert (await http.get(f"{API}/{site.id}")).json()["behind"] == "Router"

    async def quiet(at, name):
        return "window"

    monkeypatch.setattr(services.quiet, "for_check", quiet)  # the watch would not link it
    assert (await http.get(f"{API}/{site.id}")).json()["behind"] is None


async def test_the_first_site_failure_makes_the_router_run_now(monitoring_app):
    _, app = monitoring_app
    services = app.state.monitoring
    router = await made(services, name="Router", every_minutes=15)
    site = await made(services, name="Site A", url="https://a.test/", through_id=router.id)
    await services.checks.record(router.id, GOOD, T0)
    await services.checks.record(site.id, BAD, T0 + timedelta(minutes=1))
    assert utc((await services.checks.get(router.id)).next_at) <= T0 + timedelta(minutes=1)


async def test_the_router_back_and_a_site_still_down_opens_the_sites_own_incident(monitoring_app):
    _, app = monitoring_app
    services = app.state.monitoring
    watch = await watching(services)
    router = await made(services, name="Router", every_minutes=15)
    site = await made(services, name="Site A", url="https://a.test/", through_id=router.id)
    await services.checks.record(site.id, GOOD, T0)
    await fail(services, router, T0 + timedelta(minutes=1))
    await fail(services, site, T0 + timedelta(minutes=1))
    await watch.tick(T0 + timedelta(minutes=2))
    await services.checks.record(router.id, GOOD, T0 + timedelta(minutes=3))
    await watch.tick(T0 + timedelta(minutes=3))
    await services.checks.record(site.id, BAD, T0 + timedelta(minutes=4))
    await watch.tick(T0 + timedelta(minutes=4))
    targets = {i.target_id for i in await services.incidents.watched() if i.closed_at is None}
    assert f"check:{site.id}" in targets


@pytest.mark.parametrize("how", ["pause", "delete"])
async def test_a_router_that_is_paused_or_gone_does_not_hold_the_others(monitoring_app, how):
    _, app = monitoring_app
    services = app.state.monitoring
    watch = await watching(services)
    router = await made(services, name="Router", every_minutes=15)
    site = await made(services, name="Site A", url="https://a.test/", through_id=router.id)
    await services.checks.record(router.id, GOOD, T0)
    await fail(services, router, T0 + timedelta(minutes=1))
    await fail(services, site, T0 + timedelta(minutes=1))
    if how == "pause":
        await services.checks.change(router.id, {"paused": True}, T0 + timedelta(minutes=1))
    else:
        await services.checks.remove(router.id)
    await watch.tick(T0 + timedelta(minutes=2))
    assert f"check:{site.id}" in {i.target_id for i in await services.incidents.watched()}


async def test_a_circle_is_refused_also_in_two_steps(monitoring_app):
    http, _ = monitoring_app
    a = (await http.post(API, json=body(name="A"))).json()["id"]
    b = (await http.post(API, json=body(name="B", through_id=a))).json()["id"]
    r = await http.put(f"{API}/{a}", json=body(name="A", through_id=b))
    assert (r.status_code, r.json()["detail"]["code"]) == (422, "circle")
    r = await http.put(f"{API}/{a}", json=body(name="A", through_id=a))
    assert r.status_code == 422


async def test_deleting_a_router_asks_first_and_clears_the_others(monitoring_app):
    http, _ = monitoring_app
    a = (await http.post(API, json=body(name="A"))).json()["id"]
    b = (await http.post(API, json=body(name="B", through_id=a))).json()["id"]
    assert (await http.delete(f"{API}/{a}")).status_code == 409
    assert (await http.delete(f"{API}/{a}?clear=true")).status_code == 204
    assert (await http.get(f"{API}/{b}")).json()["through_id"] is None


async def test_a_router_that_fails_again_still_holds_its_sites(monitoring_app):
    _, app = monitoring_app
    services = app.state.monitoring
    watch = await watching(services)
    router = await made(services, name="Router", every_minutes=15)
    site = await made(services, name="Site A", url="https://a.test/", through_id=router.id)
    await services.checks.record(site.id, GOOD, T0)
    await fail(services, router, T0 + timedelta(minutes=1))
    await watch.tick(T0 + timedelta(minutes=2))
    await services.checks.record(router.id, GOOD, T0 + timedelta(minutes=3))
    await watch.tick(T0 + timedelta(minutes=3))  # its incident says "ok" for now
    await fail(services, router, T0 + timedelta(minutes=4))
    await fail(services, site, T0 + timedelta(minutes=4))
    await watch.tick(T0 + timedelta(minutes=5))
    assert {i.target_id for i in await services.incidents.watched()} == {f"check:{router.id}"}


async def test_a_router_with_a_certificate_warning_back_makes_the_sites_look_again(monitoring_app):
    _, app = monitoring_app
    services = app.state.monitoring
    router = await made(services, name="Router", every_minutes=15)
    site = await made(services, name="Site A", url="https://a.test/", through_id=router.id)
    await fail(services, router, T0)
    await fail(services, site, T0)
    await services.checks.record(site.id, BAD, T0 + timedelta(minutes=1))
    await services.checks.record(
        router.id, Result(True, 200, 5, None, T0 + timedelta(days=3)), T0 + timedelta(minutes=2)
    )
    assert utc((await services.checks.get(site.id)).next_at) <= T0 + timedelta(minutes=2)


@pytest.mark.parametrize(
    "dirty",
    [
        "x ?access_token=abc123 y",
        "client_secret=abc123",
        '{"password": "abc123"}',
        "got Bearer abc123",
        "https://bob:p@ss@host.test/x",
        "failed\nAuthorization: Bearer abc123",
    ],
)
def test_more_secrets_are_removed(dirty):
    assert "abc123" not in clean(dirty) and "p@ss" not in clean(dirty)


# The messages, the wait limit, the errors kept (M28 review)


async def test_the_messages_hold_the_error_and_stay_in_200_with_the_link_whole(monitoring_app):
    from tests.monitoring.test_incidents import GUIDE, FakeHub

    _, app = monitoring_app
    services = app.state.monitoring
    services.hub = hub = FakeHub()
    watch = IncidentWatch(services, services.incidents, enabled=False)
    await services.incidents.put_settings(IncidentSettings(channel_id="c1", wait_minutes=5))
    c = await made(services, name="Shop " + "n" * 40, instructions_url=GUIDE)
    await services.checks.record(c.id, GOOD, T0)
    bad = Result(False, 502, error="The site answered 502 token=hunter2 " + "e" * 200)
    await services.checks.record(c.id, bad, T0 + timedelta(minutes=5))
    await services.checks.record(c.id, bad, T0 + timedelta(minutes=5, seconds=30))
    for minutes in (6, 12, 18):
        await watch.tick(T0 + timedelta(minutes=minutes))
    first, second, bell = [n["title"] for n in hub.notices()[:3]]
    for title in (first, second, bell):
        assert len(title) <= 200 and title.endswith(f" Instructions: {GUIDE}")
        assert "Shop " + "n" * 40 in title and "hunter2" not in title
    assert "Last fine" in first and "Failing since" in first
    short = await made(services, name="Blog", url="https://b.test/")
    await services.checks.record(short.id, GOOD, T0 + timedelta(minutes=17))
    await fail(services, short, T0 + timedelta(minutes=18))
    await watch.tick(T0 + timedelta(minutes=19))
    [blog] = [n["title"] for n in hub.notices() if "Blog" in n["title"]]
    assert "The connection was refused" in blog


async def test_a_site_waits_at_most_90_seconds_for_a_router_nobody_looks_at(monitoring_app):
    _, app = monitoring_app
    services = app.state.monitoring
    watch = await watching(services)
    router = await made(services, name="Router", every_minutes=15)
    site = await made(services, name="Site A", url="https://a.test/", through_id=router.id)
    await services.checks.record(router.id, GOOD, T0)
    await services.checks.record(site.id, GOOD, T0)
    await fail(services, site, T0 + timedelta(minutes=1))
    await watch.tick(T0 + timedelta(minutes=2))
    assert await services.incidents.watched() == []
    await watch.tick(T0 + timedelta(minutes=2, seconds=100))
    [inc] = await services.incidents.watched()
    assert inc.target_id == f"check:{site.id}"


async def test_many_different_errors_add_a_line_once_each_and_stop_after_ten(monitoring_app):
    _, app = monitoring_app
    services = app.state.monitoring
    watch = await watching(services)
    c = await made(services)
    await fail(services, c, T0)
    await watch.tick(T0 + timedelta(minutes=1))
    [inc] = await services.incidents.watched()
    at = T0 + timedelta(minutes=1)
    for n in [502, 503, 502, 503, *range(600, 620)]:
        at += timedelta(minutes=1)
        await services.checks.record(c.id, Result(False, n, error=f"The site answered {n}"), at)
        await watch.tick(at)
    now_lines = [t for t in await events(services, inc) if t.startswith("Now: ")]
    assert now_lines[:2] == ["Now: The site answered 502", "Now: The site answered 503"]
    assert len(now_lines) == 9  # ten errors kept in all, the first one is the proof's own


async def test_a_weekly_job_says_the_day_it_last_called():
    c = row(kind="job", last_at=T0 - timedelta(days=6), state_since=T0, last_error="No call")
    text = IncidentWatch._first_words(c)
    assert (T0 - timedelta(days=6)).strftime("%Y-%m-%d") in text and "Expected by" in text


async def test_a_check_paused_while_failing_has_no_down_time_to_state(monitoring_app):
    _, app = monitoring_app
    services = app.state.monitoring
    watch = await watching(services)
    c = await made(services)
    await fail(services, c, T0)
    await watch.tick(T0)
    [inc] = await services.incidents.watched()
    await services.checks.change(c.id, {"paused": True}, T0)
    await watch.tick(T0 + timedelta(minutes=1))
    await watch.tick(T0 + timedelta(minutes=1) + SETTLE)
    done = await services.incidents.get(inc.id)
    assert done.closed_at is not None and incident_out(done).down_seconds is None
    assert not any("first failure to the end" in t for t in await events(services, inc))


async def test_an_import_adds_checks_once_and_the_same_file_twice_adds_nothing(monitoring_app):
    from tests.monitoring.test_job_checks import FakeHub

    http, app = monitoring_app
    app.state.monitoring.hub = FakeHub()
    file = {
        "checks": [
            body(name="Shop", url="https://shop.test/MYPATH"),
            {"kind": "job", "name": "Backup", "every_minutes": 60, "grace_minutes": 30},
        ]
    }
    first = await http.post(f"{API}/import", json=file)
    assert first.status_code == 201
    added = first.json()["added"]
    assert [a["name"] for a in added] == ["Shop", "Backup"]
    assert added[0]["ping_url"] is None and "/ping/" in added[1]["ping_url"]
    second = (await http.post(f"{API}/import", json=file)).json()
    assert (second["added"], second["skipped"]) == ([], 2)
    assert len((await http.get(API)).json()) == 2
    records = await monitoring_records(http)
    assert [r["action"] for r in records[-1:]] == ["check_import"]
    assert "Shop" not in str(records) and "MYPATH" not in str(records)


async def test_an_import_is_all_or_nothing(monitoring_app):
    http, app = monitoring_app
    refused = await http.post(
        f"{API}/import",
        json={"checks": [body(name="Fine"), body(name="Bad", url="http://169.254.169.254/x")]},
    )
    assert refused.status_code == 422
    assert "Bad" in refused.json()["detail"]["message"]  # it says which row
    assert (await http.get(API)).json() == []
    for i in range(199):
        await made(app.state.monitoring, name=f"c{i}")
    over = await http.post(f"{API}/import", json={"checks": [body(name="x1"), body(name="x2")]})
    assert (over.status_code, over.json()["detail"]["code"]) == (422, "too_many")
    assert len((await http.get(API)).json()) == 199
    assert (await http.post(f"{API}/import", json={"checks": []})).status_code == 422


async def test_an_import_with_the_same_row_twice_adds_it_once(monitoring_app):
    http, _ = monitoring_app
    row = body(name="Twice", url="https://twice.test")
    answer = (await http.post(f"{API}/import", json={"checks": [row, row]})).json()
    assert (len(answer["added"]), answer["skipped"]) == (1, 1)


async def test_an_import_refuses_a_row_that_names_a_check_to_go_through(monitoring_app):
    http, _ = monitoring_app
    row = body(name="Through", url="https://through.test", through_id="abc")
    refused = await http.post(f"{API}/import", json={"checks": [row]})
    assert (refused.status_code, refused.json()["detail"]["code"]) == (422, "no_through")
    assert (await http.get(API)).json() == []


async def test_an_answer_for_an_old_address_is_dropped(monitoring_app):
    _, app = monitoring_app
    store = app.state.monitoring.checks
    c = await made(app.state.monitoring)
    await store.change(c.id, {"url": "https://new.test/"}, T0)
    await store.record(c.id, GOOD, T0, url="https://site.test/")  # the call that was out
    assert (await store.get(c.id)).state == "new"
