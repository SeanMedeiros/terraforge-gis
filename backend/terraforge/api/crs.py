from __future__ import annotations

from fastapi import APIRouter, HTTPException

from ..schemas import TransformRequest
from ..services.crs_service import CRSError, describe, parse_crs, search_crs, transform_coords

router = APIRouter(prefix="/api/crs", tags=["crs"])


@router.get("/search")
def search(q: str = "", limit: int = 50, include_deprecated: bool = False):
    return search_crs(q, min(limit, 500), include_deprecated)


@router.get("/info")
def info(code: str):
    try:
        return describe(parse_crs(code)).to_dict()
    except CRSError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/transform")
def transform(body: TransformRequest):
    """Transform coordinates (x, y[, z]) — numbers change; this is not a CRS relabel."""
    try:
        src, dst = parse_crs(body.source_crs), parse_crs(body.target_crs)
    except CRSError as exc:
        raise HTTPException(422, str(exc)) from exc
    if any(len(c) < 2 for c in body.coordinates):
        raise HTTPException(422, "Each coordinate needs at least x and y")
    xs = [c[0] for c in body.coordinates]
    ys = [c[1] for c in body.coordinates]
    try:
        ox, oy = transform_coords(src, dst, xs, ys)
    except Exception as exc:
        raise HTTPException(422, f"Transformation failed: {exc}") from exc
    from ..services.crs_service import transformer

    t = transformer(src, dst)
    return {
        "source_crs": src.name,
        "target_crs": dst.name,
        "pipeline": t.description,
        "accuracy_m": t.accuracy if t.accuracy >= 0 else None,
        "coordinates": [[x, y] for x, y in zip(ox, oy)],
    }
