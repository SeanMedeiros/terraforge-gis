"""Import of LAS downhole logs into a borehole dataset, and access to the stored curves.

Every LAS file is copied unchanged to ``datasets/<borehole dataset>/logs/<log set>/`` with its SHA-256; the import
is a recorded processing run (``import.las_logs``) whose parameters hold the per-file hole assignment, depth unit
and depth offset, so the stored depths can always be traced back to the file.
"""

from __future__ import annotations

import math
import shutil
from pathlib import Path
from typing import Literal

import numpy as np
from pydantic import BaseModel, Field
from sqlalchemy import delete, insert, select
from sqlalchemy.orm import Session

from ..geology.welllogs import LasError, depth_offset_hint, inspect_las, match_hole, read_log
from ..models import BoreholeCollar, BoreholeLog, Dataset, Project
from .importers import ImportErrorTF, _dataset_dir
from .inspect import upload_dir
from .provenance import record_completed_run
from .storage import resolve_inside, safe_filename, sha256_file

LOG_SET_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,63}$"
MAX_FILES = 500


class LasFileIn(BaseModel):
    path: str
    hole_id: str
    # log depth − offset = measured depth from the collar (m); e.g. 0.8 for a rig floor 0.8 m above the collar
    depth_offset_m: float = Field(..., ge=-1000, le=1000)
    depth_unit: Literal["m", "ft"] | None = Field(None, description="Only when the file states no depth unit")
    curves: list[str] | None = Field(None, description="Subset of curve mnemonics (default: all)")


class LasImportIn(BaseModel):
    log_set: str = Field(..., pattern=LOG_SET_PATTERN, description="Name grouping the curves of this import (e.g. a logging run)")
    files: list[LasFileIn] = Field(..., min_length=1, max_length=MAX_FILES)
    extra_nulls: list[float] = Field(default_factory=list, max_length=20)
    replace: bool = False


def _las_files(d: Path) -> list[Path]:
    return sorted(p for p in (d / "files").rglob("*") if p.is_file() and p.suffix.lower() == ".las")


def inspect_upload(db: Session, ds: Dataset, upload_id: str) -> dict:
    d = upload_dir(upload_id)
    holes = {c.hole_id: c.total_depth for c in db.scalars(select(BoreholeCollar).where(BoreholeCollar.dataset_id == ds.id))}
    out, errors = [], []
    for p in _las_files(d):
        rel = str(p.relative_to(d))
        try:
            s = inspect_las(p)
        except LasError as exc:
            errors.append({"path": rel, "error": str(exc)})
            continue
        hole, how = match_hole(s, list(holes))
        out.append({
            "path": rel, "file": p.name, "version": s.version, "wrapped": s.wrapped, "well": s.well,
            "index": {"mnemonic": s.index_mnemonic, "unit": s.index_unit}, "depth_unit": s.depth_unit,
            "start": s.start, "stop": s.stop, "step": s.step, "null": s.null_value, "samples": s.n_samples,
            "curves": [c.__dict__ for c in s.curves], "params": s.params, "depth_reference_hint": depth_offset_hint(s),
            "suggested_hole": hole, "match": how, "hole_total_depth": holes.get(hole) if hole else None,
            "other": s.other, "warnings": s.warnings,
        })
    if not out and not errors:
        raise ImportErrorTF("The upload contains no .las files")
    return {"files": out, "errors": errors, "holes": sorted(holes)}


