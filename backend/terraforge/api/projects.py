"""Project management: CRUD, save/autosave/recovery, validation, file export/import, duplication."""

from __future__ import annotations

import json
import shutil
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import Response
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from .. import __version__
from ..auth import ROLE_RANK, add_owner, principal_of, project_role, visible_project_filter
from ..config import get_settings
from ..db import get_db
from ..models import Dataset, Project, ProjectMember, SeismicHorizon, Section, utcnow
from ..schemas import (
    PROJECT_STATE_SCHEMA_VERSION,
    ProjectCreate,
    ProjectState,
    ProjectUpdate,
    dataset_out,
    project_out,
)
from ..services.crs_service import CRSError, parse_crs
from ..services.storage import StorageError, abs_from_data, resolve_inside, sha256_file, sha256_paths
from .deps import get_project

router = APIRouter(prefix="/api/projects", tags=["projects"])

PROJECT_FILE_FORMAT = "terraforge-project"
PROJECT_FILE_VERSION = 1
MAX_STATE_BYTES = 5 * 1024 * 1024


def _check_crs(code: str) -> str:
    try:
        parse_crs(code)
    except CRSError as exc:
        raise HTTPException(422, str(exc)) from exc
    return code


def _source_checksum_ok(p, expected: str) -> bool:
    """Same rule as at import: one file, or the combined checksum of a multi-file source (shapefile components,
    drillhole collar/survey/interval tables), all of which are stored together in the dataset's source folder."""
    if sha256_file(p) == expected:
        return True
    group = [f for f in p.parent.iterdir() if f.is_file()] if p.parent.name == "source" else []
    return len(group) > 1 and sha256_paths(group) == expected


def _check_state_size(state: dict) -> None:
    if len(json.dumps(state)) > MAX_STATE_BYTES:
        raise HTTPException(413, "Project state too large; large data must live in datasets, not project state")


@router.get("")
def list_projects(request: Request, db: Session = Depends(get_db)):
    principal = principal_of(request)
    q = select(Project).order_by(Project.updated_at.desc())
    if (cond := visible_project_filter(principal)) is not None:
        q = q.where(cond)
    roles = {}
    if principal.user_id is not None:
        roles = dict(db.execute(select(ProjectMember.project_id, ProjectMember.role)
                                .where(ProjectMember.user_id == principal.user_id)).all())
    return [project_out(p, include_state=False) | {
        "dataset_count": len(p.datasets),
        # the caller's role; administrators act as owners of every project
        "your_role": roles.get(p.id) or ("owner" if principal.is_admin else None),
    } for p in db.scalars(q).all()]


@router.post("", status_code=201)
def create_project(body: ProjectCreate, db: Session = Depends(get_db)):
    p = Project(name=body.name, description=body.description, crs=_check_crs(body.crs), state={},
                state_schema_version=PROJECT_STATE_SCHEMA_VERSION)
    db.add(p)
    db.flush()
    add_owner(db, p.id)
    db.commit()
    db.refresh(p)
    return project_out(p)


@router.get("/{project_id}")
def get_one(project: Project = Depends(get_project)):
    return project_out(project) | {"datasets": [dataset_out(d) for d in project.datasets]}


@router.patch("/{project_id}")
def update_project(body: ProjectUpdate, project: Project = Depends(get_project), db: Session = Depends(get_db)):
    if body.name is not None:
        project.name = body.name
    if body.description is not None:
        project.description = body.description
    if body.crs is not None:
        project.crs = _check_crs(body.crs)
    if body.metadata is not None:
        project.metadata_ = body.metadata
    db.commit()
    db.refresh(project)
    return project_out(project)


@router.delete("/{project_id}", status_code=204)
def delete_project(project: Project = Depends(get_project), db: Session = Depends(get_db)):
    ids = [d.id for d in project.datasets]
    db.delete(project)
    db.commit()
    for did in ids:
        shutil.rmtree(resolve_inside(get_settings().datasets_dir, str(did)), ignore_errors=True)
    return Response(status_code=204)


