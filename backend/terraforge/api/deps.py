from __future__ import annotations

import uuid

from fastapi import Depends, HTTPException
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Dataset, Project


def parse_uuid(value: str, what: str = "id") -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, f"Invalid {what}") from exc


def get_project(project_id: str, db: Session = Depends(get_db)) -> Project:
    p = db.get(Project, parse_uuid(project_id, "project id"))
    if p is None:
        raise HTTPException(404, "Project not found")
    return p


def get_dataset(dataset_id: str, db: Session = Depends(get_db)) -> Dataset:
    d = db.get(Dataset, parse_uuid(dataset_id, "dataset id"))
    if d is None:
        raise HTTPException(404, "Dataset not found")
    return d
