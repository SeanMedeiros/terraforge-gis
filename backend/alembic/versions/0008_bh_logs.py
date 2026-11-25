"""bh_logs: downhole log curves imported from LAS files

Revision ID: 0008
Revises: 0007
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "bh_logs",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("dataset_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("datasets.id", ondelete="CASCADE"), nullable=False),
        sa.Column("collar_id", sa.BigInteger(), sa.ForeignKey("bh_collars.id", ondelete="CASCADE"), nullable=False),
        sa.Column("log_set", sa.String(64), nullable=False),
        sa.Column("mnemonic", sa.String(64), nullable=False),
        sa.Column("unit", sa.String(64), nullable=False, server_default=""),
        sa.Column("description", sa.String(255), nullable=False, server_default=""),
        sa.Column("depth", postgresql.ARRAY(sa.Float()), nullable=False),
        sa.Column("value", postgresql.ARRAY(sa.Float()), nullable=False),
        sa.Column("source_file", sa.String(255), nullable=False),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("properties", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("collar_id", "log_set", "mnemonic", name="uq_bh_log_curve"),
        sa.CheckConstraint("cardinality(depth) = cardinality(value)", name="ck_bh_log_lengths"),
    )
    op.create_index("ix_bh_logs_dataset_id", "bh_logs", ["dataset_id"])
    op.create_index("ix_bh_logs_collar_id", "bh_logs", ["collar_id"])


def downgrade() -> None:
    op.drop_table("bh_logs")
