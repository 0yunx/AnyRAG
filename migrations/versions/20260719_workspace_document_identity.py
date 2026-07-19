"""Scope document identity and source paths by workspace.

Revision ID: 20260719_workspace_document_identity
Revises: 20260718_graph_indexing
"""

from collections.abc import Sequence

from alembic import op

revision: str = "20260719_workspace_document_identity"
down_revision: str | Sequence[str] | None = "20260718_graph_indexing"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NAMING = {
    "pk": "pk_%(table_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
}


def _drop_legacy_document_foreign_keys() -> None:
    with op.batch_alter_table(
        "ingestion_attempts", recreate="always", naming_convention=_NAMING
    ) as batch:
        batch.drop_constraint(
            "fk_ingestion_attempts_document_id_documents", type_="foreignkey"
        )
    with op.batch_alter_table(
        "document_generations", recreate="always", naming_convention=_NAMING
    ) as batch:
        batch.drop_constraint(
            "fk_document_generations_document_id_documents", type_="foreignkey"
        )


def _create_workspace_document_foreign_keys() -> None:
    for table, name in (
        ("ingestion_attempts", "fk_attempt_workspace_document"),
        ("document_generations", "fk_generation_workspace_document"),
    ):
        with op.batch_alter_table(
            table, recreate="always", naming_convention=_NAMING
        ) as batch:
            batch.create_foreign_key(
                name,
                "documents",
                ["workspace_id", "document_id"],
                ["workspace_id", "document_id"],
            )


def upgrade() -> None:
    _drop_legacy_document_foreign_keys()
    with op.batch_alter_table(
        "documents", recreate="always", naming_convention=_NAMING
    ) as batch:
        batch.drop_constraint("uq_documents_source_path", type_="unique")
        batch.drop_constraint("pk_documents", type_="primary")
        batch.create_primary_key("pk_documents", ["workspace_id", "document_id"])
        batch.create_unique_constraint(
            "uq_document_workspace_source", ["workspace_id", "source_path"]
        )
    _create_workspace_document_foreign_keys()


def downgrade() -> None:
    for table, name in (
        ("ingestion_attempts", "fk_attempt_workspace_document"),
        ("document_generations", "fk_generation_workspace_document"),
    ):
        with op.batch_alter_table(
            table, recreate="always", naming_convention=_NAMING
        ) as batch:
            batch.drop_constraint(name, type_="foreignkey")
    with op.batch_alter_table(
        "documents", recreate="always", naming_convention=_NAMING
    ) as batch:
        batch.drop_constraint("uq_document_workspace_source", type_="unique")
        batch.drop_constraint("pk_documents", type_="primary")
        batch.create_primary_key("pk_documents", ["document_id"])
        batch.create_unique_constraint("uq_documents_source_path", ["source_path"])
    for table in ("ingestion_attempts", "document_generations"):
        with op.batch_alter_table(
            table, recreate="always", naming_convention=_NAMING
        ) as batch:
            batch.create_foreign_key(
                f"fk_{table}_document_id_documents",
                "documents",
                ["document_id"],
                ["document_id"],
            )
