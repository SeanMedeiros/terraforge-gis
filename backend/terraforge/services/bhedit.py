"""Editing drillholes after import: collar, survey and interval corrections, new holes, deletion.

Rules
* Values are given in the dataset's canonical units: metres, dip in degrees below horizontal (positive down),
  azimuths in the dataset's azimuth reference. The UI states this; nothing is converted silently.
* The original source files are never touched. The borehole dataset becomes ``corrected``; every edit is kept in
  ``bh_edits`` (complete before/after of the changed parts, reason, account) and recorded as a processing run
  (``borehole.edit``) whose outputs are the derived map layers that were updated.
* After an edit the hole is desurveyed again (minimum curvature), its validation issues are recomputed and its
  features in the derived collar/trace/interval layers are replaced in place (layer ids and styles survive).
* Hard errors are refused (invalid from/to, duplicate survey depths, a hole that cannot be desurveyed); QC
  findings (gaps, overlaps, intervals beyond total depth) are allowed and reported, exactly as at import.
* Optimistic concurrency: the caller sends the revision it edited; a concurrent edit makes the request fail.
"""

from __future__ import annotations

import uuid
import geopandas as gpd
from pydantic import BaseModel, Field, field_validator
from pyproj import CRS
from shapely.geometry import Point
from sqlalchemy import delete, func, insert, select, text
from sqlalchemy.orm import Session

from ..geology.drillholes import DesurveyError, check_intervals, desurvey
from ..models import BoreholeCollar, BoreholeEdit, BoreholeInterval, BoreholeLog, BoreholeSurvey, Dataset, Project, utcnow
from ..principal import current_actor
from .boreholes import METHOD, _counts, collar_record, interval_record, trace_record
from .geometry import to_wgs84_2d, wkb_wgs84
from .importers import ImportErrorTF, _insert_features
from .provenance import record_completed_run


class EditError(ImportErrorTF):
    pass


class ConflictError(EditError):
    pass


class CollarIn(BaseModel):
    x: float
    y: float
    z: float
    total_depth: float = Field(..., gt=0, le=20000)
    azimuth: float | None = Field(None, ge=0, lt=360)
    dip: float | None = Field(None, ge=-90, le=90, description="degrees below horizontal, positive downward")
    properties: dict | None = None


class SurveyIn(BaseModel):
    depth: float = Field(..., ge=0, le=20000)
    azimuth: float = Field(..., ge=0, lt=360)
    dip: float = Field(..., ge=-90, le=90)


class IntervalIn(BaseModel):
    model_config = {"populate_by_name": True}
    depth_from: float = Field(..., alias="from", ge=0)
    depth_to: float = Field(..., alias="to", gt=0)
    properties: dict = Field(default_factory=dict)


class HoleEditIn(BaseModel):
    reason: str = Field(..., min_length=3, max_length=2000, description="Why the data are changed (kept in the history)")
    base_revision: int = Field(..., ge=0)
    collar: CollarIn | None = None
    surveys: list[SurveyIn] | None = Field(None, max_length=10000)
    intervals: dict[str, list[IntervalIn]] | None = None

    @field_validator("intervals")
    @classmethod
    def _limit(cls, v):
        if v and sum(len(x) for x in v.values()) > 100000:
            raise ValueError("too many intervals in one edit")
        return v


class HoleCreateIn(HoleEditIn):
    hole_id: str = Field(..., min_length=1, max_length=128, pattern=r"^\S(.*\S)?$")
    collar: CollarIn
    base_revision: int = 0


def _revision(db: Session, ds: Dataset, hole: str) -> int:
    return db.scalar(select(func.coalesce(func.max(BoreholeEdit.revision), 0)).where(
        BoreholeEdit.dataset_id == ds.id, BoreholeEdit.hole_id == hole)) or 0


