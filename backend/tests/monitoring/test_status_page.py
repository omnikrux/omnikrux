"""The public status page (M25). Strangers read the file, so most of this is about what it holds."""

import re
from datetime import timedelta
from html.parser import HTMLParser
from types import SimpleNamespace

from omnikrux.hub.people.gate import read_token_may
from omnikrux.monitoring.checks.store import Result
from omnikrux.monitoring.models import now
from omnikrux.monitoring.status_page import Notice, Service, Window, build
from tests.monitoring.test_checks import BAD, GOOD, made, watching
from tests.monitoring.test_rules_api import monitoring_records

API = "/api/monitoring/status-page"
INCIDENTS = "/api/monitoring/incidents"

DATE = r"\d{1,2} \w+ \d{4}"
WHEN = DATE + r", \d\d:\d\d UTC"
FIXED = (
    r"Written on " + WHEN + r"\. This page does not update by itself\.",
    r"Something is not working\.|There is an open incident\.|No incident is listed here\.",
    r"The state of some services is not known\.|Every service listed here works\.",
    r"Services|Happening now|Ended in the last 14 days",
    r"Works|Does not work|Not known",
    r"It is not being checked at the moment\.|There is no fresh result\.",
    r"The last look failed and it is being checked again\.",
    r"Uptime, (7|30|90) days|\d+\.\d\d%|Not measured",
    r"since " + DATE + r"|watched \d+\.\d\d% of the time|.+ of planned work not counted",
    r"Since " + WHEN + r"|From " + WHEN + r" to " + WHEN,
)
ATTRS = {"lang", "charset", "name", "content", "http-equiv", "class", "data-state"}


class Page(HTMLParser):
    def __init__(self, page: str):
        super().__init__()
        self.words, self.tags, self.attrs, self._style = [], set(), set(), False
        self.feed(page)

    def handle_starttag(self, tag, attrs):
        self.tags.add(tag)
        self.attrs |= {name for name, _ in attrs}
        self._style = tag == "style"

    def handle_endtag(self, tag):
        self._style = False

    def handle_data(self, data):
        if not self._style and data.strip():
            self.words.append(data.strip())


def only_holds(page: str, *typed: str) -> None:
    """Every word of the file is either fixed wording or one of the texts typed for the public.
    Anything new that reaches the file fails here."""
    read = Page(page)
    assert read.attrs <= ATTRS, read.attrs - ATTRS
    assert not read.tags & {"script", "a", "img", "link", "iframe", "form", "object", "base"}
    for words in read.words:
        assert words in typed or any(re.fullmatch(p, words) for p in FIXED), words
    assert "url(" not in page and "@import" not in page and "://" not in page


async def put(http, title="Shop status", **checks):
    return await http.put(
        API, json={"title": title, "checks": [{"id": i, "name": n} for n, i in checks.items()]}
    )


async def opened(http, title, **more) -> str:
    answer = await http.post(
        INCIDENTS, json={"title": title, "severity": "critical", "tell": False} | more
    )
    assert answer.status_code == 201, answer.text
    return answer.json()["id"]


async def publish(http, id, text, show=True):
    now_says = (await http.get(f"{INCIDENTS}/{id}")).json()
    body = {
        "show": show,
        "text": text,
        "was_show": now_says.get("on_status_page", False),
        "was_text": now_says.get("public_text"),
    }
    return await http.put(f"{INCIDENTS}/{id}/status-page", json=body)


def test_render_takes_nothing_but_these_fields():
    assert set(Service.model_fields) == {"name", "state", "note", "windows"}
    assert set(Window.model_fields) == {"days", "percent", "since", "measured", "planned"}
    assert set(Notice.model_fields) == {"text", "began", "ended"}


