"""X47: the bell shows what a person's grants cover, read state is per person, and an email
channel sends only while the person who set it up may still use its account."""

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

from omnikrux.db import HUB_CHAIN
from omnikrux.hub.people.gate import SESSION_COOKIE
from omnikrux.security.identity import Grant
from tests.hub.test_notify import _bell, _channel
from tests.monitoring.fake_receivers import serve_fake_smtp

ISSUER = "https://idp.example"


def _person(hub, name, *grants):
    people = hub.app.state.people
    user = hub.run(people.sso_user(ISSUER, name, f"{name}@example.com", name, []))
    for grant in grants:
        hub.run(people.add_grant("user", user.id, grant))
    return user


def _as(hub, user):
    hub.cookies.set(SESSION_COOKIE, hub.run(hub.app.state.people.start_session(user.id, "sso")))


def _titles(hub) -> set[str]:
    return {n["title"] for n in _bell(hub)}


def _add(hub, app, title, **scope):
    return hub.run(hub.app.state.notices.add(app, title, None, None, "info", **scope))


def test_a_scoped_person_sees_only_the_notices_their_grant_covers(hub):
    _add(hub, "infra", "drift A", environment="env-a")
    _add(hub, "infra", "drift B", environment="env-b")
    _add(hub, "infra", "plain cloud")
    _add(hub, "kubernetes", "pod in dev", cluster="c1", namespace="dev")
    _add(hub, "kubernetes", "pod in prod", cluster="c1", namespace="prod")
    _add(hub, "calendar", "dentist")
    scoped = _person(hub, "scoped", Grant("viewer", "infra", environment="env-a"))
    whole = _person(hub, "whole", Grant("viewer", "infra"), Grant("viewer", "calendar"))
    none = _person(hub, "none", Grant("admin", "monitoring"))
    ns = _person(hub, "ns", Grant("operator", "kubernetes", cluster="c1", namespace="dev"))
    _as(hub, scoped)
    assert _titles(hub) == {"drift A", "plain cloud"}
    _as(hub, whole)
    assert _titles(hub) == {"drift A", "drift B", "plain cloud", "dentist"}
    _as(hub, none)
    assert _titles(hub) == set()
    _as(hub, ns)
    assert _titles(hub) == {"pod in dev"}


def test_a_scoped_person_cannot_read_or_dismiss_what_they_cannot_see(hub):
    hidden = _add(hub, "infra", "drift B", environment="env-b")
    scoped = _person(hub, "scoped", Grant("viewer", "infra", environment="env-a"))
    whole = _person(hub, "whole", Grant("viewer", "infra"))
    _as(hub, scoped)
    assert hub.post(f"/api/hub/notices/{hidden}/read").status_code == 204
    assert hub.delete(f"/api/hub/notices/{hidden}").status_code == 204  # no oracle
    assert hub.post("/api/hub/notices/read-all").status_code == 204
    _as(hub, whole)
    (notice,) = [n for n in _bell(hub) if n["id"] == hidden]
    assert notice["read"] is False


def test_read_and_dismissed_state_is_per_person(hub):
    for n in range(3):
        _add(hub, "calendar", f"n{n}")
    ana = _person(hub, "ana", Grant("viewer", "calendar"))
    bo = _person(hub, "bo", Grant("viewer", "calendar"))
    _as(hub, ana)
    assert hub.post("/api/hub/notices/read-all").status_code == 204
    assert all(n["read"] for n in _bell(hub))
    assert hub.post("/api/hub/notices/clear-read").status_code == 204
    assert _bell(hub) == []
    _as(hub, bo)
    assert len(_bell(hub)) == 3 and not any(n["read"] for n in _bell(hub))
    first = _bell(hub)[0]["id"]
    assert hub.delete(f"/api/hub/notices/{first}").status_code == 204
    _as(hub, ana)
    assert _bell(hub) == []  # still her own state
    hub.cookies.clear()


def test_paging_after_filtering_lists_every_visible_notice_once(hub, monkeypatch):
    from omnikrux.hub.notify import notices as module

    monkeypatch.setattr(module, "CHUNK", 7)
    monkeypatch.setattr(module, "PAGE", 10)
    for n in range(60):
        _add(hub, "infra", f"env {n}", environment="env-a" if n % 3 == 0 else "env-b")
    scoped = _person(hub, "scoped", Grant("viewer", "infra", environment="env-a"))
    _as(hub, scoped)
    page = _bell(hub)
    assert len(page) == 10
    seen = [n["id"] for n in page]
    # everything newer than the oldest of the first page comes back exactly as listed
    again = hub.get(f"/api/hub/notices?after={page[-1]['id']}").json()["notices"]
    assert [n["id"] for n in again] == seen[:-1]
    monkeypatch.setattr(module, "PAGE", 100)
    everything = _bell(hub)
    assert len(everything) == 20 and len({n["id"] for n in everything}) == 20
    assert all(int(n["title"].split()[1]) % 3 == 0 for n in everything)