def _snapshot(db: Session, c: BoreholeCollar, tables: list[str] | None = None, *, surveys: bool = True) -> dict:
    out: dict = {"collar": {"x": c.x, "y": c.y, "z": c.z, "total_depth": c.total_depth, "azimuth": c.azimuth, "dip": c.dip,
                            "properties": c.properties}}
    if surveys:
        out["surveys"] = [{"depth": s.depth, "azimuth": s.azimuth, "dip": s.dip} for s in db.scalars(
            select(BoreholeSurvey).where(BoreholeSurvey.collar_id == c.id).order_by(BoreholeSurvey.depth))]
    q = select(BoreholeInterval).where(BoreholeInterval.collar_id == c.id)
    if tables is not None:
        q = q.where(BoreholeInterval.table_name.in_(tables))
    ivs: dict[str, list] = {}
    for r in db.scalars(q.order_by(BoreholeInterval.table_name, BoreholeInterval.depth_from)):
        ivs.setdefault(r.table_name, []).append({"from": r.depth_from, "to": r.depth_to, "properties": r.properties})
    out["intervals"] = ivs
    return out


def _desurvey(c: BoreholeCollar, surveys: list[tuple[float, float, float]]):
    try:
        return desurvey((c.x, c.y, c.z), surveys, c.total_depth,
                        default_orientation=(c.azimuth, c.dip) if c.azimuth is not None and c.dip is not None else None)
    except DesurveyError as exc:
        raise EditError(f"Hole {c.hole_id} cannot be desurveyed with these values: {exc}") from exc


def _check_surveys(rows: list[SurveyIn]) -> None:
    depths = sorted(r.depth for r in rows)
    for a, b in zip(depths, depths[1:]):
        if abs(a - b) < 1e-9:
            raise EditError(f"Two survey stations at {a:g} m")


def _apply(db: Session, ds: Dataset, c: BoreholeCollar, body: HoleEditIn, tables_meta: dict) -> None:
    if body.collar is not None:
        k = body.collar
        c.x, c.y, c.z, c.total_depth, c.azimuth, c.dip = k.x, k.y, k.z, k.total_depth, k.azimuth, k.dip
        if k.properties is not None:
            c.properties = k.properties
    if body.surveys is not None:
        _check_surveys(body.surveys)
        db.execute(delete(BoreholeSurvey).where(BoreholeSurvey.collar_id == c.id))
        if body.surveys:
            db.execute(insert(BoreholeSurvey.__table__), [
                {"collar_id": c.id, "depth": s.depth, "azimuth": s.azimuth, "dip": s.dip, "properties": {}} for s in sorted(body.surveys, key=lambda s: s.depth)])
    for t, rows in (body.intervals or {}).items():
        if t not in tables_meta:
            raise EditError(f"Unknown interval table {t!r} (tables: {', '.join(tables_meta) or 'none'})")
        if tables_meta[t].get("derived"):
            raise EditError(f"{t} is a derived table ({tables_meta[t]['derived'].get('operation')}); edit its source table and run the operation again")
        for r in rows:
            if r.depth_to <= r.depth_from:
                raise EditError(f"{t}: invalid interval {r.depth_from:g}-{r.depth_to:g} m")
        db.execute(delete(BoreholeInterval).where(BoreholeInterval.collar_id == c.id, BoreholeInterval.table_name == t))
        if rows:
            db.execute(insert(BoreholeInterval.__table__), [
                {"collar_id": c.id, "table_name": t, "depth_from": r.depth_from, "depth_to": r.depth_to, "properties": r.properties}
                for r in sorted(rows, key=lambda r: r.depth_from)])


def _hole_issues(db: Session, c: BoreholeCollar, tables_meta: dict, dv) -> list[dict]:
    issues: list[dict] = []
    sv = db.scalars(select(BoreholeSurvey).where(BoreholeSurvey.collar_id == c.id)).all()
    for s in sv:
        if s.depth > c.total_depth + 1e-6:
            issues.append({"level": "warning", "rule": "survey_beyond_td", "table": "survey", "hole_id": c.hole_id,
                           "message": f"Survey at {s.depth:g} m below total depth {c.total_depth:g} m"})
    for t, meta in tables_meta.items():
        rows = [(c.hole_id, r.depth_from, r.depth_to) for r in db.scalars(
            select(BoreholeInterval).where(BoreholeInterval.collar_id == c.id, BoreholeInterval.table_name == t))]
        for it in check_intervals(rows, {c.hole_id: c.total_depth}, full_coverage=meta.get("full_coverage", False)):
            it["table"] = t
            issues.append(it)
    for w in dv.warnings:
        issues.append({"level": "warning" if "VERTICAL" in w or "Dogleg" in w else "info", "rule": "desurvey", "table": "survey",
                       "hole_id": c.hole_id, "message": w})
    deepest = db.scalar(select(func.max(func.array_length(BoreholeLog.depth, 1))).where(BoreholeLog.collar_id == c.id))
    if deepest:
        below = db.scalar(text("SELECT count(*) FROM bh_logs WHERE collar_id = :c AND depth[array_length(depth, 1)] > :td"),
                          {"c": c.id, "td": c.total_depth + 1e-6})
        if below:
            issues.append({"level": "info", "rule": "log_beyond_td", "table": "logs", "hole_id": c.hole_id,
                           "message": f"{below} log curve(s) extend below the total depth {c.total_depth:g} m"})
    return issues


