"""initial schema

Revision ID: 0001
Revises: 
Create Date: 2026-11-24 11:49:32.631308
"""
from alembic import op
import sqlalchemy as sa
import geoalchemy2
from geoalchemy2 import Geometry
from sqlalchemy.dialects import postgresql

revision = '0001'
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS postgis")
    op.create_table('projects',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('name', sa.String(length=255), nullable=False),
    sa.Column('description', sa.Text(), nullable=False),
    sa.Column('crs', sa.String(length=64), nullable=False),
    sa.Column('state', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('state_schema_version', sa.Integer(), nullable=False),
    sa.Column('autosave_state', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('autosave_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('metadata', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('processing_runs',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('project_id', sa.UUID(), nullable=True),
    sa.Column('operation', sa.String(length=128), nullable=False),
    sa.Column('operation_version', sa.String(length=32), nullable=False),
    sa.Column('software_version', sa.String(length=64), nullable=False),
    sa.Column('library_versions', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('parameters', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('input_dataset_ids', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('output_dataset_ids', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('progress', sa.Float(), nullable=False),
    sa.Column('message', sa.Text(), nullable=False),
    sa.Column('warnings', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('error', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_processing_runs_project_id'), 'processing_runs', ['project_id'], unique=False)
    op.create_table('datasets',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('project_id', sa.UUID(), nullable=False),
    sa.Column('name', sa.String(length=255), nullable=False),
    sa.Column('kind', sa.String(length=16), nullable=False),
    sa.Column('data_status', sa.String(length=16), nullable=False),
    sa.Column('source_filename', sa.String(length=512), nullable=True),
    sa.Column('source_format', sa.String(length=64), nullable=True),
    sa.Column('source_sha256', sa.String(length=64), nullable=True),
    sa.Column('source_layer', sa.String(length=255), nullable=True),
    sa.Column('source_path', sa.String(length=1024), nullable=True),
    sa.Column('storage_path', sa.String(length=1024), nullable=True),
    sa.Column('crs_wkt', sa.Text(), nullable=True),
    sa.Column('crs_epsg', sa.Integer(), nullable=True),
    sa.Column('crs_name', sa.String(length=255), nullable=True),
    sa.Column('crs_origin', sa.String(length=32), nullable=True),
    sa.Column('geometry_type', sa.String(length=64), nullable=True),
    sa.Column('feature_count', sa.BigInteger(), nullable=True),
    sa.Column('bounds_native', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('bounds_wgs84', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('metadata', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('produced_by_run_id', sa.UUID(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['produced_by_run_id'], ['processing_runs.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_datasets_project_id'), 'datasets', ['project_id'], unique=False)
    op.create_table('feature_edits',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('dataset_id', sa.UUID(), nullable=False),
    sa.Column('feature_id', sa.BigInteger(), nullable=True),
    sa.Column('operation', sa.String(length=16), nullable=False),
    sa.Column('before', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('after', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['dataset_id'], ['datasets.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_feature_edits_dataset_id'), 'feature_edits', ['dataset_id'], unique=False)
    op.create_geospatial_table('features',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('dataset_id', sa.UUID(), nullable=False),
    sa.Column('properties', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('geom_native', Geometry(dimension=2, spatial_index=False, from_text='ST_GeomFromEWKT', name='geometry'), nullable=True),
    sa.Column('geom_wgs84', Geometry(srid=4326, dimension=2, spatial_index=False, from_text='ST_GeomFromEWKT', name='geometry'), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['dataset_id'], ['datasets.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_geospatial_index('idx_features_geom_wgs84', 'features', ['geom_wgs84'], unique=False, postgresql_using='gist', postgresql_ops={})
    op.create_index(op.f('ix_features_dataset_id'), 'features', ['dataset_id'], unique=False)
    # ### end Alembic commands ###


def downgrade() -> None:
    # ### commands auto generated by Alembic - please adjust! ###
    op.drop_index(op.f('ix_features_dataset_id'), table_name='features')
    op.drop_geospatial_index('idx_features_geom_wgs84', table_name='features', postgresql_using='gist', column_name='geom_wgs84')
    op.drop_geospatial_table('features')
    op.drop_index(op.f('ix_feature_edits_dataset_id'), table_name='feature_edits')
    op.drop_table('feature_edits')
    op.drop_index(op.f('ix_datasets_project_id'), table_name='datasets')
    op.drop_table('datasets')
    op.drop_index(op.f('ix_processing_runs_project_id'), table_name='processing_runs')
    op.drop_table('processing_runs')
    op.drop_table('projects')
    # ### end Alembic commands ###
