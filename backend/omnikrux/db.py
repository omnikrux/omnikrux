from pathlib import Path

from alembic import command, context
from alembic.config import Config
from sqlalchemy import create_engine, event, inspect
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

# The single-image chain, frozen: only migrate-from-single runs it (see its README).
MIGRATIONS_DIR = Path(__file__).parent / "migrations"
# Each database's own chain, with its own version table so one database can hold several
# (all apps in one process, as the tests run them).
HUB_CHAIN = Path(__file__).parent / "hub" / "migrations"
MONITORING_CHAIN = Path(__file__).parent / "monitoring" / "migrations"
EMAIL_CHAIN = Path(__file__).parent / "email" / "migrations"
CALENDAR_CHAIN = Path(__file__).parent / "calendar" / "migrations"
INFRA_CHAIN = Path(__file__).parent / "infra" / "migrations"
COMPLIANCE_CHAIN = Path(__file__).parent / "compliance" / "migrations"
SECOPS_CHAIN = Path(__file__).parent / "secops" / "migrations"
ASSISTANT_CHAIN = Path(__file__).parent / "assistant" / "migrations"
_VERSION_TABLES = {
    HUB_CHAIN: "alembic_version_hub",
    MONITORING_CHAIN: "alembic_version_monitoring",
    EMAIL_CHAIN: "alembic_version_email",
    CALENDAR_CHAIN: "alembic_version_calendar",
    INFRA_CHAIN: "alembic_version_infra",
    COMPLIANCE_CHAIN: "alembic_version_compliance",
    SECOPS_CHAIN: "alembic_version_secops",
    ASSISTANT_CHAIN: "alembic_version_assistant",
}


class Base(DeclarativeBase):
    pass


def make_engine(url: str) -> AsyncEngine:
    if not url.startswith("sqlite"):
        # hide_parameters: a database error must not write saved values to the log.
        return create_async_engine(url, hide_parameters=True)
    # A 30 s busy wait (sqlite3's own `timeout`) and WAL let readers and one writer overlap
    # instead of answering "database is locked".
    engine = create_async_engine(url, connect_args={"timeout": 30}, hide_parameters=True)

    @event.listens_for(engine.sync_engine, "connect")
    def _wal(dbapi_connection, _record) -> None:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA synchronous=NORMAL")
        finally:
            cursor.close()

    return engine


def make_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


def upgrade_chain(connection: Connection, chain: Path, revision: str = "head") -> None:
    config = Config()
    config.set_main_option("script_location", str(chain))
    config.attributes["connection"] = connection
    command.upgrade(config, revision)


def upgrade_file(path: Path, chain: Path) -> None:
    """Bring the SQLite database file at `path` to the head of `chain`."""
    engine = create_engine(f"sqlite:///{path}", hide_parameters=True)
    try:
        with engine.begin() as connection:
            # sqlite3 only opens one before INSERT/UPDATE/DELETE: a CREATE TABLE would be kept
            connection.exec_driver_sql("BEGIN")
            upgrade_chain(connection, chain)
    finally:
        engine.dispose()


def run_chain() -> None:
    """A chain's env.py body: run its migrations on the connection `upgrade_chain` passed, or
    for the developer CLI on `-x url=sqlite:///x.db` (sync driver URL)."""
    from omnikrux.db import Base  # the metadata the env.py imported its models into

    chain = Path(context.config.get_main_option("script_location") or "").resolve()
    tables = {path.resolve(): table for path, table in _VERSION_TABLES.items()}
    options = {
        "target_metadata": Base.metadata,
        "version_table": tables.get(chain, "alembic_version"),
    }
    connection = context.config.attributes.get("connection")
    if connection is not None:
        context.configure(connection=connection, **options)
        with context.begin_transaction():
            context.run_migrations()
        return
    url = context.get_x_argument(as_dictionary=True).get("url")
    if not url:
        raise RuntimeError("Pass a sync database URL with -x url=... when running alembic directly")
    with create_engine(url).connect() as conn:
        context.configure(connection=conn, **options)
        with context.begin_transaction():
            context.run_migrations()


def _is_single_image_db(connection: Connection) -> bool:
    """The single image's database: the old chain's version table and none of the new ones."""
    tables = set(inspect(connection).get_table_names())
    return "alembic_version" in tables and not tables & set(_VERSION_TABLES.values())


async def init_db(
    engine: AsyncEngine, chains: tuple[Path, ...] = (HUB_CHAIN, MONITORING_CHAIN, CALENDAR_CHAIN)
) -> None:
    """Bring the database to the head of each chain (default: every chain, all apps in one)."""
    url = engine.url
    if url.get_backend_name() == "sqlite" and url.database and url.database != ":memory:":
        Path(url.database).parent.mkdir(parents=True, exist_ok=True)
    async with engine.begin() as conn:
        if url.get_backend_name() == "sqlite":
            await conn.exec_driver_sql("BEGIN")  # as upgrade_file: all of a step or none
        if MIGRATIONS_DIR not in chains and await conn.run_sync(_is_single_image_db):
            raise RuntimeError(
                "This data folder holds a database from the single OmniKrux image. Move it to "
                "the new images first: docker compose --profile migrate run --rm migrate"
            )
        for chain in chains:
            await conn.run_sync(upgrade_chain, chain)