def _replace_features(db: Session, ds_id: str | None, hole: str, recs: list, crs: CRS) -> bool:
    """Replace the features of one hole in a derived layer; returns whether the layer exists."""
    if not ds_id:
        return False
    lay = db.get(Dataset, uuid.UUID(ds_id))
    if lay is None:
        return False
    db.execute(text("DELETE FROM features WHERE dataset_id = :d AND properties->>'hole_id' = :h"), {"d": ds_id, "h": hole})
    if recs:
        gdf = gpd.GeoDataFrame([r for r, _ in recs], geometry=[g for _, g in recs], crs=crs)
        known = {f["name"] for f in (lay.metadata_ or {}).get("fields", [])}
        extra = [c for c in gdf.columns if c != gdf.geometry.name and c not in known]
        if extra:  # new attribute names (e.g. a property added in an interval edit) become fields
            meta = dict(lay.metadata_ or {})
            meta["fields"] = [*meta.get("fields", []), *({"name": c, "type": "string", "source": "edit"} for c in extra)]
            lay.metadata_ = meta
        _insert_features(db, lay, gdf, crs)
    lay.feature_count = db.scalar(text("SELECT count(*) FROM features WHERE dataset_id = :d"), {"d": ds_id}) or 0
    ext = db.execute(text("SELECT ST_XMin(e), ST_YMin(e), ST_XMax(e), ST_YMax(e) FROM "
                          "(SELECT ST_Extent(geom_wgs84) e FROM features WHERE dataset_id = :d) s"), {"d": ds_id}).first()
    if ext is not None and ext[0] is not None:
        lay.bounds_wgs84 = [float(v) for v in ext]
    nat = db.execute(text("SELECT ST_XMin(e), ST_YMin(e), ST_XMax(e), ST_YMax(e) FROM "
                          "(SELECT ST_3DExtent(geom_native) e FROM features WHERE dataset_id = :d) s"), {"d": ds_id}).first()
    if nat is not None and nat[0] is not None:
        lay.bounds_native = [float(v) for v in nat]
    return True


def _refresh_hole(db: Session, ds: Dataset, c: BoreholeCollar, crs: CRS) -> tuple[list[dict], list[str]]:
    """Desurvey, update geometry/trace, derived features; return (issues of the hole, updated layer ids)."""
    surveys = [(s.depth, s.azimuth, s.dip) for s in db.scalars(
        select(BoreholeSurvey).where(BoreholeSurvey.collar_id == c.id).order_by(BoreholeSurvey.depth))]
    dv = _desurvey(c, surveys)
    meta = ds.metadata_ or {}
    step = float((c.desurvey or {}).get("step") or 5.0)
    mds, xyz = dv.trace(step)
    c.desurvey = {"method": METHOD, "step": step, "trace": {
        "md": [round(float(m), 4) for m in mds], "xyz": [[round(float(v), 4) for v in p] for p in xyz],
        "warnings": dv.warnings, "dogleg_severity": [round(v, 4) for v in dv.dogleg_severity]}}
    c.geom_wgs84 = wkb_wgs84(to_wgs84_2d(Point(c.x, c.y), crs))
    der = meta.get("derived", {})
    tables_meta = meta.get("tables", {})
    cd = {"x": c.x, "y": c.y, "z": c.z, "td": c.total_depth, "surveys": surveys, "props": c.properties or {}}
    updated = []
    if _replace_features(db, der.get("collars"), c.hole_id, [collar_record(c.hole_id, cd, dv)], crs):
        updated.append(der["collars"])
    if _replace_features(db, der.get("traces"), c.hole_id, [trace_record(c.hole_id, c.total_depth, dv, step)], crs):
        updated.append(der["traces"])
    for t in tables_meta:
        rows = db.scalars(select(BoreholeInterval).where(BoreholeInterval.collar_id == c.id, BoreholeInterval.table_name == t)
                          .order_by(BoreholeInterval.depth_from)).all()
        recs = [x for r in rows if (x := interval_record(c.hole_id, r.depth_from, r.depth_to, r.properties, dv, c.total_depth))]
        if _replace_features(db, der.get("intervals", {}).get(t), c.hole_id, recs, crs):
            updated.append(der["intervals"][t])
    return _hole_issues(db, c, tables_meta, dv), updated