@router.put("/{project_id}/state")
def save_state(body: ProjectState, project: Project = Depends(get_project), db: Session = Depends(get_db)):
    _check_state_size(body.state)
    project.state = body.state
    project.state_schema_version = PROJECT_STATE_SCHEMA_VERSION
    project.autosave_state = None
    project.autosave_at = None
    project.updated_at = utcnow()
    db.commit()
    db.refresh(project)
    return project_out(project)


@router.put("/{project_id}/autosave")
def autosave(body: ProjectState, project: Project = Depends(get_project), db: Session = Depends(get_db)):
    _check_state_size(body.state)
    now = datetime.now(UTC)
    # Raw UPDATE so that updated_at is not bumped: an autosave is not a save.
    db.execute(
        text("UPDATE projects SET autosave_state = CAST(:s AS jsonb), autosave_at = :t WHERE id = :id"),
        {"s": json.dumps(body.state), "t": now, "id": str(project.id)},
    )
    db.commit()
    return {"autosave_at": now.isoformat()}


@router.get("/{project_id}/recovery")
def get_recovery(project: Project = Depends(get_project)):
    if project.autosave_state is None:
        raise HTTPException(404, "No recovery state")
    return {"state": project.autosave_state, "autosave_at": project.autosave_at.isoformat() if project.autosave_at else None}


@router.delete("/{project_id}/recovery", status_code=204)
def discard_recovery(project: Project = Depends(get_project), db: Session = Depends(get_db)):
    db.execute(text("UPDATE projects SET autosave_state = NULL, autosave_at = NULL WHERE id = :id"), {"id": str(project.id)})
    db.commit()
    return Response(status_code=204)


def _referenced_dataset_ids(state: dict) -> set[str]:
    out: set[str] = set()

    def walk(nodes):
        for n in nodes or []:
            if isinstance(n, dict):
                if n.get("datasetId"):
                    out.add(str(n["datasetId"]))
                walk(n.get("children"))

    walk(state.get("layers"))
    return out


@router.get("/{project_id}/validate")
def validate_project(verify_checksums: bool = False, project: Project = Depends(get_project), db: Session = Depends(get_db)):
    issues: list[dict] = []
    ds_by_id = {str(d.id): d for d in project.datasets}
    for ref in _referenced_dataset_ids(project.state or {}):
        if ref not in ds_by_id:
            issues.append({"level": "error", "message": f"Layer references missing dataset {ref}"})
    for d in project.datasets:
        if d.source_path:
            try:
                p = abs_from_data(d.source_path)
            except StorageError:
                p = None
            if p is None or not p.exists():
                issues.append({"level": "error", "dataset": str(d.id), "message": f"Original source file missing for {d.name}"})
            elif verify_checksums and d.source_sha256 and not _source_checksum_ok(p, d.source_sha256):
                issues.append({"level": "error", "dataset": str(d.id), "message": f"Checksum mismatch for {d.name}"})
        if d.kind == "raster":
            if not d.storage_path or not abs_from_data(d.storage_path).exists():
                issues.append({"level": "error", "dataset": str(d.id), "message": f"Raster storage missing for {d.name}"})
        if d.crs_origin == "user_assigned":
            issues.append({"level": "info", "dataset": str(d.id), "message": f"CRS of {d.name} was assigned by the user"})
        if (d.metadata_ or {}).get("validation", {}).get("invalid_count"):
            n = d.metadata_["validation"]["invalid_count"]
            issues.append({"level": "warning", "dataset": str(d.id), "message": f"{d.name}: {n} invalid geometries"})
    return {"valid": not any(i["level"] == "error" for i in issues), "issues": issues}


