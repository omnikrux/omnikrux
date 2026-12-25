"""C20: an account shared for busy times only. The person is never in `usable_by`, so every list,
lend and search that already checks it stays closed; only Calendar's own route names them."""

import json

from omnikrux.joinkey import HEADER as KEY_HEADER
from omnikrux.security.identity import HEADER, Grant, Identity
from tests.hub.conftest import INTERNAL
from tests.hub.split import KEYS
from tests.hub.test_account_owners import _as, _for, _lend, _listed, _person
from tests.hub.test_accounts_api import _audit, _caldav

BUSY = "/internal/accounts/busy"


def _put(hub, account, people):
    return hub.put(f"/api/hub/accounts/{account}/shares", json={"shared_with": people})


def _busy(hub, user, app="calendar"):
    headers = {KEY_HEADER: KEYS[app]}
    if user is not None:
        grants = (Grant("viewer", app),)
        headers[HEADER] = Identity("user", user.id, user.name, user.id, "sso", grants).encode()
    return hub.request("GET", INTERNAL + BUSY, headers=headers)


def _setup(hub):
    hub.register("email", ["mail.read", "mail.send", "calendar"])
    hub.register("calendar", ["calendar"])
    ana, bo = _person(hub, "ana"), _person(hub, "bo")
    _as(hub, ana)
    account = _caldav(hub)["id"]
    return ana, bo, account


def test_busy_only_shows_the_account_to_calendar_and_to_nothing_else(hub):
    _ana, bo, account = _setup(hub)
    answer = _put(hub, account, [{"kind": "user", "id": bo.id, "level": "busy"}])
    assert answer.status_code == 200
    assert answer.json()["busy_with"] == [{"kind": "user", "id": bo.id}]
    assert answer.json()["shared_with"] == []
    _as(hub, bo)
    assert _listed(hub) == []
    assert _lend(hub, bo, account).status_code == 404
    assert _for(hub, bo, "GET", "/internal/accounts?app=email").json()["accounts"] == []
    seen = _busy(hub, bo).json()["accounts"]
    assert seen == [{"id": account, "name": seen[0]["name"], "owner_name": "ana"}]
    assert set(seen[0]) == {"id", "name", "owner_name"}
    assert _busy(hub, bo, "email").status_code == 403
    assert _busy(hub, None).json() == {"accounts": []}
    assert hub.get("/api/hub/accounts").json()["accounts"] == []


def test_full_wins_and_a_group_works_and_the_owner_is_not_listed(hub):
    ana, bo, account = _setup(hub)
    both = [
        {"kind": "group", "id": "ops", "level": "busy"},
        {"kind": "user", "id": bo.id, "level": "full"},
    ]
    assert _put(hub, account, both).status_code == 200
    cy = _person(hub, "cy", groups=["ops"])
    _as(hub, bo)
    assert _busy(hub, bo).json() == {"accounts": []}  # full, so not a busy only account
    assert _listed(hub) == [account]
    assert [a["id"] for a in _busy(hub, cy).json()["accounts"]] == [account]
    # an old account, shared before the update, stays full
    _as(hub, ana)
    assert _put(hub, account, [{"kind": "user", "id": bo.id}]).json()["shared_with"] == [
        {"kind": "user", "id": bo.id}
    ]
    # handed over: the new owner leaves both lists
    store = hub.app.state.accounts.store
    hub.run(store.set_people(account, busy_with=[{"kind": "user", "id": bo.id}]))
    hub.run(store.set_people(account, bo.id, owner_id=bo.id))
    assert hub.run(store.get(account)).busy_with == []


def test_the_same_person_at_two_levels_and_a_busy_account_without_a_calendar_are_refused(hub):
    ana, bo, account = _setup(hub)
    twice = [
        {"kind": "user", "id": bo.id, "level": "full"},
        {"kind": "user", "id": bo.id, "level": "busy"},
    ]
    assert _put(hub, account, twice).status_code == 422
    mail = hub.run(
        hub.app.state.accounts.store.upsert_password(
            "imap", "m@example.com", ["mail.read"], "pw", {"username": "m"}, None, owner=ana.id
        )
    )
    busy = [{"kind": "user", "id": bo.id, "level": "busy"}]
    answer = _put(hub, mail.id, busy)
    assert (answer.status_code, answer.json()["detail"]["code"]) == (422, "no_calendar")


def test_the_audit_record_counts_both_lists_and_the_version_covers_both(hub):
    _, bo, account = _setup(hub)
    cy = _person(hub, "cy")
    [one] = hub.get("/api/hub/accounts").json()["accounts"]
    first = _put(hub, account, [{"kind": "user", "id": bo.id, "level": "busy"}])
    assert first.status_code == 200 and first.json()["version"] != one["version"]
    record = [r for r in _audit(hub) if r.action == "account_share"][-1]
    details = json.loads(record.details)
    assert (details["full"], details["busy"]) == (0, 1)
    stale = hub.put(
        f"/api/hub/accounts/{account}/shares",
        json={"shared_with": [{"kind": "user", "id": cy.id}], "version": one["version"]},
    )
    assert (stale.status_code, stale.json()["detail"]["code"]) == (409, "changed")


def test_removing_a_person_ends_their_busy_access(hub):
    _, bo, account = _setup(hub)
    store = hub.app.state.accounts.store
    hub.run(store.set_people(account, busy_with=[{"kind": "user", "id": bo.id}]))
    admin = hub.run(hub.app.state.people.break_glass())
    _as(hub, admin)
    assert hub.delete(f"/api/hub/people/{bo.id}").status_code == 204
    assert hub.run(store.get(account)).busy_with == []
