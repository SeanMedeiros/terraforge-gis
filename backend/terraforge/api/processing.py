from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth import authorize_project
from ..db import get_db
from ..models import ProcessingRun, Project
from ..processing.base import OperationValidationError
from ..processing.jobs import get_runner
from ..processing.registry import get_operation, list_operations
from ..schemas import JobRequest
from ..services.provenance import run_to_dict
from .deps import get_project, parse_uuid

router = APIRouter(tags=["processing"])


@router.get("/api/processing/operations")
def operations():
    return list_operations()


@router.post("/api/projects/{project_id}/jobs/validate")
def validate_job(body: JobRequest, project: Project = Depends(get_project), db: Session = Depends(get_db)):
    try:
        op = get_operation(body.operation)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    from ..models import Dataset

    try:
        p = op.Params.model_validate(body.parameters)
        resolved = {}
        for spec in op.inputs:
            if spec.optional and not body.inputs.get(spec.name):
                continue
            ds = db.get(Dataset, parse_uuid(body.inputs.get(spec.name, ""), spec.name))
            if ds is None or ds.project_id != project.id or ds.kind != spec.kind:
                raise OperationValidationError(f"Input '{spec.name}' must be a {spec.kind} dataset of this project")
            resolved[spec.name] = ds
        warnings = op.validate(resolved, p)
    except OperationValidationError as exc:
        return {"valid": False, "errors": [str(exc)], "warnings": []}
    except Exception as exc:  # pydantic validation
        return {"valid": False, "errors": [str(exc)], "warnings": []}
    return {"valid": True, "errors": [], "warnings": warnings}


@router.post("/api/projects/{project_id}/jobs", status_code=202)
def submit(body: JobRequest, project: Project = Depends(get_project), db: Session = Depends(get_db)):
    try:
        run, _ = get_runner().prepare(db, project, body.operation, body.inputs, body.parameters)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    except OperationValidationError as exc:
        raise HTTPException(422, str(exc)) from exc
    get_runner().submit(run.id)
    return run_to_dict(run)


@router.get("/api/projects/{project_id}/jobs")
def list_jobs(limit: int = 100, project: Project = Depends(get_project), db: Session = Depends(get_db)):
    rows = db.scalars(
        select(ProcessingRun).where(ProcessingRun.project_id == project.id).order_by(ProcessingRun.created_at.desc()).limit(min(limit, 1000))
    ).all()
    return [run_to_dict(r) for r in rows]


@router.get("/api/jobs/{run_id}")
def get_job(run_id: str, request: Request, db: Session = Depends(get_db)):
    r = db.get(ProcessingRun, parse_uuid(run_id, "run id"))
    if r is None or r.project_id is None:
        raise HTTPException(404, "Run not found")
    authorize_project(request, db, r.project_id)
    return run_to_dict(r)