@router.get("/{project_id}/export")
def export_project_file(project: Project = Depends(get_project)):
    doc = {
        "format": PROJECT_FILE_FORMAT,
        "format_version": PROJECT_FILE_VERSION,
        "state_schema_version": project.state_schema_version,
        "software": f"terraforge-gis {__version__}",
        "exported_at": datetime.now(UTC).isoformat(),
        "project": {
            "id": str(project.id),
            "name": project.name,
            "description": project.description,
            "crs": project.crs,
            "metadata": project.metadata_ or {},
        },
        "state": project.state or {},
        # References only — scientific data is never embedded in the project file.
        "datasets": [
            {
                "id": str(d.id),
                "name": d.name,
                "kind": d.kind,
                "data_status": d.data_status,
                "source_filename": d.source_filename,
                "source_sha256": d.source_sha256,
                "source_path": d.source_path,
                "storage_path": d.storage_path,
                "crs_wkt": d.crs_wkt,
                "produced_by_run_id": str(d.produced_by_run_id) if d.produced_by_run_id else None,
            }
            for d in project.datasets
        ],
        # Sections are project objects (line, settings, interpretation) — small, embedded.
        "sections": [_section_doc(s) for s in project_sections(project)],
        # Seismic horizons are interpretations tied to a seismic dataset (by id) — small, embedded.
        "seismic_horizons": [_horizon_doc(h) for h in project_horizons(project)],
    }
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in project.name)
    return Response(
        json.dumps(doc, indent=2),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{safe}.tfproj.json"'},
    )


@router.post("/import", status_code=201)
async def import_project_file(request: Request, file: UploadFile = File(...), db: Session = Depends(get_db)):
    raw = await file.read(MAX_STATE_BYTES * 2 + 1)
    if len(raw) > MAX_STATE_BYTES * 2:
        raise HTTPException(413, "Project file too large")
    try:
        doc = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise HTTPException(422, f"Invalid JSON: {exc}") from exc
    if doc.get("format") != PROJECT_FILE_FORMAT:
        raise HTTPException(422, "Not a TerraForge project file")
    if int(doc.get("format_version", 0)) > PROJECT_FILE_VERSION:
        raise HTTPException(422, "Project file was written by a newer version")
    pj = doc.get("project", {})
    try:
        existing = db.get(Project, uuid.UUID(pj["id"])) if pj.get("id") else None
    except (ValueError, TypeError, AttributeError) as exc:
        raise HTTPException(422, "Invalid project id in file") from exc
    if existing is not None:
        # Re-opening overwrites the stored state, so it needs edit rights on that project. A caller who cannot
        # see it gets an independent new project instead (the file's id is not trusted as an authorisation).
        role = project_role(db, principal_of(request), existing.id)
        if role is None or ROLE_RANK[role] < ROLE_RANK["editor"]:
            existing = None
    if existing is not None:
        # Re-open the existing project and apply the stored state
        existing.state = doc.get("state", {})
        existing.updated_at = utcnow()
        db.commit()
        target = existing
    else:
        target = Project(name=pj.get("name", "Imported project"), description=pj.get("description", ""),
                         crs=_check_crs(pj.get("crs", "EPSG:4326")), state=doc.get("state", {}),
                         metadata_=pj.get("metadata", {}))
        db.add(target)
        db.flush()
        add_owner(db, target.id)
        db.commit()
    db.refresh(target)
    known = {str(d.id) for d in target.datasets}
    skipped_horizons = []
    if existing is None:
        for sd in doc.get("sections", []):
            _section_from_doc(db, target.id, sd)
        db.commit()
    if existing is not None:
        # Re-opened project: restore horizons of its seismic lines that are missing from the database (never overwrite)
        have = {(str(h.dataset_id), h.name) for h in project_horizons(target)}
        for hd in doc.get("seismic_horizons", []):
            if hd.get("dataset_id") in known and (hd["dataset_id"], hd["name"]) not in have:
                _horizon_from_doc(db, target.id, hd["dataset_id"], hd)
        db.commit()
    else:
        skipped_horizons = [{"name": hd.get("name"), "dataset_id": hd.get("dataset_id")} for hd in doc.get("seismic_horizons", [])]
    missing = [d for d in doc.get("datasets", []) if d["id"] not in known]
    return project_out(target) | {
        "missing_datasets": missing,
        "note": "Datasets are referenced, not embedded. Missing datasets must be re-imported." if missing else None,
        "seismic_horizons_not_restored": skipped_horizons,
    }


