"""A certificate's end date as a Calendar key date (X231): when it is sent, that a renewal needs
two looks in a row, that Calendar being off changes nothing, and the removal."""

from datetime import timedelta

from omnikrux.appkit import HubAnswered, HubUnreachable
from omnikrux.monitoring.checks.store import Result
from tests.monitoring.test_checks import API, T0, body, made

RELAY = "/internal/relay/calendar/managed-dates"
ENDS = T0 + timedelta(days=30)
DAY = f"{ENDS:%Y-%m-%d}"
NEW = T0 + timedelta(days=90)


class CalendarHub:
    """The hub as Monitoring sees it: the team list, and Calendar behind the relay."""

    def __init__(self, error=None, saved=None, asked=None):
        self.error, self.saved, self.asked = error, saved, asked  # `asked`: the answer to a probe
        self.sent, self.probes = [], []

    async def call(self, method, path, body=None, *, person=None):
        if path == "/internal/team":
            return {
                "people": [
                    {"id": "u-ana", "name": "Ana", "email": "a@x.test"},
                    {"id": "u-ben", "name": "Ben", "email": "b@x.test"},
                ]
            }
        assert path == RELAY and method == "POST"
        if not body["items"]:
            self.probes.append(person)
            if self.asked:
                raise self.asked
            return {"saved": []}
        if self.error:
            raise self.error
        self.sent.append(body["items"])
        return {
            "saved": [i["source_id"] for i in body["items"]] if self.saved is None else self.saved
        }


def seen(ends):
    return Result(True, 200, 5, None, ends)


async def watched(app, hub=None, **more):
    services = app.state.monitoring
    services.hub = hub or CalendarHub()
    return services, await made(services, cert_owner_id="u-ana", **more)


async def test_the_date_is_sent_with_the_owner_once_and_marked_when_calendar_saved_it(
    monitoring_app,
):
    _, app = monitoring_app
    services, c = await watched(app)
    assert await services.checks.dates_due(T0, 5) == []  # no certificate seen yet
    await services.checks.record(c.id, seen(ENDS), T0)
    await services.check_runner.sync_dates(T0)
    [[item]] = services.hub.sent
    assert item == {
        "source_id": c.id,
        "name": "Certificate of Site",
        "date": DAY,
        "link": "#/monitoring/alerts",
        "owner_id": "u-ana",
    }
    assert (await services.checks.get(c.id)).cert_date_sent == DAY
    await services.check_runner.sync_dates(T0 + timedelta(hours=5))
    assert len(services.hub.sent) == 1  # nothing new to say


async def test_a_new_date_moves_only_after_two_looks_in_a_row_and_a_blank_one_changes_nothing(
    monitoring_app,
):
    _, app = monitoring_app
    services, c = await watched(app)
    store = services.checks
    await store.record(c.id, seen(ENDS), T0)
    await services.check_runner.sync_dates(T0)
    gone = Result(False, error="The connection was refused")
    await store.record(c.id, seen(NEW), T0 + timedelta(minutes=5))  # a site shows another one
    assert (await store.get(c.id)).cert_date_next == DAY
    await store.record(c.id, seen(ENDS), T0 + timedelta(minutes=10))  # and the old one is back
    await store.record(c.id, gone, T0 + timedelta(minutes=15))  # down: no certificate read
    await store.record(c.id, Result(True, 200, 5), T0 + timedelta(minutes=20))  # no certificate
    assert (await store.get(c.id)).cert_date_next is None
    await store.record(c.id, seen(NEW), T0 + timedelta(minutes=25))
    assert (await store.get(c.id)).cert_date_next is None  # one look: not yet
    await store.record(c.id, seen(NEW), T0 + timedelta(minutes=30))
    assert (await store.get(c.id)).cert_date_next == f"{NEW:%Y-%m-%d}"
    await services.check_runner.sync_dates(T0 + timedelta(hours=1))
    [_, [moved]] = services.hub.sent
    assert moved["date"] == f"{NEW:%Y-%m-%d}" and "owner_id" not in moved  # the owner stays


async def test_calendar_off_or_refusing_never_stops_the_check_and_the_date_is_sent_later(
    monitoring_app,
):
    _, app = monitoring_app
    hub = CalendarHub(error=HubUnreachable("down"))
    services, c = await watched(app, hub)
    await services.checks.record(c.id, seen(ENDS), T0)
    await services.check_runner.sync_dates(T0)
    row = await services.checks.get(c.id)
    assert row.cert_date_sent is None and row.state == "ok"
    from omnikrux.monitoring.checks.api import _out

    assert _out(row, True, T0).cert_calendar == "waiting"
    hub.error = None
    await services.check_runner.sync_dates(T0 + timedelta(minutes=30))
    assert hub.sent == []  # tried a moment ago: once an hour
    await services.check_runner.sync_dates(T0 + timedelta(hours=1, seconds=1))
    assert (await services.checks.get(c.id)).cert_date_sent == DAY
    hub.saved = []  # Calendar answers but did not save it: not marked
    await services.checks.record(c.id, seen(NEW), T0 + timedelta(hours=2))
    await services.checks.record(c.id, seen(NEW), T0 + timedelta(hours=2, minutes=5))
    await services.check_runner.sync_dates(T0 + timedelta(hours=3))
    assert (await services.checks.get(c.id)).cert_date_sent == DAY


