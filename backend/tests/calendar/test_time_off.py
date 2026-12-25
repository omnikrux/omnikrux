"""C17: days off with approval. Whose record a person has, who may answer, what others see, and
what an answer does. Ana asks, Lee is her approver, Ada is a Calendar admin, Vic only looks."""

import asyncio

import pytest
from sqlalchemy import create_engine, text

from omnikrux.db import CALENDAR_CHAIN, upgrade_chain
from omnikrux.security.identity import HEADER, Grant, Identity
from tests.calendar.test_oncall import API, join, person, shifts
from tests.signin import as_person

DAYS = {"kind": "sick", "start_date": "2026-12-10", "end_date": "2026-12-11", "note": "SECRET"}
AWAY = {"id", "person_id", "start_date", "end_date"}


def who(name, role="viewer", email=None):
    return as_person("calendar", role, f"u-{name}", email)


def machine(kind, owner, role):
    grants = (Grant(role, "calendar"),)
    made = Identity(kind, "t1", "script", "token script", "token", grants, owner=owner)
    return {HEADER: made.encode()}


@pytest.fixture
def team(cal):
    for name in ("Ana", "Lee", "Vic"):
        cal.hub.join(name)
    return cal


async def ask(cal, name="ana", status=200, **body):
    got = await cal.client.post(f"{API}/pto", json=DAYS | body, headers=who(name))
    assert got.status_code == status, got.text
    return got.json()


async def seen(cal, headers):
    got = await cal.client.get(f"{API}/pto", headers=headers)
    assert got.status_code == 200, got.text
    return got.json()


async def decide(cal, row, headers, approve=True, reason="", **more):
    body = {"approve": approve, "reason": reason, "version": row["version"], **more}
    return await cal.client.post(f"{API}/pto/{row['id']}/decide", json=body, headers=headers)


async def attention(cal, headers):
    got = await cal.client.get("/internal/hub/attention", headers=headers)
    assert got.status_code == 200, got.text
    return got.json()["items"]


async def with_approver(cal, approver="u-lee"):
    """Ana's request, with `approver` set for her."""
    row = await ask(cal)
    url = f"{API}/people/{row['person_id']}/time-off"
    # while a request waits the account can't move, but the approver can be set
    body = {"account_id": "u-ana", "approver_id": approver, "pto_days": 21}
    done = await cal.client.put(url, json=body)
    assert done.status_code == 200, done.text
    return row


async def test_a_viewer_asks_and_gets_a_record_with_their_name(team):
    async with team.app.state.engine.begin() as conn:
        await conn.execute(text("INSERT INTO calendar_settings VALUES ('pto_days', '21')"))
    row = await ask(team)
    assert (row["state"], row["mine"]) == ("requested", True)
    mine, *_ = (await team.client.get(f"{API}/people", headers=who("ana"))).json()
    assert (mine["name"], mine["is_me"], mine["email"], mine["pto_days"]) == ("Ana", True, "", 21)
    assert (await ask(team, start_date="2026-12-14", end_date="2026-12-14"))["state"] == "requested"
    assert len((await team.client.get(f"{API}/people")).json()) == 1
    assert "SECRET" not in str(team.hub.audits) and "sick" not in str(team.hub.audits)


async def test_alone_the_days_are_saved_at_once(cal):
    body = DAYS | {"kind": "national"}
    row = (await cal.client.post(f"{API}/pto", json=body)).json()
    assert (row["state"], row["kind"]) == ("approved", "national")
    # someone who can't approve changes nothing; the hub silent means nothing is saved
    cal.hub.join("Vic")
    more = {"start_date": "2026-12-20", "end_date": "2026-12-20"}
    assert (await cal.client.post(f"{API}/pto", json=DAYS | more)).json()["state"] == "approved"
    cal.hub.team_down = True
    more = {"start_date": "2026-12-22", "end_date": "2026-12-22"}
    lost = await cal.client.post(f"{API}/pto", json=DAYS | more)
    assert lost.status_code == 503 and lost.json()["detail"]["code"] == "people_unknown"
    assert len(await seen(cal, who("ada", "admin"))) == 2