def _finish(db: Session, project: Project, ds: Dataset, hole: str, action: str, revision: int, reason: str,
            before: dict | None, after: dict | None, issues: list[dict], updated: list[str]) -> dict:
    meta = dict(ds.metadata_ or {})
    v = dict(meta.get("validation", {}))
    all_issues = [i for i in v.get("issues", []) if i.get("hole_id") != hole] + issues
    v.update({"issues": all_issues[:5000], "counts": _counts(all_issues), "errors": sum(1 for i in all_issues if i["level"] == "error")})
    meta["validation"] = v
    if action == "create":
        meta["holes"] = int(meta.get("holes", 0)) + 1
    elif action == "delete":
        meta["holes"] = max(0, int(meta.get("holes", 0)) - 1)
    changed_tables = set(((after or {}).get("intervals") or {}).keys()) | set(((before or {}).get("intervals") or {}).keys())
    tabs = dict(meta.get("tables", {}))
    for name, tm in tabs.items():
        d = tm.get("derived")
        if not d:
            continue
        sources = {d.get("source_table"), d.get("domain_table")} - {None}
        if action == "create" or (sources & changed_tables) or (action == "update" and "collar" in (after or {})):  # total depth bounds the runs
            if hole not in d.get("stale_holes", []):
                tabs[name] = {**tm, "derived": {**d, "stale_holes": [*d.get("stale_holes", []), hole]}}
    meta["tables"] = tabs
    ed = dict(meta.get("edits", {}))
    ed.update({"count": int(ed.get("count", 0)) + 1, "last_at": utcnow().isoformat(), "last_by": current_actor()})
    meta["edits"] = ed
    ds.metadata_ = meta
    if ds.data_status == "raw":
        ds.data_status = "corrected"
    ds.feature_count = db.scalar(select(func.count()).select_from(BoreholeCollar).where(BoreholeCollar.dataset_id == ds.id))
    run = record_completed_run(
        db, project_id=project.id, operation="borehole.edit", operation_version="1.0",
        parameters={"dataset_id": str(ds.id), "hole_id": hole, "action": action, "revision": revision, "reason": reason,
                    "changed": sorted((after or before or {}).keys())},
        inputs=[str(ds.id)], outputs=updated,
        warnings=[i["message"] for i in issues if i["level"] in ("error", "warning")][:50],
        message=f"{action} {hole} (revision {revision}): {reason}",
    )
    db.add(BoreholeEdit(dataset_id=ds.id, hole_id=hole, action=action, revision=revision, reason=reason, before=before,
                        after=after, user_email=current_actor(), run_id=run.id))
    db.commit()
    return {"hole_id": hole, "action": action, "revision": revision, "run_id": str(run.id), "issues": issues,
            "updated_layers": updated, "data_status": ds.data_status}


def _lock_collar(db: Session, ds: Dataset, hole: str) -> BoreholeCollar | None:
    return db.scalars(select(BoreholeCollar).where(BoreholeCollar.dataset_id == ds.id, BoreholeCollar.hole_id == hole)
                      .with_for_update()).first()


def _require(ds: Dataset) -> tuple[dict, CRS]:
    if ds.kind != "boreholes":
        raise EditError("Not a borehole dataset")
    return (ds.metadata_ or {}).get("tables", {}), CRS.from_wkt(ds.crs_wkt)


