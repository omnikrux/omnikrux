import sqlalchemy as sa

from omnikrux.calendar.migrations.versions import c0004_board_columns_freeze_kinds as c0004

URL = "/api/calendar/columns"


async def names(cal) -> list[str]:
    return [c["name"] for c in (await cal.client.get(URL)).json()]


async def task(cal, column=None, title="T") -> dict:
    body = {"title": title, **({"column": column} if column else {})}
    return (await cal.client.post("/api/calendar/tasks", json=body)).json()


async def test_seeded_with_the_four_old_columns(cal):
    got = (await cal.client.get(URL)).json()
    assert [c["key"] for c in got] == ["todo", "doing", "waiting", "done"]
    assert (await task(cal))["column"] == "todo"


async def test_rename_add_reorder_and_remove_with_move(cal):
    t = await task(cal, "waiting")
    cols = (await cal.client.get(URL)).json()
    keep = {c["key"]: c for c in cols}
    body = {
        "columns": [
            keep["todo"],
            {"key": "doing", "name": "In progress"},
            {"key": None, "name": "Review"},
            keep["done"],
        ],
        "move": {"waiting": "doing"},
    }
    answer = await cal.client.put(URL, json=body)
    assert answer.status_code == 200, answer.text
    assert await names(cal) == ["To do", "In progress", "Review", "Done"]
    moved = (await cal.client.get("/api/calendar/tasks")).json()["tasks"]
    assert [x["column"] for x in moved if x["id"] == t["id"]] == ["doing"]


async def test_removing_a_column_with_tasks_needs_a_target(cal):
    await task(cal, "waiting")
    cols = [c for c in (await cal.client.get(URL)).json() if c["key"] != "waiting"]
    answer = await cal.client.put(URL, json={"columns": cols})
    assert answer.status_code == 422
    assert "waiting" in [c["key"] for c in (await cal.client.get(URL)).json()]


async def test_bad_boards_refused_and_unknown_column_refused(cal):
    assert (await cal.client.put(URL, json={"columns": []})).status_code == 422
    dup = {"columns": [{"name": "A"}, {"name": "a"}]}
    assert (await cal.client.put(URL, json=dup)).status_code == 422
    stray = {"columns": [{"key": "nope", "name": "A"}]}
    assert (await cal.client.put(URL, json=stray)).status_code == 422
    assert (
        await cal.client.post("/api/calendar/tasks", json={"title": "x", "column": "later"})
    ).status_code == 422


async def test_last_column_counts_as_done(cal):
    cols = (await cal.client.get(URL)).json()
    reordered = [c for c in cols if c["key"] != "done"] + [{"key": None, "name": "Shipped"}]
    new = (await cal.client.put(URL, json={"columns": reordered, "move": {"done": "todo"}})).json()
    t = await task(cal, new[-1]["key"])
    old = (await cal.client.get("/api/calendar/tasks?done=older")).json()
    assert old["tasks"] == [] and t["column"] == new[-1]["key"]


def test_migration_seeds_columns_and_renames_freeze():
    engine = sa.create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(sa.text("CREATE TABLE calendar_windows (id VARCHAR, kind VARCHAR)"))
        conn.execute(
            sa.text("INSERT INTO calendar_windows VALUES ('a','freeze'), ('b','maintenance')")
        )
        from alembic.migration import MigrationContext
        from alembic.operations import Operations

        with Operations.context(MigrationContext.configure(conn)):
            c0004.upgrade()
            c0004.upgrade()  # running again changes nothing
        assert conn.execute(
            sa.text("SELECT key FROM calendar_columns ORDER BY position")
        ).scalars().all() == ["todo", "doing", "waiting", "done"]
        kinds = (
            conn.execute(sa.text("SELECT kind FROM calendar_windows ORDER BY id")).scalars().all()
        )
        assert kinds == ["code_freeze", "maintenance"]