def import_logs(db: Session, project: Project, ds: Dataset, upload_id: str, req: LasImportIn) -> dict:
    if ds.kind != "boreholes":
        raise ImportErrorTF("Logs can only be added to a borehole dataset")
    d = upload_dir(upload_id)
    collars = {c.hole_id: c for c in db.scalars(select(BoreholeCollar).where(BoreholeCollar.dataset_id == ds.id))}
    meta = dict(ds.metadata_ or {})
    sets = dict(meta.get("logs", {}))
    if req.log_set in sets and not req.replace:
        raise ImportErrorTF(f"Log set {req.log_set!r} already exists; choose another name or replace it")
    names = [safe_filename(Path(f.path).name) for f in req.files]
    if len(set(names)) != len(names):
        raise ImportErrorTF("Two files with the same name in one log set")

    parsed = []
    for f in req.files:
        if f.hole_id not in collars:
            raise ImportErrorTF(f"{Path(f.path).name}: drillhole {f.hole_id!r} is not in this dataset")
        p = resolve_inside(d, f.path)
        if not p.is_file():
            raise ImportErrorTF(f"File not found in upload: {f.path}")
        try:
            md, curves, summary, warnings = read_log(p, depth_unit=f.depth_unit, depth_offset_m=f.depth_offset_m,
                                                     curves=f.curves, extra_nulls=req.extra_nulls)
        except LasError as exc:
            raise ImportErrorTF(str(exc)) from exc
        td = collars[f.hole_id].total_depth
        if md[-1] > td + 1e-6:
            n = int((md > td + 1e-6).sum())
            warnings.append(f"{n} samples below the recorded total depth ({td:g} m); kept, but not placed along the trace")
        hint = depth_offset_hint(summary)
        if hint.get("datum_minus_ground_m") not in (None, 0) and abs(hint["datum_minus_ground_m"] - f.depth_offset_m) > 0.01:
            warnings.append(f"Header suggests the depth datum is {hint['datum_minus_ground_m']:g} m above ground "
                            f"(reference {hint.get('reference') or '?'}); the stated offset is {f.depth_offset_m:g} m")
        parsed.append((f, p, md, curves, summary, warnings))

    # ---- store (replacing the log set if requested)
    if req.log_set in sets:
        db.execute(delete(BoreholeLog).where(BoreholeLog.dataset_id == ds.id, BoreholeLog.log_set == req.log_set))
    dest = resolve_inside(_dataset_dir(ds.id), "logs") / req.log_set
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    file_meta = []
    for f, p, md, curves, s, warnings in parsed:
        name = safe_filename(p.name)
        shutil.copy2(p, dest / name)
        file_meta.append({
            "file": name, "sha256": sha256_file(dest / name), "hole_id": f.hole_id,
            "depth_unit_source": s.depth_unit or f.depth_unit, "depth_offset_m": f.depth_offset_m,
            "index": s.index_mnemonic, "well": s.well.get("WELL", ""), "null": s.null_value, "samples": int(md.size),
            "md_range_m": [round(float(md[0]), 4), round(float(md[-1]), 4)], "curves": list(curves), "warnings": warnings,
        })
    run = record_completed_run(
        db, project_id=project.id, operation="import.las_logs", operation_version="1.0",
        parameters={"upload_id": upload_id, "dataset_id": str(ds.id), **req.model_dump(),
                    "files_stored": [{k: fm[k] for k in ("file", "sha256", "hole_id", "depth_unit_source", "depth_offset_m")} for fm in file_meta]},
        inputs=[str(ds.id)], outputs=[str(ds.id)],
        warnings=[f"{fm['file']}: {w}" for fm in file_meta for w in fm["warnings"]],
        message=f"Imported {sum(len(fm['curves']) for fm in file_meta)} curves from {len(file_meta)} LAS file(s) into log set {req.log_set}",
    )
    rows = []
    for (f, p, md, curves, s, _w), fm in zip(parsed, file_meta, strict=True):
        info = {c.mnemonic: c for c in s.curves}
        for mn, v in curves.items():
            c = info[mn]
            rows.append({
                "dataset_id": ds.id, "collar_id": collars[f.hole_id].id, "log_set": req.log_set, "mnemonic": mn[:64],
                "unit": c.unit[:64], "description": c.description[:255], "depth": [float(x) for x in md],
                "value": [float(x) for x in v], "source_file": fm["file"], "run_id": run.id,
                "properties": {"api_code": c.api_code, "depth_offset_m": f.depth_offset_m, "depth_unit_source": fm["depth_unit_source"],
                               "valid_samples": int(np.isfinite(v).sum())},
            })
    for i in range(0, len(rows), 200):
        db.execute(insert(BoreholeLog.__table__), rows[i : i + 200])
    sets[req.log_set] = {"run_id": str(run.id), "files": file_meta,
                         "curves": sorted({mn for fm in file_meta for mn in fm["curves"]})}
    meta["logs"] = sets
    ds.metadata_ = meta
    db.commit()
    return {"log_set": req.log_set, "run_id": str(run.id), "files": file_meta}


