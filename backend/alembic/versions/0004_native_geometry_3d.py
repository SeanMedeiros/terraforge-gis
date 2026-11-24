"""features.geom_native accepts 3D geometries (Z preserved)

Revision ID: 0004
Revises: 0003
"""
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE features ALTER COLUMN geom_native TYPE geometry USING geom_native")


def downgrade() -> None:
    op.execute("ALTER TABLE features ALTER COLUMN geom_native TYPE geometry(GEOMETRY) USING ST_Force2D(geom_native)")