async def test_taking_the_owner_away_sends_the_removal_and_a_delete_does_too(monitoring_app):
    http, app = monitoring_app
    services = app.state.monitoring
    services.hub = hub = CalendarHub()
    made_ = (await http.post(API, json=body(cert_owner_id="u-ana"))).json()
    assert made_["cert_owner_id"] == "u-ana" and made_["cert_calendar"] == "waiting"
    assert len(hub.probes) == 1  # Calendar was asked whether this person may
    await services.checks.record(made_["id"], seen(ENDS), T0)
    await services.check_runner.sync_dates(T0)
    shown = (await http.get(f"{API}/{made_['id']}")).json()
    assert shown["cert_calendar"] == "in"
    await http.put(f"{API}/{made_['id']}", json=body())  # no owner now
    await services.check_runner.sync_dates(T0 + timedelta(seconds=1))
    assert hub.sent[-1] == [{"source_id": made_["id"], "date": None}]
    assert (await services.checks.get(made_["id"])).cert_date_sent is None
    again = (await http.post(API, json=body(name="Two", cert_owner_id="u-ana"))).json()
    await services.checks.record(again["id"], seen(ENDS), T0)
    await services.check_runner.sync_dates(T0)
    assert (await http.delete(f"{API}/{again['id']}")).status_code == 204
    assert hub.sent[-1] == [{"source_id": again["id"], "date": None}]


async def test_a_new_owner_is_sent_and_a_removal_after_it_is_not_lost_when_calendar_is_down(
    monitoring_app,
):
    http, app = monitoring_app
    services = app.state.monitoring
    services.hub = hub = CalendarHub()
    c = (await http.post(API, json=body(cert_owner_id="u-ana"))).json()
    await services.checks.record(c["id"], seen(ENDS), T0)
    await services.check_runner.sync_dates(T0)
    hub.error = HubUnreachable("down")
    await http.put(f"{API}/{c['id']}", json=body(cert_owner_id="u-ben"))
    await http.put(f"{API}/{c['id']}", json=body())  # then nobody
    hub.error = None
    await services.check_runner.sync_dates(T0 + timedelta(hours=2))
    assert hub.sent[-1] == [{"source_id": c["id"], "date": None}]
    # a delete before the first send still asks Calendar to drop what it may hold
    d = (await http.post(API, json=body(name="Two", cert_owner_id="u-ana"))).json()
    assert (await http.delete(f"{API}/{d['id']}")).status_code == 204
    assert hub.sent[-1] == [{"source_id": d["id"], "date": None}]


async def test_an_owner_changed_during_a_send_is_sent_again(monitoring_app):
    http, app = monitoring_app
    services = app.state.monitoring
    services.hub = CalendarHub()
    c = (await http.post(API, json=body(cert_owner_id="u-ana"))).json()
    await services.checks.record(c["id"], seen(ENDS), T0)
    await services.checks.dates_sent({c["id"]: ("u-old", DAY)})  # the call carried another owner
    assert (await services.checks.get(c["id"])).cert_date_sent is None
    await services.checks.dates_sent({c["id"]: ("u-ana", DAY)})
    assert (await services.checks.get(c["id"])).cert_date_sent == DAY


async def test_a_person_without_the_calendar_right_cannot_turn_it_on_and_nothing_else_can(
    monitoring_app,
):
    http, app = monitoring_app
    services = app.state.monitoring
    no = HubAnswered(403, {"code": "operator_needed", "message": "Ask someone with Operator."})
    services.hub = CalendarHub(asked=no)
    refused = await http.post(API, json=body(cert_owner_id="u-ana"))
    assert refused.status_code == 403 and "Operator" in refused.json()["detail"]["message"]
    assert (await http.get(API)).json() == []
    services.hub = CalendarHub(asked=HubAnswered(503, {"code": "app_not_installed"}))
    assert (await http.post(API, json=body(cert_owner_id="u-ana"))).status_code == 201  # waits
    for bad in (
        body(url="http://site.test/", cert_owner_id="u-ana"),  # no certificate
        {
            "kind": "job",
            "name": "J",
            "every_minutes": 60,
            "grace_minutes": 30,
            "cert_owner_id": "u-ana",
        },
        body(cert_owner_id="u-nobody"),  # not in OmniKrux
    ):
        assert (await http.post(API, json=bad)).status_code == 422
    imported = await http.post(
        f"{API}/import", json={"checks": [body(name="I", cert_owner_id="u-ana")]}
    )
    assert imported.status_code == 422
