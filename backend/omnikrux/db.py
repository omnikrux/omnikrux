from pathlib import Path

from alembic import command, context
from alembic.config import Config
from sqlalchemy import create_engine, inspect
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
_VERSION_TABLES = {
    HUB_CHAIN: "alembic_version_hub",
    MONITORING_CHAIN: "alembic_version_monitoring",
    EMAIL_CHAIN: "alembic_version_email",
    CALENDAR_CHAIN: "alembic_version_calendar",
}


class Base(DeclarativeBase):
    pass


def make_engine(url: str) -> AsyncEngine:
    return create_async_engine(url)


def make_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


def upgrade_chain(connection: Connection, chain: Path, revision: str = "head") -> None:
    config = Config()
    config.set_main_option("script_location", str(chain))
    config.attributes["connection"] = connection
    command.upgrade(config, revision)


def run_chain() -> None:
    """A chain's env.py body: run its migrations on the connection `upgrade_chain` passed, or
    for the developer CLI on `-x url=sqlite:///x.db` (sync driver URL)."""
    from omnikrux.db import Base  # the metadata the env.py imported its models into

    chain = Path(context.config.get_main_option("script_location") or "").resolve()
    options = {
        "target_metadata": Base.metadata,
        "version_table": _VERSION_TABLES.get(chain, "alembic_version"),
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
        if MIGRATIONS_DIR not in chains and await conn.run_sync(_is_single_image_db):
            raise RuntimeError(
                "This data folder holds a database from the single OmniKrux image. Move it to "
                "the new images first: docker compose --profile migrate run --rm migrate"
            )
        for chain in chains:
            await conn.run_sync(upgrade_chain, chain)