def edit_hole(db: Session, project: Project, ds: Dataset, hole: str, body: HoleEditIn) -> dict:
    tables_meta, crs = _require(ds)
    c = _lock_collar(db, ds, hole)
    if c is None:
        raise KeyError(hole)
    rev = _revision(db, ds, hole)
    if body.base_revision != rev:
        raise ConflictError(f"Hole {hole} was changed meanwhile (revision {rev}, you edited {body.base_revision}); reload and retry")
    if body.collar is None and body.surveys is None and not body.intervals:
        raise EditError("Nothing to change")
    parts = list(body.intervals or {}) if body.intervals else []
    before = _snapshot(db, c, parts, surveys=body.surveys is not None)
    _apply(db, ds, c, body, tables_meta)
    db.flush()
    issues, updated = _refresh_hole(db, ds, c, crs)
    after = _snapshot(db, c, parts, surveys=body.surveys is not None)
    keep = ({"collar"} if body.collar is not None else set()) | ({"surveys"} if body.surveys is not None else set()) | ({"intervals"} if parts else set())
    before = {k: v for k, v in before.items() if k in keep}
    after = {k: v for k, v in after.items() if k in keep}
    return _finish(db, project, ds, hole, "update", rev + 1, body.reason, before, after, issues, updated)


def create_hole(db: Session, project: Project, ds: Dataset, body: HoleCreateIn) -> dict:
    tables_meta, crs = _require(ds)
    if db.scalar(select(BoreholeCollar.id).where(BoreholeCollar.dataset_id == ds.id, BoreholeCollar.hole_id == body.hole_id)):
        raise ConflictError(f"Hole {body.hole_id} already exists")
    k = body.collar
    c = BoreholeCollar(dataset_id=ds.id, hole_id=body.hole_id, x=k.x, y=k.y, z=k.z, total_depth=k.total_depth, azimuth=k.azimuth,
                       dip=k.dip, properties=k.properties or {}, desurvey={"method": METHOD, "step": 5.0})
    db.add(c)
    db.flush()
    _apply(db, ds, c, HoleEditIn(reason=body.reason, base_revision=0, surveys=body.surveys, intervals=body.intervals), tables_meta)
    db.flush()
    issues, updated = _refresh_hole(db, ds, c, crs)
    return _finish(db, project, ds, body.hole_id, "create", _revision(db, ds, body.hole_id) + 1, body.reason, None,
                   _snapshot(db, c), issues, updated)


def delete_hole(db: Session, project: Project, ds: Dataset, hole: str, reason: str, base_revision: int) -> dict:
    _tables, _crs = _require(ds)
    c = _lock_collar(db, ds, hole)
    if c is None:
        raise KeyError(hole)
    rev = _revision(db, ds, hole)
    if base_revision != rev:
        raise ConflictError(f"Hole {hole} was changed meanwhile (revision {rev}); reload and retry")
    before = _snapshot(db, c)
    n_logs = db.scalar(select(func.count()).select_from(BoreholeLog).where(BoreholeLog.collar_id == c.id))
    if n_logs:
        before["logs_deleted"] = n_logs
    der = (ds.metadata_ or {}).get("derived", {})
    updated = []
    for lid in [der.get("collars"), der.get("traces"), *der.get("intervals", {}).values()]:
        if _replace_features(db, lid, hole, [], CRS.from_wkt(ds.crs_wkt)):
            updated.append(lid)
    db.delete(c)
    db.flush()
    return _finish(db, project, ds, hole, "delete", rev + 1, reason, before, None, [], updated)


def history(db: Session, ds: Dataset, hole: str | None = None, limit: int = 200) -> list[dict]:
    q = select(BoreholeEdit).where(BoreholeEdit.dataset_id == ds.id)
    if hole:
        q = q.where(BoreholeEdit.hole_id == hole)
    return [{"id": e.id, "hole_id": e.hole_id, "action": e.action, "revision": e.revision, "reason": e.reason, "user": e.user_email,
             "at": e.created_at.isoformat(), "run_id": str(e.run_id) if e.run_id else None, "before": e.before, "after": e.after}
            for e in db.scalars(q.order_by(BoreholeEdit.id.desc()).limit(min(max(limit, 1), 2000)))]