async def test_only_the_person_their_approver_and_admins_see_more_than_away(team):
    row = await with_approver(team)
    lee, vic, op = who("lee"), who("vic"), who("vic", "operator")
    for headers in (who("ana"), lee, who("ada", "admin")):
        [full] = await seen(team, headers)
        assert (full["kind"], full["note"], full["state"]) == ("sick", "SECRET", "requested")
    for headers in (vic, op, machine("token", "u-vic", "viewer")):
        assert await seen(team, headers) == []
    assert (await decide(team, row, lee)).json()["state"] == "approved"
    for headers in (vic, op, machine("assistant", "u-vic", "operator")):
        [away] = await seen(team, headers)
        assert set(away) == AWAY
    [him] = (await team.client.get(f"{API}/people", headers=vic)).json()
    assert not {"account_id", "approver_id", "approver", "pto_days"} & set(him)
    [hers] = (await team.client.get(f"{API}/people", headers=who("ana"))).json()
    assert hers["approver"] == "Lee" and "approver_id" not in hers
    assert (await team.client.get(f"{API}/team", headers=op)).status_code == 403
    names = (await team.client.get(f"{API}/team")).json()
    assert {n["name"] for n in names} == {"Ada", "Ana", "Lee", "Vic"} and "@" not in str(names)


async def test_nobody_else_answers_changes_or_removes_and_nobody_their_own(team):
    row = await with_approver(team)
    url = f"{API}/pto/{row['id']}"
    vic = who("vic", "operator")
    assert (await decide(team, row, vic)).status_code == 404
    assert (await team.client.put(url, json=DAYS, headers=vic)).status_code == 404
    assert (await team.client.delete(url, headers=vic)).status_code == 404
    # an admin may answer, never rewrite
    assert (await team.client.put(url, json=DAYS)).status_code == 403
    assert (await team.client.delete(url)).status_code == 403
    for own in (who("ana"), who("ana", "admin"), machine("token", "u-ana", "admin")):
        assert (await decide(team, row, own)).json()["detail"]["code"] == "own_request"
    # a read-only token writes nothing, whoever made it
    for token in (machine("token", "u-lee", "viewer"), machine("token", "u-ana", "viewer")):
        assert (await decide(team, row, token)).status_code == 403
        assert (await team.client.post(f"{API}/pto", json=DAYS, headers=token)).status_code == 403
    assert (await decide(team, row, machine("assistant", "u-lee", "admin"))).status_code == 403
    # as an admin she can't move her record away from the request, or drop her approver
    ana = f"{API}/people/{row['person_id']}/time-off"
    for body in ({"approver_id": "u-lee"}, {"account_id": "u-ana"}):
        moved = await team.client.put(ana, json=body, headers=who("ana", "admin"))
        assert moved.json()["detail"]["code"] == "own_approver"
    assert (await seen(team, who("ana")))[0]["state"] == "requested"


async def test_days_off_never_move_to_another_account(team):
    row = await with_approver(team)
    await decide(team, row, who("lee"), approve=False, reason="Release week")
    url = f"{API}/people/{row['person_id']}/time-off"
    for account in ("u-vic", None):
        moved = await team.client.put(url, json={"account_id": account, "approver_id": "u-lee"})
        assert moved.json()["detail"]["code"] == "holds_days"
    assert await seen(team, who("vic")) == []


async def test_one_person_with_the_emergency_account_too_does_not_wait_for_themselves(cal):
    cal.hub.join("Glass", "admin")
    cal.hub.team[-1]["kind"] = "break_glass"
    row = (await cal.client.post(f"{API}/pto", json=DAYS)).json()
    assert row["state"] == "approved"
    # the same with people who can't answer; set as approver, the emergency account does
    assert (await cal.client.delete(f"{API}/pto/{row['id']}")).status_code == 204
    cal.hub.join("Vic")
    row = (await cal.client.post(f"{API}/pto", json=DAYS)).json()
    assert row["state"] == "approved"
    assert (await cal.client.delete(f"{API}/pto/{row['id']}")).status_code == 204
    ada = f"{API}/people/{row['person_id']}"
    [p] = (await cal.client.get(f"{API}/people")).json()
    body = {"account_id": "u-ada", "approver_id": "u-glass", "version": p["time_off_version"]}
    assert (await cal.client.put(f"{ada}/time-off", json=body)).status_code == 200
    row = (await cal.client.post(f"{API}/pto", json=DAYS)).json()
    assert row["state"] == "requested"
    # and starting again with a new record doesn't drop the approver
    assert (await cal.client.delete(f"{API}/pto/{row['id']}")).status_code == 204
    assert (await cal.client.delete(ada)).json()["detail"]["code"] == "own_approver"


