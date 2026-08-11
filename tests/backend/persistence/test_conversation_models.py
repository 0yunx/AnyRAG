"""Conversation model table creation and constraint tests.

These tests use the explicit Alembic migration (never ``create_all``) so they
exercise the real schema that production applies. Cascade behavior is verified
in the repository tests because SQLite does not enforce foreign keys unless the
``PRAGMA foreign_keys`` is enabled per-connection.
"""

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect


def _migrated_engine(tmp_path: Path):
    database_url = f"sqlite:///{tmp_path / "conversations.sqlite3"}"
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", database_url)
    command.upgrade(config, "head")
    return create_engine(database_url)


def test_conversation_sessions_table_columns(tmp_path: Path) -> None:
    engine = _migrated_engine(tmp_path)
    inspector = inspect(engine)
    columns = {col["name"]: col for col in inspector.get_columns("conversation_sessions")}
    assert "session_id" in columns
    assert "workspace_id" in columns
    assert "title" in columns
    assert "created_at" in columns
    assert "updated_at" in columns
    pk = inspector.get_pk_constraint("conversation_sessions")
    assert pk["constrained_columns"] == ["session_id"]


def test_conversation_turns_table_columns_and_constraints(tmp_path: Path) -> None:
    engine = _migrated_engine(tmp_path)
    inspector = inspect(engine)
    columns = {col["name"]: col for col in inspector.get_columns("conversation_turns")}
    for expected in (
        "turn_id",
        "session_id",
        "turn_no",
        "question",
        "mode",
        "retrieval_mode",
        "top_k",
        "status",
        "answer",
        "sources_json",
        "error",
        "request_id",
        "created_at",
    ):
        assert expected in columns, f"missing column {expected}"

    pk = inspector.get_pk_constraint("conversation_turns")
    assert pk["constrained_columns"] == ["turn_id"]

    uniques = inspector.get_unique_constraints("conversation_turns")
    assert any(
        sorted(con["column_names"]) == ["session_id", "turn_no"]
        and con["name"] == "uq_conversation_turn_no"
        for con in uniques
    ), f"unique constraint uq_conversation_turn_no missing: {uniques}"

    fks = inspector.get_foreign_keys("conversation_turns")
    assert any(
        fk["referred_table"] == "conversation_sessions"
        and fk["constrained_columns"] == ["session_id"]
        and fk["name"] == "fk_conversation_turn_session"
        for fk in fks
    ), f"FK fk_conversation_turn_session missing: {fks}"


def test_indexes_exist(tmp_path: Path) -> None:
    engine = _migrated_engine(tmp_path)
    inspector = inspect(engine)
    session_indexes = {idx["name"] for idx in inspector.get_indexes("conversation_sessions")}
    assert "ix_conversation_sessions_workspace_updated" in session_indexes
    turn_indexes = {idx["name"] for idx in inspector.get_indexes("conversation_turns")}
    assert "ix_conversation_turns_session_turn" in turn_indexes
