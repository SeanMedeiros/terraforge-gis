from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Dataset
from ..services.storage import abs_from_data
from ..services.tiles import CMAPS, render_raster_tile, vector_tile
from .deps import get_dataset

router = APIRouter(prefix="/api/tiles", tags=["tiles"])


def _check_zxy(z: int, x: int, y: int) -> None:
    if not (0 <= z <= 24) or not (0 <= x < 2**z) or not (0 <= y < 2**z):
        raise HTTPException(404, "Tile out of range")


@router.get("/vector/{dataset_id}/{z}/{x}/{y}.pbf")
def mvt(z: int, x: int, y: int, ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    _check_zxy(z, x, y)
    if ds.kind != "vector":
        raise HTTPException(400, "Not a vector dataset")
    data = vector_tile(db, ds.id, z, x, y)
    if not data:
        return Response(status_code=204)
    return Response(data, media_type="application/vnd.mapbox-vector-tile", headers={"Cache-Control": "no-cache"})


@router.get("/raster/{dataset_id}/{z}/{x}/{y}.png")
def raster_png(
    z: int,
    x: int,
    y: int,
    bands: str = Query("1", pattern=r"^\d+(,\d+){0,2}$"),
    vmin: str | None = None,
    vmax: str | None = None,
    cmap: str = "viridis",
    resampling: str = Query("bilinear", pattern="^(nearest|bilinear)$"),
    gamma: float = Query(1.0, gt=0.05, le=10),
    ds: Dataset = Depends(get_dataset),
):
    _check_zxy(z, x, y)
    if ds.kind != "raster":
        raise HTTPException(400, "Not a raster dataset")
    if cmap not in CMAPS:
        raise HTTPException(422, f"Unknown colormap; available: {CMAPS}")
    b = [int(v) for v in bands.split(",")]
    count = (ds.metadata_ or {}).get("count", 1)
    if any(i < 1 or i > count for i in b) or len(b) == 2:
        raise HTTPException(422, "Bands must be 1 band index or 3 (RGB) within range")
    stats = {s["band"]: s for s in (ds.metadata_ or {}).get("stats", [])}
    lo = [float(v) for v in vmin.split(",")] if vmin else [stats.get(i, {}).get("p2", 0.0) for i in b]
    hi = [float(v) for v in vmax.split(",")] if vmax else [stats.get(i, {}).get("p98", 1.0) for i in b]
    if len(lo) != len(b) or len(hi) != len(b):
        raise HTTPException(422, "vmin/vmax must have one value per band")
    png = render_raster_tile(abs_from_data(ds.storage_path), z, x, y, bands=b, vmin=lo, vmax=hi, cmap=cmap,
                             resampling=resampling, gamma=gamma)
    return Response(png, media_type="image/png", headers={"Cache-Control": "max-age=60"})


@router.get("/colormaps")
def colormaps():
    from ..services.tiles import colormap_lut

    return [{"name": n, "colors": ["#%02x%02x%02x" % tuple(c) for c in colormap_lut(n)[::32].tolist()]} for n in CMAPS]
