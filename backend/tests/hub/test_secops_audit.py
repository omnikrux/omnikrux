"""The audit feed for the Security app (S6a)."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import update

from omnikrux.audit.models import AuditRecord
from omnikrux.audit.store import AppAuditEntry

FEED = "/internal/secops/audit"


def _record(hub, name: str, finish: bool = True) -> int:
    audit = hub.app.state.audit
    entry = AppAuditEntry(
        actor="ana@example.com", app="secops", action="secops_connection_add", kind="Connection", name=name,
        details={"why": "test"},
    )  # fmt: skip
    record = hub.run(audit.begin_app(entry))
    if finish:
        hub.run(audit.finish(record, "succeeded", "Done."))
    return record


def test_the_feed_is_for_security_alone(hub):
    assert hub.internal("GET", FEED, app="compliance").status_code == 403
    assert hub.internal("GET", f"{FEED}?limit=1001", app="secops").status_code == 422


def test_the_feed_pages_oldest_first_and_waits_for_a_running_record(hub):
    start = hub.internal("GET", FEED, app="secops").json()["next_after"]
    first, second = _record(hub, "one"), _record(hub, "two")
    running = _record(hub, "three", finish=False)
    after = _record(hub, "four")
    page = hub.internal("GET", f"{FEED}?after={start}&limit=1", app="secops").json()
    assert [i["id"] for i in page["items"]] == [first] and page["next_after"] == first
    item = page["items"][0]
    assert set(item) == {"id", "at", "app", "actor", "action", "target", "outcome", "detail"}
    assert item["outcome"] == "succeeded" and item["target"]["name"] == "one"
    assert item["detail"]["message"] == "Done." and item["detail"]["details"] == {"why": "test"}
    assert "hash" not in str(page) and "diff" not in str(page)
    page = hub.internal("GET", f"{FEED}?after={first}", app="secops").json()
    assert [i["id"] for i in page["items"]] == [second] and page["next_after"] == second
    # a record running for over an hour lost its finish: it goes as it is
    long_ago = datetime.now(UTC) - timedelta(hours=2)

    async def age():
        async with hub.app.state.sessionmaker() as session:
            await session.execute(
                update(AuditRecord).where(AuditRecord.id == running).values(started_at=long_ago)
            )
            await session.commit()

    hub.run(age())
    page = hub.internal("GET", f"{FEED}?after={second}", app="secops").json()
    assert [i["id"] for i in page["items"]] == [running, after]
    assert page["items"][0]["outcome"] == "started"
