"""Relational / spatial data model.

Design notes
------------
* Every dataset keeps a pointer to its preserved original upload
  (``source_path``) plus a SHA-256 checksum — raw data is never modified.
* Vector features keep **two** geometries:
  ``geom_native`` — coordinates exactly as imported (or as edited, transformed
  back into the native CRS), and ``geom_wgs84`` — EPSG:4326 copy used for
  display, tiling and spatial queries.  The native CRS is stored as WKT on the
  dataset so CRSs without an EPSG code are preserved without loss.
* ``processing_runs`` is the provenance ledger.  Each derived dataset points to
  the run that produced it.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from geoalchemy2 import Geometry
from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def utcnow() -> datetime:
    return datetime.now(UTC)


def new_uuid() -> uuid.UUID:
    return uuid.uuid4()


class Project(Base):
    __tablename__ = "projects"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=new_uuid)
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text, default="")
    crs: Mapped[str] = mapped_column(String(64), default="EPSG:4326")
    # Saved project state (layer tree, styles, view, bookmarks...). See docs/project-format.md
    state: Mapped[dict] = mapped_column(JSONB, default=dict)
    state_schema_version: Mapped[int] = mapped_column(Integer, default=1)
    # Autosave/recovery state — written continuously, never overwrites `state`.
    autosave_state: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    autosave_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    metadata_: Mapped[dict] = mapped_column("metadata", JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    datasets: Mapped[list[Dataset]] = relationship(back_populates="project", cascade="all, delete-orphan")


class Dataset(Base):
    __tablename__ = "datasets"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=new_uuid)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    kind: Mapped[str] = mapped_column(String(32))  # vector | raster | boreholes | ert | seismic | geomodel | geomodel_uncertainty …
    # raw | corrected | processed | interpreted
    data_status: Mapped[str] = mapped_column(String(16), default="raw")
    source_filename: Mapped[str | None] = mapped_column(String(512), nullable=True)
    source_format: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_layer: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Path (relative to data dir) of preserved original file(s)
    source_path: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    # Path (relative to data dir) of working raster (COG) for rasters
    storage_path: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    crs_wkt: Mapped[str | None] = mapped_column(Text, nullable=True)
    crs_epsg: Mapped[int | None] = mapped_column(Integer, nullable=True)
    crs_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # How the CRS was established: "source" | "user_assigned"
    crs_origin: Mapped[str | None] = mapped_column(String(32), nullable=True)
    geometry_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    feature_count: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # [minx, miny, maxx, maxy]
    bounds_native: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    bounds_wgs84: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    # field schema, raster band info, source metadata...
    metadata_: Mapped[dict] = mapped_column("metadata", JSONB, default=dict)
    produced_by_run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("processing_runs.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    project: Mapped[Project] = relationship(back_populates="datasets")


class Feature(Base):
    __tablename__ = "features"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    dataset_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("datasets.id", ondelete="CASCADE"), index=True)
    properties: Mapped[dict] = mapped_column(JSONB, default=dict)
    # Unconstrained geometry: any type, 2D or 3D (Z preserved), SRID = EPSG or 0
    geom_native = mapped_column(Geometry(geometry_type=None, srid=-1, spatial_index=False), nullable=True)
    geom_wgs84 = mapped_column(Geometry(geometry_type="GEOMETRY", srid=4326, spatial_index=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class FeatureEdit(Base):
    """Append-only audit log of vector edits."""

    __tablename__ = "feature_edits"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    dataset_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("datasets.id", ondelete="CASCADE"), index=True)
    feature_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    operation: Mapped[str] = mapped_column(String(16))  # insert | update | delete
    before: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    after: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ProcessingRun(Base):
    """Provenance ledger and asynchronous job record."""

    __tablename__ = "processing_runs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=new_uuid)
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True
    )
    operation: Mapped[str] = mapped_column(String(128))
    operation_version: Mapped[str] = mapped_column(String(32))
    software_version: Mapped[str] = mapped_column(String(64))
    library_versions: Mapped[dict] = mapped_column(JSONB, default=dict)
    parameters: Mapped[dict] = mapped_column(JSONB, default=dict)
    input_dataset_ids: Mapped[list] = mapped_column(JSONB, default=list)
    output_dataset_ids: Mapped[list] = mapped_column(JSONB, default=list)
    # queued | running | succeeded | failed | interrupted
    status: Mapped[str] = mapped_column(String(16), default="queued")
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    message: Mapped[str] = mapped_column(Text, default="")
    warnings: Mapped[list] = mapped_column(JSONB, default=list)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Account that submitted the run ("local" in single-user mode); part of the provenance record.
    submitted_by: Mapped[str | None] = mapped_column(String(320), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class GeoSchema(Base):
    """Project-specific geological attribute schema (customised copy of a built-in or new)."""

    __tablename__ = "geo_schemas"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=new_uuid)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    definition: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class BoreholeCollar(Base):
    """Drillhole collar. Coordinates in the borehole dataset CRS (projected, metres)."""

    __tablename__ = "bh_collars"
    __table_args__ = (UniqueConstraint("dataset_id", "hole_id", name="uq_bh_collar_hole"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    dataset_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("datasets.id", ondelete="CASCADE"), index=True)
    hole_id: Mapped[str] = mapped_column(String(128))
    x: Mapped[float] = mapped_column(Float)
    y: Mapped[float] = mapped_column(Float)
    z: Mapped[float] = mapped_column(Float)
    total_depth: Mapped[float] = mapped_column(Float)
    azimuth: Mapped[float | None] = mapped_column(Float, nullable=True)
    dip: Mapped[float | None] = mapped_column(Float, nullable=True)  # canonical: positive downward
    properties: Mapped[dict] = mapped_column(JSONB, default=dict)
    desurvey: Mapped[dict] = mapped_column(JSONB, default=dict)  # method, warnings, trace (md, x, y, z)
    geom_wgs84 = mapped_column(Geometry(geometry_type="POINT", srid=4326, spatial_index=True), nullable=True)


class BoreholeSurvey(Base):
    __tablename__ = "bh_surveys"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    collar_id: Mapped[int] = mapped_column(ForeignKey("bh_collars.id", ondelete="CASCADE"), index=True)
    depth: Mapped[float] = mapped_column(Float)
    azimuth: Mapped[float] = mapped_column(Float)
    dip: Mapped[float] = mapped_column(Float)  # canonical: positive downward
    properties: Mapped[dict] = mapped_column(JSONB, default=dict)


class BoreholeInterval(Base):
    __tablename__ = "bh_intervals"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    collar_id: Mapped[int] = mapped_column(ForeignKey("bh_collars.id", ondelete="CASCADE"), index=True)
    table_name: Mapped[str] = mapped_column(String(64), index=True)
    depth_from: Mapped[float] = mapped_column(Float)
    depth_to: Mapped[float] = mapped_column(Float)
    properties: Mapped[dict] = mapped_column(JSONB, default=dict)


class BoreholeEdit(Base):
    """Append-only history of drillhole edits: complete before/after state of the changed parts of one hole."""

    __tablename__ = "bh_edits"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    dataset_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("datasets.id", ondelete="CASCADE"), index=True)
    hole_id: Mapped[str] = mapped_column(String(128), index=True)
    action: Mapped[str] = mapped_column(String(16))  # create | update | delete
    revision: Mapped[int] = mapped_column(Integer)  # revision of the hole after this edit (1 = first edit)
    reason: Mapped[str] = mapped_column(Text)
    before: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    after: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    user_email: Mapped[str] = mapped_column(String(320))
    run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class BoreholeLog(Base):
    """One downhole log curve (e.g. gamma ray) of one hole, imported from a LAS file.

    ``depth`` is measured depth from the collar in metres (after unit conversion and the stated depth offset),
    increasing; ``value`` has the same length, NaN = no data. Curves from one import share ``log_set``.
    """

    __tablename__ = "bh_logs"
    __table_args__ = (UniqueConstraint("collar_id", "log_set", "mnemonic", name="uq_bh_log_curve"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    dataset_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("datasets.id", ondelete="CASCADE"), index=True)
    collar_id: Mapped[int] = mapped_column(ForeignKey("bh_collars.id", ondelete="CASCADE"), index=True)
    log_set: Mapped[str] = mapped_column(String(64))
    mnemonic: Mapped[str] = mapped_column(String(64))
    unit: Mapped[str] = mapped_column(String(64), default="")
    description: Mapped[str] = mapped_column(String(255), default="")
    depth: Mapped[list] = mapped_column(ARRAY(Float))
    value: Mapped[list] = mapped_column(ARRAY(Float))
    source_file: Mapped[str] = mapped_column(String(255))
    run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    properties: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Section(Base):
    """Geological cross-section: line, projection corridor, data selection and interpretation.

    ``line`` vertices are stored in the section CRS (projected, metres). Interpretation features
    are stored in section coordinates (chainage d, elevation z; true metres, no exaggeration) and
    are kept apart from observed data.
    """

    __tablename__ = "sections"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=new_uuid)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    crs_wkt: Mapped[str] = mapped_column(Text)
    crs_epsg: Mapped[int | None] = mapped_column(Integer, nullable=True)
    crs_name: Mapped[str] = mapped_column(String(255))
    line: Mapped[list] = mapped_column(JSONB)  # [[x, y], ...] in section CRS
    line_wgs84 = mapped_column(Geometry(geometry_type="LINESTRING", srid=4326, spatial_index=False), nullable=True)
    width: Mapped[float] = mapped_column(Float)  # projection half-width (m)
    settings: Mapped[dict] = mapped_column(JSONB, default=dict)  # data selection (DEM, layers, drillholes)
    display: Mapped[dict] = mapped_column(JSONB, default=dict)  # VE, elevation range, styling
    interpretation: Mapped[dict] = mapped_column(JSONB, default=dict)  # {"features": [...]}
    interpretation_version: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class SeismicHorizon(Base):
    """An interpreted horizon on a 2-D seismic line: two-way time per trace on one event of the wavelet.

    ``picks`` = {"trace": [...], "t_ms": [...], "kind": ["seed" | "manual" | "auto", ...], "corr": [... or null]}, sorted
    by trace (trace = 0-based position in the SEG-Y file). Interpretation, kept apart from the observed traces, which
    are never changed. ``version`` increases on every change.
    """

    __tablename__ = "seismic_horizons"
    __table_args__ = (UniqueConstraint("dataset_id", "name", name="uq_seismic_horizon_name"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=new_uuid)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    dataset_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("datasets.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    colour: Mapped[str] = mapped_column(String(16))
    event: Mapped[str] = mapped_column(String(16))
    picks: Mapped[dict] = mapped_column(JSONB)
    settings: Mapped[dict] = mapped_column(JSONB, default=dict)  # last tracking parameters
    notes: Mapped[str] = mapped_column(Text, default="")
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_by: Mapped[str | None] = mapped_column(String(320), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class VariogramModel(Base):
    """A saved variogram model. Saving under an existing name adds a new version; versions are never overwritten."""

    __tablename__ = "variogram_models"
    __table_args__ = (UniqueConstraint("project_id", "name", "version", name="uq_variogram_name_version"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=new_uuid)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    version: Mapped[int] = mapped_column(Integer)
    dataset_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("datasets.id", ondelete="SET NULL"), nullable=True)
    source: Mapped[dict] = mapped_column(JSONB)  # table, field, domain, value handling, data summary
    model: Mapped[dict] = mapped_column(JSONB)  # nugget, structures, rotation, axis vectors
    experimental: Mapped[dict] = mapped_column(JSONB)  # directional variograms and their parameters
    fit: Mapped[dict | None] = mapped_column(JSONB, nullable=True)  # fit settings and statistics
    notes: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str | None] = mapped_column(String(320), nullable=True)
    software_version: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ServiceCredential(Base):
    """A credential for an authenticated web service, bound to one origin. Only the secret is encrypted (Fernet,
    services/credentials.py); it is never returned by the API."""

    __tablename__ = "service_credentials"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=new_uuid)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    label: Mapped[str] = mapped_column(String(200))
    origin: Mapped[str] = mapped_column(String(300))  # scheme://host:port
    auth_type: Mapped[str] = mapped_column(String(16))  # basic | bearer | header | query
    username: Mapped[str | None] = mapped_column(String(300), nullable=True)  # basic
    param_name: Mapped[str | None] = mapped_column(String(100), nullable=True)  # header or query-parameter name
    secret_enc: Mapped[str] = mapped_column(Text)
    created_by: Mapped[str | None] = mapped_column(String(320), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# ---------------------------------------------------------------- authentication, authorisation, audit


class User(Base):
    """Local account (multi-user deployments, TERRAFORGE_AUTH_MODE=local). Passwords are stored as scrypt hashes."""

    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=new_uuid)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(255))
    password_hash: Mapped[str] = mapped_column(String(512))
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    password_changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AuthSession(Base):
    """Server-side session; the browser holds only an opaque random token (its SHA-256 is stored)."""

    __tablename__ = "auth_sessions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=new_uuid)
    token_sha256: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(512), nullable=True)


class ProjectMember(Base):
    """Role of a user in a project: owner (manage members, delete), editor (modify), viewer (read)."""

    __tablename__ = "project_members"
    __table_args__ = (UniqueConstraint("project_id", "user_id", name="uq_project_member"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=new_uuid)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AuditEvent(Base):
    """Append-only audit trail: authentication events and every state-changing API request."""

    __tablename__ = "audit_events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    user_email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    action: Mapped[str] = mapped_column(String(64), index=True)
    method: Mapped[str | None] = mapped_column(String(8), nullable=True)
    path: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    project_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    details: Mapped[dict] = mapped_column(JSONB, default=dict)