def test_an_email_channel_stops_when_its_account_is_unshared(hub):
    ana = _person(hub, "ana", Grant("viewer", "email"))
    bob = _person(hub, "bob", Grant("admin", "omnikrux"))
    store = hub.app.state.accounts.store
    with hub.portal.wrap_async_context_manager(serve_fake_smtp()) as smtp:
        server = {
            "username": "user",
            "imap": {"host": "127.0.0.1", "port": 1, "security": "none"},
            "smtp": {"host": "127.0.0.1", "port": smtp.port, "security": "none"},
        }
        account = hub.run(
            store.upsert_password(
                "imap", "ana@example.com", ["mail.send"], "password", server, None, owner=ana.id
            )
        )

        def share(users):
            hub.run(
                store.set_people(account.id, shared_with=[{"kind": "user", "id": u} for u in users])
            )

        share([bob.id])
        _as(hub, bob)
        cid = _channel(
            hub, kind="email", name="Mail", settings={"account_id": account.id, "to": "me@x.com"}
        )
        first = hub.post(f"/api/hub/channels/{cid}/test").json()
        assert first["ok"] is True, first
        share([])
        answer = hub.post(f"/api/hub/channels/{cid}/test").json()
        assert answer["ok"] is False and "no longer shared" in answer["message"]
        assert len(smtp.messages) == 1
        [channel] = [c for c in hub.get("/api/hub/channels").json()["channels"] if c["id"] == cid]
        assert channel["last_ok"] is False and "Pick another account" in channel["last_message"]
        share([bob.id])
        assert hub.post(f"/api/hub/channels/{cid}/test").json()["ok"] is True
        assert len(smtp.messages) == 2


def test_the_migration_goes_up_and_down(tmp_path):
    url = f"sqlite:///{tmp_path / 'hub.db'}"
    config = Config()
    config.set_main_option("script_location", str(HUB_CHAIN))
    config.set_main_option("sqlalchemy.url", url)
    engine = create_engine(url)
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "h0008")
        conn.execute(
            text(
                "INSERT INTO hub_users (id, kind, issuer, subject, name, groups, totp_step, created_at)"
                " VALUES ('bg', 'break_glass', 'local', 'admin', 'admin', '[]', 0, '2026-01-01')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO hub_accounts (id, provider, address, name, state, needs, used_by,"
                " secret_enc, created_at, owner_id, shared_with) VALUES ('a1', 'imap', 'x@y.z', 'x',"
                " 'ok', '[]', '[]', x'00', '2026-01-01', 'u1', '[]'), ('a2', 'imap', 'w@y.z', 'x',"
                " 'ok', '[]', '[]', x'00', '2026-01-01', NULL, '[]')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO hub_channels (id, kind, name, settings, is_default) VALUES"
                " ('c1', 'email', 'one', '{\"account_id\": \"a1\"}', 0),"
                " ('c2', 'email', 'two', '{\"account_id\": \"a2\"}', 0),"
                " ('c3', 'slack', 'three', '{}', 0)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO hub_notices (id, app, title, level, created_at, read_at) VALUES"
                " (1, 'infra', 't', 'info', '2026-01-01', '2026-01-02')"
            )
        )
        command.upgrade(config, "h0009")
        made = dict(conn.execute(text("SELECT id, created_by FROM hub_channels")).all())
        assert {k: made[k] for k in ("c1", "c2", "c3")} == {"c1": "u1", "c2": "bg", "c3": None}
        columns = {c[1] for c in conn.execute(text("PRAGMA table_info(hub_notices)"))}
        assert {"cluster", "namespace", "environment"} <= columns and "read_at" not in columns
        conn.execute(text("INSERT INTO hub_notice_states (notice_id, person_id) VALUES (1, 'u1')"))
        command.downgrade(config, "h0008")
        tables = {r[0] for r in conn.execute(text("SELECT name FROM sqlite_master"))}
        assert "hub_notice_states" not in tables
        columns = {c[1] for c in conn.execute(text("PRAGMA table_info(hub_notices)"))}
        assert "read_at" in columns and "environment" not in columns
        columns = {c[1] for c in conn.execute(text("PRAGMA table_info(hub_channels)"))}
        assert "created_by" not in columns
        command.upgrade(config, "h0009")
    engine.dispose()


def test_the_hubs_own_notices_go_to_omnikrux_and_account_notices_to_their_people(hub):
    ana = _person(hub, "ana", Grant("viewer", "email"))
    _person(hub, "bo", Grant("viewer", "email"))
    kube = _person(hub, "kube", Grant("viewer", "kubernetes"))
    omni = _person(hub, "omni", Grant("viewer", "omnikrux"))
    store = hub.app.state.accounts.store
    account = hub.run(
        store.upsert_password("imap", "a@example.com", ["mail.send"], "pw", {}, None, owner=ana.id)
    )
    _add(hub, "hub", "Break-glass sign-in")
    _add(hub, "hub", "Sign-in expired", account_id=account.id)
    _as(hub, kube)
    assert _titles(hub) == set()
    _as(hub, omni)
    assert _titles(hub) == {"Break-glass sign-in"}  # the account's notice is not theirs
    _as(hub, ana)
    assert _titles(hub) == {"Sign-in expired"}
    _as(hub, _person(hub, "cal", Grant("viewer", "calendar")))
    assert _titles(hub) == set()