async def test_two_answers_the_second_is_told_and_a_rejection_says_why(team):
    row = await with_approver(team)
    assert (await decide(team, row, who("lee"), approve=False, reason=" ")).status_code == 422
    both = await asyncio.gather(
        decide(team, row, who("lee"), approve=False, reason="Release week"),
        decide(team, row, who("ada", "admin")),
    )
    assert sorted(r.status_code for r in both) == [200, 409]
    late = next(r for r in both if r.status_code == 409).json()["detail"]
    assert late["code"] == "decided" and "already" in late["message"]
    assert "Release week" not in str(team.hub.audits)


async def test_an_answer_to_dates_that_changed_is_refused(team):
    row = await with_approver(team)
    longer = DAYS | {"end_date": "2026-12-16", "version": row["version"]}
    url = f"{API}/pto/{row['id']}"
    assert (await team.client.put(url, json=longer, headers=who("ana"))).status_code == 200
    assert (await decide(team, row, who("lee"))).json()["detail"]["code"] == "changed"


async def test_changed_dates_are_asked_again_and_a_note_is_not(team):
    row = await with_approver(team)
    await decide(team, row, who("lee"))
    url, ana = f"{API}/pto/{row['id']}", who("ana")
    noted = await team.client.put(url, json=DAYS | {"note": "x"}, headers=ana)
    assert (noted.json()["state"], noted.json()["decided_by"]) == ("approved", "u-lee")
    moved = await team.client.put(url, json=DAYS | {"end_date": "2026-12-14"}, headers=ana)
    assert (moved.json()["state"], moved.json()["decided_by"]) == ("requested", None)
    assert await seen(team, who("vic")) == []
    no = await decide(team, moved.json(), who("lee"), approve=False, reason="Release week")
    assert no.json()["reason"] == "Release week"
    # rejected days don't block new ones, and asking again clears the reason
    other = await ask(team, start_date="2026-12-11", end_date="2026-12-11")
    clash = await team.client.put(url, json=DAYS, headers=ana)
    assert clash.json()["detail"]["code"] == "pto_overlap"
    assert (await team.client.delete(f"{API}/pto/{other['id']}", headers=ana)).status_code == 204
    again = (await team.client.put(url, json=DAYS, headers=ana)).json()
    assert (again["state"], again["reason"]) == ("requested", "")


async def test_the_approver_sees_on_call_and_who_is_away_on_today(team):
    bo = await person(team, "Bo")
    team.hub.join("Bo")
    await join(team, bo, "u-bo")
    his = await ask(team, "bo", start_date="2026-12-11", end_date="2026-12-11")
    assert (await decide(team, his, who("ada", "admin"))).status_code == 200
    row = await with_approver(team)
    [before] = await attention(team, who("lee"))
    assert before["severity"] == "info"
    span = {"starts_at": "2026-12-09T09:00:00Z", "ends_at": "2026-12-16T09:00:00Z"}
    await shifts(team, person_ids=[row["person_id"]], **span)
    [item] = await attention(team, who("lee"))
    assert (item["severity"], item["title"]) == ("warning", "Ana asks for 2 days")
    assert item["detail"] == "Thu 10 and Fri 11 Dec. On call then: primary. Also away: Bo"
    assert item["link"] == f"#/calendar/people/{row['id']}"
    [full] = [r for r in await seen(team, who("lee")) if r["id"] == row["id"]]
    assert (full["on_call"], full["also_away"]) == (["primary"], ["Bo"])
    # covered by someone else for those days: no longer on call
    [shift] = (await team.client.get(f"{API}/oncall")).json()
    cover = {"starts_at": "2026-12-09T10:00:00Z", "ends_at": "2026-12-12T10:00:00Z"}
    await shifts(team, person_ids=[bo], override_of=shift["id"], **cover)
    assert (await attention(team, who("lee")))[0]["severity"] == "info"
    for other in (who("ada", "admin"), who("vic"), who("ana"), who("lee", None)):
        assert await attention(team, other) == []  # Lee is set, so it is not an admin's to do
    team.hub.away = {"u-lee"}  # gone a while, perhaps for good: the admins hear of it too
    assert len(await attention(team, who("ada", "admin"))) == 1
    assert len(await attention(team, who("lee"))) == 1
    team.hub.away, team.hub.roles["u-lee"] = set(), None  # Lee can't open Calendar any more
    assert len(await attention(team, who("ada", "admin"))) == 1


async def test_the_person_hears_the_answer_on_today_without_the_reason(team):
    row = await with_approver(team)
    await decide(team, row, who("lee"), approve=False, reason="Release week")
    [item] = await attention(team, who("ana"))
    assert item["title"] == "u-lee rejected your 2 days off"
    assert "Release week" not in str(item) and "sick" not in str(item)
    assert await attention(team, who("lee")) == []