async def test_the_file_holds_only_what_was_written_for_the_public(monitoring_app):
    http, app = monitoring_app
    services = app.state.monitoring
    watch = await watching(services)
    secret = await made(services, name="int-checkout-db", url="https://10.0.0.7/health-secret")
    hidden = await made(services, name="int-not-listed", url="https://hidden.internal/x")
    at = now()
    error = Result(False, error="secret-error: refused by 10.0.0.7")
    for check in (secret, hidden):
        await services.checks.record(check.id, error, at - timedelta(seconds=60))
        await services.checks.record(check.id, error, at - timedelta(seconds=30))
    await watch.tick(at)  # opens incidents titled with the checks' names

    private = await opened(http, "secret-title of the private one")
    shown = await opened(http, "secret-title of the shown one", link="#/monitoring/secret-link")
    await http.post(f"{INCIDENTS}/{shown}/notes", json={"text": "secret-note by Sam Roe"})
    await http.post(f"{INCIDENTS}/{private}/notes", json={"text": "secret-note two"})
    assert (await publish(http, shown, "Payments are slow.")).status_code == 200
    await http.post(f"{INCIDENTS}/{shown}/close", json={"what": "secret-fix"})
    assert (await put(http, Checkout=secret.id)).status_code == 200

    page = (await http.get(f"{API}/file")).text
    only_holds(page, "Shop status", "Checkout", "Payments are slow.")
    for never in ("secret", "int-", "10.0.0.7", "hidden.internal", "Sam Roe", private, shown):
        assert never not in page, never
    assert secret.id not in page
    assert "Does not work" in page and "Payments are slow." in page


async def test_typed_text_is_escaped(monitoring_app):
    http, app = monitoring_app
    check = await made(app.state.monitoring)
    title, name, text = "<script>t()</script>", '"><img src=x>', "</p><a href=//x>y</a>"
    assert (await put(http, title, **{name: check.id})).status_code == 200
    await publish(http, await opened(http, "t"), text)
    only_holds((await http.get(f"{API}/file")).text, title, name, text)


async def test_off_until_set_up_and_off_again(monitoring_app):
    http, app = monitoring_app
    check = await made(app.state.monitoring)
    id = await opened(http, "Broken")
    off = await http.get(f"{API}/file")
    assert (off.status_code, off.json()["detail"]["code"]) == (404, "not_set_up")
    assert (await http.get(API)).json() == {"title": None, "checks": []}
    assert (await http.get(f"{INCIDENTS}/{id}")).json()["status_page"] is False

    for bad in ([("nope", "Shop")], [(check.id, "A"), (check.id, "B")], [(check.id, "  ")]):
        body = {"title": "T", "checks": [{"id": i, "name": n} for i, n in bad]}
        assert (await http.put(API, json=body)).status_code == 422, bad

    assert (await put(http, Shop=check.id)).status_code == 200
    got = await http.get(f"{API}/file")
    assert got.headers["content-disposition"] == 'attachment; filename="status.html"'
    assert got.headers["content-security-policy"] == "sandbox"
    assert (await http.get(f"{INCIDENTS}/{id}")).json()["status_page"] is True
    assert (await publish(http, id, "  ")).json()["detail"]["code"] == "no_text"
    assert (await publish(http, "nope", "x")).status_code == 404
    on = (await publish(http, id, "We are on it.")).json()
    assert (on["on_status_page"], on["public_text"]) == (True, "We are on it.")
    stale = {"show": True, "text": "Old words", "was_show": False, "was_text": None}
    refused = await http.put(f"{INCIDENTS}/{id}/status-page", json=stale)
    assert (refused.status_code, refused.json()["detail"]["code"]) == (409, "changed")
    await publish(http, id, "We are on it.", show=False)
    assert "We are on it." not in (await http.get(f"{API}/file")).text
    kept = (await http.get(f"{INCIDENTS}/{id}")).json()
    assert (kept["on_status_page"], kept["public_text"]) == (False, "We are on it.")

    await app.state.monitoring.checks.remove(check.id)
    assert (await http.get(API)).json()["checks"] == []
    assert (await http.delete(API)).json() == {"title": None, "checks": []}
    assert (await http.get(f"{API}/file")).status_code == 404
    actions = [r["action"] for r in await monitoring_records(http)]
    assert actions.count("status_page") == 2 and actions.count("incident_status_page") == 3


