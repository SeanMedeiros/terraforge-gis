"""geological cross-sections

Revision ID: 0005
Revises: 0004
"""
from alembic import op
import sqlalchemy as sa
from geoalchemy2 import Geometry
from sqlalchemy.dialects import postgresql

revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'sections',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('project_id', sa.UUID(), nullable=False),
        sa.Column('name', sa.String(length=255), nullable=False),
        sa.Column('crs_wkt', sa.Text(), nullable=False),
        sa.Column('crs_epsg', sa.Integer(), nullable=True),
        sa.Column('crs_name', sa.String(length=255), nullable=False),
        sa.Column('line', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('line_wgs84', Geometry(geometry_type='LINESTRING', srid=4326, spatial_index=False), nullable=True),
        sa.Column('width', sa.Float(), nullable=False),
        sa.Column('settings', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('display', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('interpretation', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('interpretation_version', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_sections_project_id'), 'sections', ['project_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_sections_project_id'), table_name='sections')
    op.drop_table('sections')
