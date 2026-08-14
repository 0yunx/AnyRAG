"""Dialect normalization for SQLite and PostgreSQL SQLAlchemy URLs.

These are pure-function tests: they never connect to a database, so they run on
every CI worker regardless of whether PostgreSQL is available.
"""

from backend.persistence.graph_repository import async_database_url


def test_sqlite_sync_url_is_upgraded_to_aiosqlite() -> None:
    assert async_database_url("sqlite:///data/anyrag.sqlite3") == (
        "sqlite+aiosqlite:///data/anyrag.sqlite3"
    )


def test_sqlite_async_url_is_returned_unchanged() -> None:
    url = "sqlite+aiosqlite:///data/anyrag.sqlite3"
    assert async_database_url(url) == url


def test_postgresql_plain_url_is_upgraded_to_psycopg_async() -> None:
    url = "postgresql://anyrag:secret@127.0.0.1:5432/anyrag"
    assert async_database_url(url) == (
        "postgresql+psycopg_async://anyrag:secret@127.0.0.1:5432/anyrag"
    )


def test_postgresql_psycopg_url_is_upgraded_to_psycopg_async() -> None:
    url = "postgresql+psycopg://anyrag:secret@db.local:5432/anyrag"
    assert async_database_url(url) == (
        "postgresql+psycopg_async://anyrag:secret@db.local:5432/anyrag"
    )


def test_postgresql_async_url_is_returned_unchanged() -> None:
    url = "postgresql+psycopg_async://anyrag:secret@127.0.0.1:5432/anyrag"
    assert async_database_url(url) == url


def test_unknown_scheme_is_returned_unchanged() -> None:
    url = "mysql://user:pass@host/db"
    assert async_database_url(url) == url