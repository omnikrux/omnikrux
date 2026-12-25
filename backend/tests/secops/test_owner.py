"""X158: a finding's owner is a person picked by id, with an optional due date."""

from datetime import timedelta

import pytest

from tests.secops.conftest import connect
from tests.secops.test_numbers import DOCKER, findings


@pytest.fixture
def stand_in_checks():
    """Overrides conftest's stand-ins: this file runs `secops.rules` as shipped."""


async def test_an_owner_is_a_person_by_id_with_a_due_date(sec, app_for):
    sec.platform.files = {"acme/web": {"Dockerfile": DOCKER}}
    admin = await app_for("admin")
    await connect(admin)
    root = next(f for f in await findings(admin) if f["check"] == "docker.runs-as-root")
    url = f"/api/secops/findings/{root['id']}"
    operator = await app_for("operator", "u-olga")
    due = (sec.state.clock() + timedelta(days=9)).date().isoformat()
    got = await operator.patch(url, json={"owner_id": "u-bob", "due": due})
    assert got.status_code == 200, got.text
    assert (got.json()["owner"], got.json()["owner_id"], got.json()["due"]) == (
        "Bob Builder",
        "u-bob",
        due,
    )
    wrong = await operator.patch(url, json={"owner_id": "u-nobody"})
    assert wrong.status_code == 422 and wrong.json()["detail"]["code"] == "unknown_owner"
    late = await operator.patch(url, json={"due": "2000-01-01"})
    assert late.status_code == 422
    kept = await operator.patch(url, json={"due": None})  # only the due date changes
    assert kept.json()["owner_id"] == "u-bob" and kept.json()["due"] is None
    cleared = await operator.patch(url, json={"owner_id": None})
    assert cleared.json()["owner"] is None and cleared.json()["owner_id"] is None
    # The record of the removal keeps who had it.
    record = sec.hub.audit[-1]
    assert (record["action"], record["details"]["was"], record["details"]["owner"]) == (
        "secops_owner_set",
        "Bob Builder",
        None,
    )
    viewer = await app_for("viewer", "u-vic")
    assert (await viewer.patch(url, json={"owner_id": "u-bob"})).status_code == 403
