from sqlalchemy import select

from omnikrux.hub.models import HubSetting


def test_the_hub_keeps_when_an_app_was_last_backed_up(hub):
    def noted():
        async def read():
            async with hub.app.state.sessionmaker() as session:
                query = select(HubSetting.key).where(HubSetting.key.like("last\\_%", escape="\\"))
                return list(await session.scalars(query))

        return hub.run(read())

    for action, outcome in (("backup", "failed"), ("restore_test", "succeeded")):
        entry = {"by": "email", "scope": "app", "actor": "command line", "action": action}
        entry |= {"app": "email", "kind": "Backup"}
        record = hub.internal("POST", "/internal/audit", app="email", json=entry).json()["id"]
        hub.internal(
            "POST", f"/internal/audit/{record}/finish", app="email", json={"outcome": outcome}
        )
    # A cluster record from an app that reads clusters says nothing about a backup.
    entry = {"by": "kubernetes", "scope": "cluster", "actor": "x", "action": "backup"}
    entry |= {"cluster_id": "", "kind": "Backup"}
    record = hub.internal("POST", "/internal/audit", app="kubernetes", json=entry).json()["id"]
    finished = hub.internal(
        "POST",
        f"/internal/audit/{record}/finish",
        app="kubernetes",
        json={"outcome": "succeeded"},
    )
    assert finished.json() == {"finished": True}
    assert noted() == ["last_restore_test:email"]
