"""X170: the assistant's Cloud plan steps. Each one writes nothing (no row, no audit record, no job),
runs the write route's own checks with the same role, and what the person applies is the write route.
Nothing prepared here ever applies, approves or cancels a plan in a cloud account."""

import pytest
from sqlalchemy import select

from omnikrux.infra.models import Base, Environment
from tests.infra.conftest import NOW, found, signed_in
from tests.infra.test_drift_decisions import SIZE, checked, listed, setup
from tests.infra.test_environments import new_env
from tests.infra.test_grade import _aws, _findings, aws

VIEWER = signed_in(("viewer", None))


async def snapshot(infra) -> list:
    """Every row of every table, and the audit records the hub holds."""
    out = [list(infra.hub.audit)]
    async with infra.app.state.sessionmaker() as session:
        for table in (t for t in Base.metadata.sorted_tables if t.name.startswith("infra_")):
            out.append([tuple(r) for r in (await session.execute(select(table))).all()])
    return out


async def planned(infra, path, body=None, headers=None):
    answer = await infra.client.post(f"/api/infra{path}", json=body or {}, headers=headers)
    return answer


async def test_a_refresh_is_prepared_then_applied_with_the_fake_cloud(infra):
    infra.readers["azure"].resources = [found("/vm/web-1")]
    before = await snapshot(infra)
    answer = await planned(infra, "/refresh/plan", {"account_id": "az1"})
    assert answer.status_code == 200, answer.text
    plan = answer.json()
    assert plan["kind"] == "cloud_refresh" and "Contoso" in plan["title"]
    assert plan["before"] == {"Contoso": "never read"}
    assert not infra.app.state.syncer.running  # nothing started
    assert await snapshot(infra) == before
    # the person's click: the write route
    assert (
        await infra.client.post("/api/infra/refresh", json={"account_id": "az1"})
    ).status_code == 202
    await infra.settle()
    again = (await planned(infra, "/refresh/plan", {})).json()
    assert again["before"]["Contoso"].startswith("read at ")


async def test_a_refresh_names_what_is_unknown_or_running(infra):
    assert (await planned(infra, "/refresh/plan", {"account_id": "gone"})).status_code == 404
    infra.app.state.syncer.running["az1"] = object()  # being read right now
    try:
        answer = (await planned(infra, "/refresh/plan", {})).json()
    finally:
        infra.app.state.syncer.running.clear()
    assert answer["blocked"] and "being read" in answer["blocked"][0]


async def test_a_drift_check_is_prepared_or_blocked_and_never_started(infra):
    before = await snapshot(infra)
    plan = (await planned(infra, "/drift/check/plan")).json()
    assert plan["kind"] == "cloud_drift_check" and plan["affects"]["writes_to_the_cloud"] is False
    assert not infra.app.state.drift_asked and await snapshot(infra) == before
    infra.app.state.drift_asked = "someone"
    try:
        assert "already running" in (await planned(infra, "/drift/check/plan")).json()["blocked"][0]
    finally:
        infra.app.state.drift_asked = None


async def test_accept_and_expect_are_prepared_and_put_back_is_refused(infra):
    t = await setup(infra)
    await checked(t, [SIZE])
    row = (await listed(t))["items"][0]
    path = f"/drift/decisions/{row['id']}/plan"
    before = await snapshot(infra)
    accept = (await planned(infra, path, {"choice": "accept"})).json()
    assert accept["kind"] == "cloud_drift_decision" and accept["apply"] == {
        "choice": "accept",
        "together": [],
    }
    expect = (await planned(infra, path, {"choice": "expect"})).json()
    assert expect["affects"]["changes_hidden"] == 1 and expect["apply"] == {"choice": "expect"}
    assert await snapshot(infra) == before
    for choice in ("put_back", "anything"):  # a change to the cloud is never prepared
        assert (await planned(infra, path, {"choice": choice})).status_code == 422
    assert (
        await planned(infra, "/drift/decisions/nope/plan", {"choice": "accept"})
    ).status_code == 404
    # the person applies: the write route decides it, and then nothing is left to prepare
    done = await infra.client.post(
        f"/api/infra/drift/decisions/{row['id']}", json=accept["apply"] | {}
    )
    assert done.status_code == 200, done.text
    assert (
        "decided already" in (await planned(infra, path, {"choice": "accept"})).json()["blocked"][0]
    )


async def test_a_decision_needs_the_operators_right(infra):
    t = await setup(infra)
    await checked(t, [SIZE])
    row = (await listed(t))["items"][0]
    path = f"/drift/decisions/{row['id']}/plan"
    for choice in ("accept", "expect"):
        denied = await planned(infra, path, {"choice": choice}, VIEWER)
        assert denied.status_code == 403, denied.text