@router.post("/{project_id}/duplicate", status_code=201)
def duplicate_project(project: Project = Depends(get_project), db: Session = Depends(get_db)):
    new = Project(name=f"{project.name} (copy)", description=project.description, crs=project.crs,
                  metadata_=dict(project.metadata_ or {}), state={})
    db.add(new)
    db.flush()
    add_owner(db, new.id)
    idmap: dict[str, str] = {}
    settings = get_settings()
    for d in project.datasets:
        nid = uuid.uuid4()
        idmap[str(d.id)] = str(nid)
        src_dir = resolve_inside(settings.datasets_dir, str(d.id))
        dst_dir = resolve_inside(settings.datasets_dir, str(nid))
        if src_dir.exists():
            shutil.copytree(src_dir, dst_dir)

        def remap(p: str | None) -> str | None:
            return p.replace(str(d.id), str(nid), 1) if p else p

        nd = Dataset(
            id=nid, project_id=new.id, name=d.name, kind=d.kind, data_status=d.data_status,
            source_filename=d.source_filename, source_format=d.source_format, source_sha256=d.source_sha256,
            source_layer=d.source_layer, source_path=remap(d.source_path), storage_path=remap(d.storage_path),
            crs_wkt=d.crs_wkt, crs_epsg=d.crs_epsg, crs_name=d.crs_name, crs_origin=d.crs_origin,
            geometry_type=d.geometry_type, feature_count=d.feature_count, bounds_native=d.bounds_native,
            bounds_wgs84=d.bounds_wgs84, metadata_=dict(d.metadata_ or {}) | {"duplicated_from": str(d.id)},
            produced_by_run_id=d.produced_by_run_id,
        )
        db.add(nd)
        db.flush()
        db.execute(
            text(
                "INSERT INTO features (dataset_id, properties, geom_native, geom_wgs84, created_at, updated_at) "
                "SELECT :new, properties, geom_native, geom_wgs84, created_at, updated_at FROM features "
                "WHERE dataset_id = :old ORDER BY id"
            ),
            {"new": str(nid), "old": str(d.id)},
        )
        if d.kind == "boreholes":
            _copy_boreholes(db, d.id, nid)
    db.flush()
    # Remap cross-references between datasets (e.g. derived borehole layers <-> borehole dataset)
    for new_ds in db.query(Dataset).filter(Dataset.project_id == new.id).all():
        mj = json.dumps(new_ds.metadata_ or {})
        for old, newid in idmap.items():
            mj = mj.replace(old, newid)
        new_ds.metadata_ = json.loads(mj)
    for s in project_sections(project):
        sd = json.loads(_remap_json(json.dumps(_section_doc(s)), idmap))
        _section_from_doc(db, new.id, sd)
    db.flush()
    for h in project_horizons(project):
        if str(h.dataset_id) in idmap:
            _horizon_from_doc(db, new.id, idmap[str(h.dataset_id)], _horizon_doc(h))
    state_json = json.dumps(project.state or {})
    for old, newid in idmap.items():
        state_json = state_json.replace(old, newid)
    new.state = json.loads(state_json)
    db.commit()
    db.refresh(new)
    return project_out(new)


def _copy_boreholes(db: Session, old_id, new_id) -> None:
    """Copy collars, surveys, intervals, log curves and the edit history of a borehole dataset (new collar ids)."""
    db.execute(text("INSERT INTO bh_edits (dataset_id, hole_id, action, revision, reason, before, after, user_email, run_id, created_at) "
                    "SELECT :n, hole_id, action, revision, reason, before, after, user_email, run_id, created_at FROM bh_edits "
                    "WHERE dataset_id = :o ORDER BY id"), {"n": str(new_id), "o": str(old_id)})
    rows = db.execute(text("SELECT id FROM bh_collars WHERE dataset_id = :o ORDER BY id"), {"o": str(old_id)}).all()
    for (cid,) in rows:
        new_cid = db.execute(
            text(
                "INSERT INTO bh_collars (dataset_id, hole_id, x, y, z, total_depth, azimuth, dip, properties, desurvey, geom_wgs84) "
                "SELECT :n, hole_id, x, y, z, total_depth, azimuth, dip, properties, desurvey, geom_wgs84 FROM bh_collars WHERE id = :c RETURNING id"
            ),
            {"n": str(new_id), "c": cid},
        ).scalar()
        db.execute(text("INSERT INTO bh_surveys (collar_id, depth, azimuth, dip, properties) "
                        "SELECT :n, depth, azimuth, dip, properties FROM bh_surveys WHERE collar_id = :c ORDER BY id"), {"n": new_cid, "c": cid})
        db.execute(text("INSERT INTO bh_intervals (collar_id, table_name, depth_from, depth_to, properties) "
                        "SELECT :n, table_name, depth_from, depth_to, properties FROM bh_intervals WHERE collar_id = :c ORDER BY id"), {"n": new_cid, "c": cid})
        db.execute(text("INSERT INTO bh_logs (dataset_id, collar_id, log_set, mnemonic, unit, description, depth, value, source_file, run_id, properties, created_at) "
                        "SELECT :d, :n, log_set, mnemonic, unit, description, depth, value, source_file, run_id, properties, created_at "
                        "FROM bh_logs WHERE collar_id = :c ORDER BY id"), {"d": str(new_id), "n": new_cid, "c": cid})