async def test_a_waiting_request_is_not_a_day_off_for_the_rota(team):
    row = await ask(team, start_date="2026-12-01", end_date="2026-12-03")
    span = {"starts_at": "2026-12-01T00:00:00Z", "ends_at": "2026-12-08T00:00:00Z"}
    await shifts(team, person_ids=[row["person_id"]], **span)
    assert (await team.client.get("/internal/oncall")).json()["primary"]["name"] == "Ana"
    await decide(team, row, who("ada", "admin"))
    assert (await team.client.get("/internal/oncall")).json()["primary"] is None


async def test_what_an_admin_may_set(team):
    row = await ask(team)
    ana = f"{API}/people/{row['person_id']}/time-off"
    bo = await person(team, "Bo")
    code = lambda r: r.json()["detail"]["code"]
    put = lambda url, body, **kw: team.client.put(url, json=body, **kw)
    assert (await put(ana, {}, headers=who("ana", "operator"))).status_code == 403
    own = {"account_id": "u-ana", "approver_id": "u-ana"}
    assert code(await put(ana, own)) == "own_approver"
    team.hub.join("Out", None)
    out = {"account_id": "u-ana", "approver_id": "u-out"}
    assert code(await put(ana, out)) == "approver_no_access"
    url = f"{API}/people/{bo}/time-off"
    assert code(await put(url, {"account_id": "u-ana"})) == "account_taken"
    assert code(await put(url, {"account_id": "u-nobody"})) == "unknown_owner"
    first = (await put(url, {"pto_days": 5})).json()
    stale = {"pto_days": 6, "version": "old"}
    assert code(await put(url, stale)) == "changed" and first["pto_days"] == 5


async def test_removing_a_person_with_days(team):
    row = await ask(team)
    url = f"{API}/people/{row['person_id']}"
    op = who("vic", "operator")
    assert (await team.client.delete(url, headers=op)).status_code == 403
    assert (await team.client.delete(url)).json()["detail"]["code"] == "in_use"
    team.hub.team = [a for a in team.hub.team if a["id"] != "u-ana"]
    assert (await team.client.delete(url)).status_code == 204
    assert await seen(team, who("ada", "admin")) == []


# ---- whose record


async def old_me(cal, name="Old Me", email=""):
    """A record as the app kept it before accounts: marked Me, with days off."""
    made = await person(cal, name, email=email)
    async with cal.app.state.engine.begin() as conn:
        await conn.execute(text("UPDATE calendar_people SET is_me = 1 WHERE id = :i"), {"i": made})
        await conn.execute(
            text(
                "INSERT INTO calendar_pto (id, person_id, kind, start_date, end_date, note, "
                "added_at) VALUES ('old', :i, 'sick', '2026-11-02', '2026-11-03', 'SECRET', "
                "'2026-11-01 10:00:00')"
            ),
            {"i": made},
        )
    return made


async def test_the_old_me_belongs_to_the_only_account(cal):
    made = await old_me(cal)
    [row] = await seen(cal, who("ada", "admin"))
    assert (row["mine"], row["note"], row["state"]) == (True, "SECRET", "approved")
    assert (await cal.client.get(f"{API}/people")).json()[0]["id"] == made


async def test_the_old_me_is_nobodys_once_there_are_more_accounts(team):
    made = await old_me(team)
    [away] = await seen(team, who("ana"))
    assert set(away) == AWAY
    # still nobody's when only one account is left later
    team.hub.team = [a for a in team.hub.team if a["id"] == "u-ana"]
    [away] = await seen(team, who("ana"))
    assert set(away) == AWAY
    await join(team, made, "u-ana")
    assert (await seen(team, who("ana")))[0]["mine"] is True


async def test_the_old_me_waits_while_the_hub_cannot_say_who_there_is(cal):
    await old_me(cal)
    cal.hub.team_down = True
    [row] = await seen(cal, who("ada", "admin"))
    assert row["mine"] is False
    cal.hub.team_down = False
    [row] = await seen(cal, who("ada", "admin"))
    assert row["mine"] is True