async def test_a_finding_is_dismissed_and_reopened_by_plan_then_write(infra):
    await _aws(infra, [aws("db-open", "rds:db", {"PubliclyAccessible": True})])
    [finding] = await _findings(infra)
    dismiss = f"/grade/findings/{finding['id']}/dismiss/plan"
    before = await snapshot(infra)
    plan = (await planned(infra, dismiss, {"reason": " Behind a VPN "})).json()
    assert plan["kind"] == "cloud_finding_dismiss" and plan["after"]["reason"] == "Behind a VPN"
    assert plan["apply"] == {"reason": "Behind a VPN", "until": None}
    assert (
        "blocked" in (await planned(infra, f"/grade/findings/{finding['id']}/reopen/plan")).json()
    )
    assert (await planned(infra, dismiss, {"reason": ""})).status_code == 422
    assert (await planned(infra, dismiss, {"reason": "x", "more": 1})).status_code == 422
    assert await snapshot(infra) == before
    assert (await planned(infra, dismiss, {"reason": "x"}, VIEWER)).status_code == 403
    done = await infra.client.post(
        f"/api/infra/grade/findings/{finding['id']}/dismiss", json=plan["apply"]
    )
    assert done.status_code == 200, done.text
    assert "blocked" in (await planned(infra, dismiss, {"reason": "x"})).json()
    reopen = f"/grade/findings/{finding['id']}/reopen/plan"
    before = await snapshot(infra)
    assert (await planned(infra, reopen)).json()["kind"] == "cloud_finding_reopen"
    assert await snapshot(infra) == before
    assert (await planned(infra, reopen, headers=VIEWER)).status_code == 403


async def test_a_plan_is_prepared_for_an_environment_and_never_started(infra):
    await infra.synced()  # the account is known
    made = await new_env(infra.client)
    path = f"/environments/{made['id']}/plans/plan"
    before = await snapshot(infra)
    plan = (await planned(infra, path)).json()
    assert plan["kind"] == "cloud_plan_start" and plan["affects"]["applies_anything"] is False
    assert await snapshot(infra) == before and not infra.app.state.runs.busy
    infra.app.state.runs.busy.add(made["id"])
    try:
        assert "blocked" in (await planned(infra, path)).json()
    finally:
        infra.app.state.runs.busy.discard(made["id"])
    assert (await planned(infra, path, headers=VIEWER)).status_code == 403
    assert (await planned(infra, "/environments/nope/plans/plan")).status_code == 404
    async with infra.app.state.sessionmaker() as session:
        assert (await session.get(Environment, made["id"])) is not None


@pytest.mark.parametrize(
    "path",
    [
        "/refresh/plan",
        "/drift/check/plan",
        "/drift/decisions/x/plan",
        "/grade/findings/x/dismiss/plan",
        "/grade/findings/x/reopen/plan",
        "/environments/x/plans/plan",
    ],
)
async def test_every_step_is_for_a_person_who_may_write(infra, path):
    answer = await planned(infra, path, {"choice": "accept", "reason": "x"}, VIEWER)
    assert answer.status_code == 403, (path, answer.text)


async def test_accepting_a_drift_says_it_is_committed_to_a_linked_repo(infra):
    from datetime import datetime

    from omnikrux.infra.models import Repo
    from omnikrux.infra.places import accounts_in

    t = await setup(infra)
    await checked(t, [SIZE])
    row = (await listed(t))["items"][0]
    path = f"/drift/decisions/{row['id']}/plan"
    said = "linked repo"
    plain = (await planned(infra, path, {"choice": "accept"})).json()
    assert not any(said in w for w in plain["warnings"])
    async with infra.app.state.sessionmaker() as session:
        account = min(accounts_in(await session.get(Environment, t.id)))
        session.add(Repo(account_id=account, url="https://git.example/x.git", branch="main",
                         folder="", connected_at=datetime(2026, 1, 1)))  # fmt: skip
        await session.commit()
    linked = (await planned(infra, path, {"choice": "accept"})).json()
    assert any(said in w for w in linked["warnings"])


async def test_a_finding_past_its_day_can_be_planned_for_dismissal_again(infra):
    from datetime import timedelta

    await _aws(infra, [aws("db-open", "rds:db", {"PubliclyAccessible": True})])
    [finding] = await _findings(infra)
    first = await infra.client.post(
        f"/api/infra/grade/findings/{finding['id']}/dismiss",
        json={"reason": "Later", "until": "2026-12-09"},
    )
    assert first.status_code == 200
    infra.app.state.clock = lambda: NOW + timedelta(days=5)  # past the day, shown as open
    plan = (
        await planned(infra, f"/grade/findings/{finding['id']}/dismiss/plan", {"reason": "x"})
    ).json()
    assert plan["kind"] == "cloud_finding_dismiss"
