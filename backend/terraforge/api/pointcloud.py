"""Point-cloud API: metadata, binary preview for the 3-D viewer, original file download."""

from __future__ import annotations

import struct

import numpy as np
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse, Response

from ..models import Dataset
from ..services.importers import _dataset_dir
from ..services.storage import abs_from_data
from .deps import get_dataset

router = APIRouter(tags=["pointcloud"])


def _need(ds: Dataset) -> dict:
    if ds.kind != "pointcloud":
        raise HTTPException(400, "Not a point cloud")
    return ds.metadata_["pointcloud"]


@router.get("/api/datasets/{dataset_id}/pointcloud/preview.bin")
def preview(max_points: int = Query(1_500_000, ge=1000, le=1_500_000), ds: Dataset = Depends(get_dataset)):
    """Little-endian binary: uint32 n, float64 offset x, offset y, then n×float32 x, y, z (x, y relative to the offset),
    n×uint8 classification, n×uint16 intensity, n×uint8 return number. A reproducible uniform subset of the cloud."""
    _need(ds)
    p = np.load(_dataset_dir(ds.id) / "preview.npz")
    n = len(p["x"])
    sel = np.arange(n) if n <= max_points else np.sort(np.random.default_rng(1).choice(n, max_points, replace=False))
    m = len(sel)
    parts = [struct.pack("<Idd", m, float(p["offset"][0]), float(p["offset"][1]))]
    parts += [p[k][sel].astype("<f4").tobytes() for k in ("x", "y", "z")]
    parts += [p["classification"][sel].astype(np.uint8).tobytes(), p["intensity"][sel].astype("<u2").tobytes(), p["return_number"][sel].astype(np.uint8).tobytes()]
    return Response(b"".join(parts), media_type="application/octet-stream", headers={"Cache-Control": "no-store"})


@router.get("/api/datasets/{dataset_id}/pointcloud/download")
def download(ds: Dataset = Depends(get_dataset)):
    pc = _need(ds)
    path = abs_from_data(ds.storage_path)
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in ds.name)
    return FileResponse(path, media_type="application/octet-stream", filename=f"{safe}.{'laz' if pc.get('format') == 'LAZ' or path.suffix == '.laz' else 'las'}")