def project_sections(project: Project) -> list[Section]:
    db = Session.object_session(project)
    return list(db.scalars(select(Section).where(Section.project_id == project.id).order_by(Section.created_at)).all())


def project_horizons(project: Project) -> list[SeismicHorizon]:
    db = Session.object_session(project)
    return list(db.scalars(select(SeismicHorizon).where(SeismicHorizon.project_id == project.id).order_by(SeismicHorizon.name)).all())


def _horizon_doc(h: SeismicHorizon) -> dict:
    return {"id": str(h.id), "dataset_id": str(h.dataset_id), "name": h.name, "colour": h.colour, "event": h.event, "picks": h.picks or {},
            "settings": h.settings or {}, "notes": h.notes, "version": h.version, "created_by": h.created_by}


def _horizon_from_doc(db: Session, project_id, dataset_id: str, hd: dict) -> SeismicHorizon:
    import re

    from ..geophysics.horizons import EVENTS

    picks = hd.get("picks") or {}
    keys = ("trace", "t_ms", "kind", "corr")
    if not all(isinstance(picks.get(k, []), list) for k in keys) or len({len(picks.get(k, [])) for k in keys}) > 1:
        raise HTTPException(422, f"Horizon '{hd.get('name')}': malformed picks")
    colour = hd.get("colour", "")
    h = SeismicHorizon(id=uuid.uuid4(), project_id=project_id, dataset_id=uuid.UUID(dataset_id), name=str(hd["name"])[:255],
                       colour=colour if re.fullmatch(r"#[0-9a-fA-F]{6}", str(colour)) else "#e8590c",
                       event=hd.get("event") if hd.get("event") in EVENTS else "peak",
                       picks={k: picks.get(k, []) for k in keys},
                       settings=hd.get("settings") or {}, notes=hd.get("notes", ""), version=int(hd.get("version", 1)), created_by=hd.get("created_by"))
    db.add(h)
    return h


def _section_doc(s: Section) -> dict:
    return {"id": str(s.id), "name": s.name, "crs_wkt": s.crs_wkt, "crs_epsg": s.crs_epsg, "crs_name": s.crs_name,
            "line": s.line, "width": s.width, "settings": s.settings or {}, "display": s.display or {},
            "interpretation": s.interpretation or {"features": []}, "interpretation_version": s.interpretation_version}


def _remap_json(js: str, idmap: dict[str, str]) -> str:
    for old, newid in idmap.items():
        js = js.replace(old, newid)
    return js


def _section_from_doc(db: Session, project_id, sd: dict) -> Section:
    import numpy as np
    from geoalchemy2.shape import from_shape
    from pyproj import CRS

    from ..geology.sections import SectionLine
    from ..services.sections import line_to_wgs84

    line = SectionLine(np.asarray(sd["line"], dtype=float))
    s = Section(project_id=project_id, name=sd["name"], crs_wkt=sd["crs_wkt"], crs_epsg=sd.get("crs_epsg"), crs_name=sd["crs_name"],
                line=sd["line"], width=float(sd["width"]), settings=sd.get("settings", {}), display=sd.get("display", {}),
                interpretation=sd.get("interpretation", {"features": []}), interpretation_version=int(sd.get("interpretation_version", 0)),
                line_wgs84=from_shape(line_to_wgs84(line, CRS.from_wkt(sd["crs_wkt"])), srid=4326))
    db.add(s)
    return s