async def test_a_typed_name_or_mail_never_gives_a_record_away(team):
    made = await person(team, "Ana P", email="vic@example.test")
    headers = who("vic", "operator", email="vic@example.test")
    [row] = (await team.client.get(f"{API}/people", headers=headers)).json()
    assert row["is_me"] is False
    # and a record that is Ana's keeps the name her approver reads
    await join(team, made, "u-ana")
    url, body = f"{API}/people/{made}", {"name": "Ana P", "email": "vic@example.test"}
    for more in ({"name": "Bob"}, {"email": "x@example.test"}):
        assert (await team.client.put(url, json=body | more, headers=headers)).status_code == 403
    phone = await team.client.put(url, json=body | {"phone": "1"}, headers=headers)
    assert phone.status_code == 200
    renamed = await team.client.put(url, json=body | {"name": "A"}, headers=who("ana", "operator"))
    assert renamed.json()["name"] == "A"


async def test_a_name_in_the_list_is_not_taken_over(team):
    made = await person(team, "Ana")
    refused = await ask(team, status=409)
    assert refused["detail"]["code"] == "name_taken" and "admin" in refused["detail"]["message"]
    await join(team, made, "u-vic")  # another person's: the new record gets its own name
    await ask(team)
    names = {p["name"] for p in (await team.client.get(f"{API}/people")).json()}
    assert names == {"Ana", "Ana 2"}


# ---- the assistant


async def test_the_assistant_plans_only_the_persons_own_days(team):
    row = await with_approver(team)
    as_ana, as_lee = machine("assistant", "u-ana", "viewer"), machine("assistant", "u-lee", "admin")
    new = {"kind": "vacation", "start_date": "2026-12-21", "end_date": "2026-12-22"}
    plan = await team.client.post(f"{API}/pto/plan", json=new, headers=as_ana)
    assert plan.status_code == 200, plan.text
    assert plan.json()["warnings"] == ["These days wait until Lee approves them."]
    assert (await team.client.post(f"{API}/pto/plan", json=new, headers=as_lee)).status_code == 200
    people = (await team.client.get(f"{API}/people")).json()
    assert [p["name"] for p in people] == ["Ana"]  # a plan saves nobody
    url = f"{API}/pto/{row['id']}/plan"
    assert (await team.client.post(url, json={"note": "x"}, headers=as_ana)).status_code == 200
    assert (await team.client.post(url, json={"note": "x"}, headers=as_lee)).status_code == 403
    vic = machine("assistant", "u-vic", "operator")
    assert (await team.client.post(url, json={"note": "x"}, headers=vic)).status_code == 404


async def test_the_assistant_waits_until_the_old_me_is_settled(cal):
    await old_me(cal)
    ada = machine("assistant", "u-ada", "admin")
    early = await cal.client.post(f"{API}/pto/plan", json=DAYS, headers=ada)
    assert early.json()["detail"]["code"] == "open_first"
    token = machine("token", "u-ada", "admin")
    early = await cal.client.post(f"{API}/pto", json=DAYS, headers=token)
    assert early.json()["detail"]["code"] == "open_first"
    await cal.client.get(f"{API}/people")
    plan = await cal.client.post(f"{API}/pto/plan", json=DAYS, headers=ada)
    assert plan.status_code == 200 and "warnings" not in plan.json()


# ---- old data


def test_old_days_off_become_approved_and_keep_everything(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with engine.begin() as conn:
        upgrade_chain(conn, CALENDAR_CHAIN, "c0006")
        for i, me in (("p1", 1), ("p2", 0)):
            conn.execute(
                text(
                    "INSERT INTO calendar_people (id, name, email, phone, pager, role, is_me, "
                    "added_at) VALUES (:i, :i, '', '', '', '', :me, '2026-11-01 10:00:00')"
                ),
                {"i": i, "me": me},
            )
        conn.execute(
            text(
                "INSERT INTO calendar_pto (id, person_id, kind, start_date, end_date, note, "
                "added_at) VALUES ('t1', 'p1', 'sick', '2026-12-01', '2026-12-02', 'n', "
                "'2026-11-01 10:00:00')"
            )
        )
        conn.execute(text("INSERT INTO calendar_settings (key, value) VALUES ('pto_days', '21')"))
        upgrade_chain(conn, CALENDAR_CHAIN)
        off = conn.execute(
            text("SELECT id, person_id, kind, note, state, reason, decided_by FROM calendar_pto")
        ).all()
        people = conn.execute(
            text(
                "SELECT id, is_me, account_id, pto_days, national_days FROM calendar_people "
                "ORDER BY id"
            )
        ).all()
    assert [tuple(r) for r in off] == [("t1", "p1", "sick", "n", "approved", "", None)]
    assert [tuple(p) for p in people] == [("p1", 1, None, 21, None), ("p2", 0, None, 21, None)]
