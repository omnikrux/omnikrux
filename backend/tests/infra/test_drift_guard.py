"""Check now while a round runs, and one bell notice per drift episode (no OpenTofu needed)."""

from omnikrux.infra import drift
from omnikrux.infra.models import History


async def test_a_second_check_now_while_a_round_runs_is_refused(infra):
    first = await infra.client.post("/api/infra/drift/check")
    assert first.status_code == 202
    second = await infra.client.post("/api/infra/drift/check")
    assert second.status_code == 409 and second.json()["detail"]["code"] == "check_running"


def test_a_drift_episode_tells_once_on_the_first_check_and_a_clean_row_ends_it():
    def row(n):
        return History(id="h", result="done", added=0, changed=n, removed=0, changes=[])

    state, told = None, []
    for n in (1, 1, 1, 0, 2):  # drift x3, clean (a check or a plan), drift again
        state, notice = drift.advance(state, row(n), "now")
        told.append(notice)
        state = state | {notice: True} if notice else state  # what check() stores
    assert told == ["noticed", None, None, None, "noticed"]
    assert state["status"] == "drifted"
