"""processing_runs.submitted_by: account that submitted a run (provenance)

Revision ID: 0007
Revises: 0006
"""

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # IF NOT EXISTS: development databases may already carry the column from a pre-release 0006.
    op.execute("ALTER TABLE processing_runs ADD COLUMN IF NOT EXISTS submitted_by VARCHAR(320)")


def downgrade() -> None:
    op.execute("ALTER TABLE processing_runs DROP COLUMN IF EXISTS submitted_by")
