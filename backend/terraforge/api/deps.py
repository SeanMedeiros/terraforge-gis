from __future__ import annotations

import uuid

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from ..auth import authorize_project
from ..db import get_db
from ..models import Dataset, Project


def parse_uuid(value: str, what: str = "id") -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, f"Invalid {what}") from exc


# Every route that names a project, dataset, section or processing run resolves it through one of these
# functions, which also enforce the caller's project role (see terraforge.auth). Objects in projects the
# caller cannot see answer 404 exactly like objects that do not exist.

def get_project(project_id: str, request: Request, db: Session = Depends(get_db)) -> Project:
    p = db.get(Project, parse_uuid(project_id, "project id"))
    if p is None:
        raise HTTPException(404, "Project not found")
    authorize_project(request, db, p.id)
    return p


def get_dataset(dataset_id: str, request: Request, db: Session = Depends(get_db)) -> Dataset:
    d = db.get(Dataset, parse_uuid(dataset_id, "dataset id"))
    if d is None:
        raise HTTPException(404, "Dataset not found")
    authorize_project(request, db, d.project_id)
    return d