def delete_log_set(db: Session, project: Project, ds: Dataset, log_set: str) -> None:
    meta = dict(ds.metadata_ or {})
    sets = dict(meta.get("logs", {}))
    if log_set not in sets:
        raise KeyError(log_set)
    db.execute(delete(BoreholeLog).where(BoreholeLog.dataset_id == ds.id, BoreholeLog.log_set == log_set))
    shutil.rmtree(resolve_inside(_dataset_dir(ds.id), "logs") / log_set, ignore_errors=True)
    record_completed_run(db, project_id=project.id, operation="delete.las_logs", operation_version="1.0",
                         parameters={"dataset_id": str(ds.id), "log_set": log_set, "files": sets[log_set].get("files", [])},
                         inputs=[str(ds.id)], outputs=[str(ds.id)], message=f"Deleted log set {log_set}")
    sets.pop(log_set)
    meta["logs"] = sets
    ds.metadata_ = meta
    db.commit()


def _clean(vals) -> list:
    return [None if v is None or not math.isfinite(v) else v for v in vals]


def curve_catalog(db: Session, ds: Dataset) -> list[dict]:
    rows = db.execute(
        select(BoreholeLog.id, BoreholeCollar.hole_id, BoreholeLog.log_set, BoreholeLog.mnemonic, BoreholeLog.unit,
               BoreholeLog.description, BoreholeLog.source_file, BoreholeLog.properties)
        .join(BoreholeCollar, BoreholeCollar.id == BoreholeLog.collar_id)
        .where(BoreholeLog.dataset_id == ds.id).order_by(BoreholeCollar.hole_id, BoreholeLog.log_set, BoreholeLog.mnemonic)
    ).all()
    return [{"id": r.id, "hole_id": r.hole_id, "log_set": r.log_set, "mnemonic": r.mnemonic, "unit": r.unit,
             "description": r.description, "source_file": r.source_file, "valid_samples": (r.properties or {}).get("valid_samples")}
            for r in rows]


def hole_curves(db: Session, ds: Dataset, hole_id: str, mnemonics: list[str] | None = None, step: float | None = None) -> list[dict] | None:
    c = db.scalars(select(BoreholeCollar).where(BoreholeCollar.dataset_id == ds.id, BoreholeCollar.hole_id == hole_id)).first()
    if c is None:
        return None
    q = select(BoreholeLog).where(BoreholeLog.collar_id == c.id).order_by(BoreholeLog.log_set, BoreholeLog.mnemonic)
    if mnemonics:
        q = q.where(BoreholeLog.mnemonic.in_(mnemonics))
    out = []
    from ..geology.welllogs import resample_regular

    for r in db.scalars(q).all():
        md, v = np.asarray(r.depth, float), np.asarray(r.value, float)
        if step:
            md, v = resample_regular(md, v, step)
        fin = v[np.isfinite(v)]
        out.append({"id": r.id, "log_set": r.log_set, "mnemonic": r.mnemonic, "unit": r.unit, "description": r.description,
                    "source_file": r.source_file, "depth_offset_m": (r.properties or {}).get("depth_offset_m"),
                    "resampled_step_m": step, "md": [round(float(x), 4) for x in md], "value": _clean([float(x) for x in v]),
                    "min": float(fin.min()) if fin.size else None, "max": float(fin.max()) if fin.size else None})
    return out
