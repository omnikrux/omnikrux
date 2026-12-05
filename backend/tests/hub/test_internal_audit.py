"""POST /internal/audit: an app can't fill the hub's database with one record."""

import pytest

ENTRY = {
    "scope": "app",
    "actor": "a",
    "action": "delete",
    "kind": "message",
    "app": "email",
    "by": "email",
}


def post(hub, **extra):
    return hub.internal("POST", "/internal/audit", app="email", json=ENTRY | extra)


def test_a_normal_record_is_stored(hub):
    assert post(hub, details={"summary": ["Deleted."]}, diff="- a\n+ b").status_code == 200


@pytest.mark.parametrize(
    "extra",
    [
        {"diff": "x" * 200_001},
        {"details": {"blob": "x" * 20_001}},
        {"cluster_name": "x" * 201},
        {"provider": "x" * 201},
    ],
)
def test_an_oversized_record_is_refused(hub, extra):
    assert post(hub, **extra).status_code == 422


def test_the_hub_refuses_a_huge_body_before_reading_it(hub):
    answer = hub.internal("POST", "/internal/audit", app="email", content=b"x" * 6_000_000)
    assert answer.status_code == 413
