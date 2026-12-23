"""Resistivity / IP API: import, QC, pseudosection, inverted model."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Dataset, Project
from ..schemas import dataset_out
from ..services import ert
from ..services.crs_service import CRSError
from ..services.importers import ImportErrorTF
from ..services.storage import StorageError
from .deps import get_dataset, get_project

router = APIRouter(tags=["resistivity"])


def _need(ds: Dataset, kind: str):
    if ds.kind != kind:
        raise HTTPException(400, f"Not a {kind} dataset")


@router.post("/api/projects/{project_id}/ert/import", status_code=201)
def import_(upload_id: str, body: ert.ERTImportIn, project: Project = Depends(get_project), db: Session = Depends(get_db)):
    try:
        ds = ert.import_ert(db, project, upload_id, body)
    except (ImportErrorTF, StorageError, CRSError, ValueError) as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc
    return dataset_out(ds)


@router.post("/api/datasets/{dataset_id}/ert/qc")
def qc(body: ert.ERTQCIn, ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    _need(ds, "ert")
    return ert.run_qc(db, ds, body)


@router.get("/api/datasets/{dataset_id}/ert/pseudosection")
def pseudo(ds: Dataset = Depends(get_dataset)):
    _need(ds, "ert")
    return ert.pseudosection(ds)


@router.get("/api/datasets/{dataset_id}/ert/model")
def model(ds: Dataset = Depends(get_dataset)):
    _need(ds, "ert_model")
    return ert.model_payload(ds)


@router.get("/api/datasets/{dataset_id}/ert/model.csv")
def model_csv(ds: Dataset = Depends(get_dataset)):
    _need(ds, "ert_model")
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in ds.name)
    return Response(ert.model_csv(ds), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{safe}.csv"'})


def _safe(ds: Dataset) -> str:
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in ds.name)


@router.get("/api/datasets/{dataset_id}/ert3d/model")
def model3d(ds: Dataset = Depends(get_dataset)):
    _need(ds, "ert_model3d")
    return ert.model3d_payload(ds)


@router.get("/api/datasets/{dataset_id}/ert3d/model.vti")
def model3d_vti(ds: Dataset = Depends(get_dataset)):
    _need(ds, "ert_model3d")
    return Response(ert.model3d_vti(ds), media_type="application/xml", headers={"Content-Disposition": f'attachment; filename="{_safe(ds)}.vti"'})


@router.get("/api/datasets/{dataset_id}/ert3d/model.csv")
def model3d_csv(ds: Dataset = Depends(get_dataset)):
    _need(ds, "ert_model3d")
    return Response(ert.model3d_csv(ds), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{_safe(ds)}.csv"'})