async def test_state_uptime_and_the_14_days(monitoring_app):
    http, app = monitoring_app
    services = app.state.monitoring
    good = await made(services, every_minutes=5)
    stale = await made(services, name="Stale")
    paused = await made(services, name="Paused", paused=True)
    at = now().replace(hour=12, minute=0, second=0, microsecond=0)
    long_ago = at - timedelta(days=20)  # down for five minutes, then back
    for minutes, result in ((0, BAD), (1, BAD), (6, GOOD)):
        await services.checks.record(good.id, result, long_ago + timedelta(minutes=minutes))
    for minutes in (10, 5, 0):
        await services.checks.record(good.id, GOOD, at - timedelta(minutes=minutes))
    await services.checks.record(stale.id, GOOD, at - timedelta(hours=5))
    await put(http, Good=good.id, Old=stale.id, Off=paused.id)
    id = await opened(http, "t")
    await publish(http, id, "All fixed.")
    await http.post(f"{INCIDENTS}/{id}/close", json={})

    page = await build(services, at)
    words = Page(page).words
    assert words[words.index("Good") + 1] == "Works"
    assert words[words.index("Old") + 1 :][:2] == ["Not known", "There is no fresh result."]
    assert words[words.index("Off") + 1 :][:2] == [
        "Not known",
        "It is not being checked at the moment.",
    ]
    assert "Every service listed here works." not in words
    good_words = words[words.index("Good") : words.index("Old")]
    assert good_words[good_words.index("Uptime, 7 days") + 1] == "100.00%"
    assert good_words[good_words.index("Uptime, 30 days") + 1] == "80.00%"
    assert f"since {long_ago.day} {long_ago:%B %Y}" in good_words
    assert "All fixed." in page
    assert "All fixed." not in await build(services, now() + timedelta(days=15))


async def test_time_not_watched_and_planned_work_are_said(monitoring_app):
    http, app = monitoring_app
    services = app.state.monitoring
    check = await made(services, every_minutes=60)
    evening = now().replace(hour=20, minute=0, second=0, microsecond=0) - timedelta(days=3)
    for hour in range(49):  # first looked at 20:00, then every hour: nothing was missed
        await services.checks.record(check.id, GOOD, evening + timedelta(hours=hour))
    await put(http, Shop=check.id)
    last = evening + timedelta(hours=48)
    words = Page(await build(services, last)).words
    assert not [w for w in words if w.startswith("watched")], words

    for hour, result in ((1, BAD), (2, BAD), (3, BAD)):
        quiet = hour == 3
        await services.checks.record(check.id, result, last + timedelta(hours=hour), quiet=quiet)
    words = Page(await build(services, last + timedelta(hours=3))).words
    assert "1 h 0 min of planned work not counted" in words, words
    later = Page(await build(services, last + timedelta(hours=12))).words
    assert any(re.fullmatch(r"watched \d\d\.\d\d% of the time", w) for w in later), later


async def test_one_failed_look_is_not_green_and_no_check_claims_nothing(monitoring_app):
    http, app = monitoring_app
    services = app.state.monitoring
    check = await made(services)
    at = now()
    await services.checks.record(check.id, GOOD, at - timedelta(minutes=6))
    await services.checks.record(check.id, GOOD, at - timedelta(minutes=1))
    await services.checks.record(check.id, BAD, at)
    await put(http, Shop=check.id)
    words = Page(await build(services, at)).words
    assert words[words.index("Shop") + 1] == "Not known"
    await opened(http, "open but not published")
    await put(http)
    assert "No incident is listed here." in Page(await build(services, at)).words


def test_a_read_token_may_fetch_the_file():
    scope = {"type": "http", "method": "GET", "path": f"{API}/file"}
    directory = SimpleNamespace(owner=lambda path: SimpleNamespace(id="monitoring"))
    assert read_token_may(scope, directory)
    assert not read_token_may(scope | {"method": "PUT"}, directory)
