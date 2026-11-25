"""Electromagnetic survey API: soundings (decays / frequency responses) and multi-channel profiles."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Dataset
from ..services import em as es
from ..services.geophysics import GeophysicsError
from .deps import get_dataset

router = APIRouter(tags=["electromagnetics"])


@router.get("/api/datasets/{dataset_id}/em/sounding")
def sounding(fid: int, ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    try:
        return es.sounding(db, ds, fid)
    except GeophysicsError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/api/datasets/{dataset_id}/em/profile")
def profile(line: str | None = None, ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    try:
        return es.line_profile(db, ds, line)
    except GeophysicsError as exc:
        raise HTTPException(422, str(exc)) from exc
