"""Provenance helpers: software/library versions and run records."""

from __future__ import annotations

import platform
import uuid
from functools import lru_cache
from importlib import metadata

from sqlalchemy.orm import Session

from .. import __version__
from ..models import Dataset, ProcessingRun, utcnow
from ..principal import current_actor

_LIBS = ["numpy", "scipy", "rasterio", "pyproj", "shapely", "geopandas", "pyogrio", "pandas", "simpeg", "discretize"]


@lru_cache(maxsize=1)
def library_versions() -> dict:
    out = {"python": platform.python_version()}
    for lib in _LIBS:
        try:
            out[lib] = metadata.version(lib)
        except metadata.PackageNotFoundError:
            pass
    try:
        import rasterio

        out["gdal"] = rasterio.__gdal_version__
    except Exception:
        pass
    try:
        import pyproj

        out["proj"] = pyproj.proj_version_str
    except Exception:
        pass
    return out


def software_version() -> str:
    return f"terraforge-gis {__version__}"


def record_completed_run(
    db: Session,
    *,
    project_id: uuid.UUID,
    operation: str,
    operation_version: str,
    parameters: dict,
    inputs: list[str],
    outputs: list[str],
    warnings: list[str] | None = None,
    message: str = "",
) -> ProcessingRun:
    now = utcnow()
    run = ProcessingRun(
        project_id=project_id,
        operation=operation,
        operation_version=operation_version,
        software_version=software_version(),
        library_versions=library_versions(),
        parameters=parameters,
        input_dataset_ids=inputs,
        output_dataset_ids=outputs,
        status="succeeded",
        progress=1.0,
        message=message,
        warnings=warnings or [],
        submitted_by=current_actor(),
        created_at=now,
        started_at=now,
        finished_at=now,
    )
    db.add(run)
    db.flush()
    return run


def lineage(db: Session, dataset_id: uuid.UUID, max_depth: int = 50, can_see=None) -> dict:
    """Walk the provenance graph upstream from ``dataset_id``.

    ``can_see(project_id) -> bool`` limits the walk to projects the caller may read: a duplicated project keeps
    references to runs of its source project, which are reported only as ``not_accessible`` otherwise.
    """
    seen: set[str] = set()
    runs: list[dict] = []
    datasets: dict[str, dict] = {}
    frontier = [str(dataset_id)]
    depth = 0
    while frontier and depth < max_depth:
        depth += 1
        nxt: list[str] = []
        for did in frontier:
            if did in seen:
                continue
            seen.add(did)
            ds = db.get(Dataset, uuid.UUID(did))
            if ds is None:
                datasets[did] = {"id": did, "missing": True}
                continue
            if can_see is not None and not can_see(ds.project_id):
                datasets[did] = {"id": did, "not_accessible": True}
                continue
            datasets[did] = {
                "id": did,
                "name": ds.name,
                "kind": ds.kind,
                "data_status": ds.data_status,
                "source_filename": ds.source_filename,
                "source_sha256": ds.source_sha256,
                "created_at": ds.created_at.isoformat() if ds.created_at else None,
            }
            if ds.produced_by_run_id:
                run = db.get(ProcessingRun, ds.produced_by_run_id)
                if run and can_see is not None and run.project_id != ds.project_id and not can_see(run.project_id):
                    datasets[did]["produced_by"] = "not_accessible"
                    run = None
                if run:
                    runs.append(run_to_dict(run))
                    nxt.extend(run.input_dataset_ids or [])
        frontier = nxt
    # de-duplicate runs
    uniq = {r["id"]: r for r in runs}
    return {"dataset_id": str(dataset_id), "datasets": datasets, "runs": list(uniq.values())}


def run_to_dict(run: ProcessingRun) -> dict:
    return {
        "id": str(run.id),
        "project_id": str(run.project_id) if run.project_id else None,
        "operation": run.operation,
        "operation_version": run.operation_version,
        "software_version": run.software_version,
        "library_versions": run.library_versions,
        "parameters": run.parameters,
        "input_dataset_ids": run.input_dataset_ids,
        "output_dataset_ids": run.output_dataset_ids,
        "status": run.status,
        "progress": run.progress,
        "message": run.message,
        "warnings": run.warnings,
        "error": run.error,
        "submitted_by": run.submitted_by,
        "created_at": run.created_at.isoformat() if run.created_at else None,
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
    }
