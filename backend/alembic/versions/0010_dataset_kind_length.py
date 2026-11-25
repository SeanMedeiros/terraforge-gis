"""datasets.kind widened to 32 characters (geomodel_uncertainty)

Revision ID: 0010
Revises: 0009
"""

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("datasets", "kind", type_=sa.String(32), existing_nullable=False)


def downgrade() -> None:
    op.execute("DELETE FROM datasets WHERE length(kind) > 16")
    op.alter_column("datasets", "kind", type_=sa.String(16), existing_nullable=False)
