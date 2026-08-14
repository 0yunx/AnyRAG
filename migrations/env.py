"""Alembic environment for portable SQLite and PostgreSQL metadata migrations.

The target database URL is resolved in priority order:
1. an explicit ``sqlalchemy.url`` already set on the Alembic config (tests do
   this to redirect migrations at a temporary SQLite file);
2. the ``SQLITE_DATABASE_URL`` environment variable (loaded by
   ``backend.composition`` the same way the application does);
3. a local SQLite default so offline SQL generation keeps working.

Async PostgreSQL driver prefixes (``postgresql+psycopg_async``) are normalized
back to the synchronous ``postgresql+psycopg`` driver because Alembic applies
migrations through a synchronous SQLAlchemy connection.
"""

from __future__ import annotations

import os
from logging.config import fileConfig
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT / "src"))

from alembic import context  # noqa: E402
from sqlalchemy import engine_from_config, pool  # noqa: E402

from backend.persistence.models import Base  # noqa: E402
from backend.persistence import conversation_models  # noqa: E402,F401

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _resolve_database_url(existing: str | None) -> str:
    """Resolve the migration URL, preferring an explicit value, then the environment.

    Callers that already set ``sqlalchemy.url`` on the Alembic config (for example
    tests pointing at a temporary SQLite file) take precedence over the
    environment so they are not silently redirected to the production URL.
    """
    url = existing or os.environ.get("SQLITE_DATABASE_URL")
    if not url:
        url = "sqlite:///data/anyrag.sqlite3"
    if url.startswith("postgresql+psycopg_async://"):
        return "postgresql+psycopg://" + url.split("://", 1)[1]
    return url


config.set_main_option(
    "sqlalchemy.url",
    _resolve_database_url(config.get_main_option("sqlalchemy.url")),
)


def run_migrations_offline() -> None:
    """Generate SQL without connecting, for deployment tooling."""
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Apply the selected revision; application repositories never mutate schema."""
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()