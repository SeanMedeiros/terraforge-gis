"""Block model API: field arrays for the 3-D viewer, swath plots, cut-off curves and downloads (read-only)."""

from __future__ import annotations

import io
from typing import Literal

import numpy as np
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse, Response, StreamingResponse

from ..models import Dataset
from ..services.storage import abs_from_data
from .deps import get_dataset

router = APIRouter(tags=["block models"])

VIEW_FIELDS = ("estimate", "kriging_variance", "slope", "efficiency", "n_samples", "n_holes", "mean_distance", "weight_sum", "model_unit")
INT_FIELDS = ("n_samples", "n_holes", "model_unit")


def _fields(ds: Dataset) -> list[str]:
    """Value fields of a block model, in order (from its metadata; older models: the kriging fields)."""
    meta = (ds.metadata_ or {}).get("block_model", {})
    names = [f["name"] for f in meta.get("fields", []) if f["name"] != "in_domain"]
    return names or [f for f in VIEW_FIELDS if f != "model_unit"] + ["model_unit"]


def _load(ds: Dataset):
    if ds.kind != "block_model":
        raise HTTPException(400, "Not a block model")
    return np.load(abs_from_data(ds.storage_path))


def _centres_axis(b, axis: int) -> np.ndarray:
    o, s, sh = b["origin"], b["size"], b["shape"]
    return o[axis] + (np.arange(int(sh[axis])) + 0.5) * s[axis]


@router.get("/api/datasets/{dataset_id}/blockmodel/field.bin")
def field_bin(field: str = Query("estimate"), ds: Dataset = Depends(get_dataset)):
    """One float32 per block (little-endian, x fastest, then y, then z); NaN = not estimated / outside the domain."""
    allowed = _fields(ds)
    if field not in allowed:
        raise HTTPException(422, f"field must be one of {', '.join(allowed)}")
    b = _load(ds)
    if field not in b.files:
        raise HTTPException(404, f"No field {field!r} in this block model")
    a = b[field].astype("<f4")
    if field in INT_FIELDS:
        a = np.where(b["in_domain"] > 0, a, np.nan).astype("<f4")
    return Response(a.tobytes(), media_type="application/octet-stream", headers={"Cache-Control": "no-store"})


@router.get("/api/datasets/{dataset_id}/blockmodel/samples")
def samples(ds: Dataset = Depends(get_dataset)):
    """The data the model was kriged from (x, y, z, value, hole) — for display and checking."""
    _load(ds)
    s = np.load(abs_from_data(ds.storage_path).parent / "samples.npz")
    holes = [str(h) for h in s["holes"]]
    return {"x": s["xyz"][:, 0].tolist(), "y": s["xyz"][:, 1].tolist(), "z": s["xyz"][:, 2].tolist(),
            "value": s["value"].tolist(), "hole": [holes[i] for i in s["hole"]]}


@router.get("/api/datasets/{dataset_id}/blockmodel/swath")
def swath(axis: Literal["x", "y", "z"] = "x", bands: int = Query(15, ge=2, le=200), ds: Dataset = Depends(get_dataset)):
    """Swath plot: mean block estimate and mean sample value in bands along an axis.

    Blocks are averaged with equal weights (equal volume); samples with equal weights (no declustering)."""
    b = _load(ds)
    a = "xyz".index(axis)
    sh = tuple(int(v) for v in b["shape"])
    est = b["estimate"].reshape(sh[::-1])  # (nz, ny, nx)
    coord = _centres_axis(b, a)
    lo, hi = float(b["origin"][a]), float(b["origin"][a] + sh[a] * b["size"][a])
    edges = np.linspace(lo, hi, bands + 1)
    s = np.load(abs_from_data(ds.storage_path).parent / "samples.npz")
    sx, sv = s["xyz"][:, a], s["value"]
    out = []
    for k in range(bands):
        sel = (coord >= edges[k]) & (coord < edges[k + 1] if k < bands - 1 else coord <= edges[k + 1])
        if a == 0:
            blk = est[:, :, sel]
        elif a == 1:
            blk = est[:, sel, :]
        else:
            blk = est[sel, :, :]
        blk = blk[np.isfinite(blk)]
        ss = (sx >= edges[k]) & ((sx < edges[k + 1]) if k < bands - 1 else (sx <= edges[k + 1]))
        out.append({"from": float(edges[k]), "to": float(edges[k + 1]), "blocks": int(blk.size),
                    "block_mean": float(blk.mean()) if blk.size else None, "samples": int(ss.sum()),
                    "sample_mean": float(sv[ss].mean()) if ss.any() else None})
    return {"axis": axis, "bands": out, "note": "Equal-weighted means; samples are not declustered."}


@router.get("/api/datasets/{dataset_id}/blockmodel/cutoff")
def cutoff(n: int = Query(25, ge=2, le=200), ds: Dataset = Depends(get_dataset)):
    """Volume and mean estimate above cut-off grades (no tonnage: density is not part of the model)."""
    b = _load(ds)
    smu = (ds.metadata_ or {}).get("block_model", {}).get("smu_support")
    if smu:
        return {"rows": [{"cutoff": r["cutoff"], "volume": r["volume"], "mean_above": r["grade"], "fraction": r["tonnage"]}
                         for r in smu["curve"]], "block_volume": float(np.prod(b["size"])), "uc": True,
                "note": "Indicator distributions corrected to SMU support (affine): recoverable volume and grade of SMUs "
                        "above each cut-off, summed over the panels (ideal selection; no information effect)."}
    ucm = (ds.metadata_ or {}).get("block_model", {}).get("uc")
    if ucm:
        return {"rows": [{"cutoff": r["cutoff"], "volume": r["volume"], "mean_above": r["grade"], "fraction": r["tonnage"]}
                         for r in ucm["curve"]], "block_volume": float(np.prod(b["size"])), "uc": True,
                "note": "Uniform conditioning: recoverable volume and grade of SMUs above each cut-off, summed over the "
                        "panels (ideal selection on true SMU grades; no information effect)."}
    ind = (ds.metadata_ or {}).get("block_model", {}).get("indicator")
    if ind:
        return {"rows": [r for r in ind["curve"] if r["fraction"] is not None], "block_volume": float(np.prod(b["size"])),
                "indicator": True,
                "note": "Indicator kriging: proportion of the estimated volume above each threshold and its mean grade, at "
                        "point support within the blocks (no change of support)."}
    est = b["estimate"]
    est = est[np.isfinite(est)].astype(float)
    if not est.size:
        return {"rows": [], "block_volume": 0}
    vol = float(np.prod(b["size"]))
    cuts = np.linspace(float(est.min()), float(np.percentile(est, 99)), n)
    rows = []
    for c in cuts:
        m = est >= c
        rows.append({"cutoff": float(c), "blocks": int(m.sum()), "volume": float(m.sum() * vol),
                     "mean_above": float(est[m].mean()) if m.any() else None, "fraction": float(m.mean())})
    return {"rows": rows, "block_volume": vol,
            "note": "Kriged estimates are smoothed: the curve is that of the estimates, not of the true blocks (support/information effect)."}


@router.get("/api/datasets/{dataset_id}/blockmodel/download/{name}")
def download(name: Literal["blocks.csv", "blocks.vti", "blocks.npz"], ds: Dataset = Depends(get_dataset)):
    b = _load(ds)
    d = abs_from_data(ds.storage_path).parent
    base = "".join(c if c.isalnum() or c in "-_" else "_" for c in ds.name)[:80] or "block_model"
    if name != "blocks.csv":
        return FileResponse(d / name, filename=f"{base}_{name}")
    o, s, sh = b["origin"], b["size"], [int(v) for v in b["shape"]]
    fields = [f for f in _fields(ds) if f in b.files]
    est = b["estimate"]
    idx = np.flatnonzero(np.isfinite(est))
    arrays = {f: b[f] for f in fields}

    def gen():
        meta = ds.metadata_.get("block_model", {})
        yield (f"# TerraForge GIS block model: {ds.name}; field {meta.get('field')} ({meta.get('unit') or 'no unit'}); "
               f"block size {s[0]:g} x {s[1]:g} x {s[2]:g} m; CRS {ds.crs_name}; estimated blocks only\n")
        yield "i,j,k,x,y,z," + ",".join(fields) + "\n"
        for start in range(0, len(idx), 20000):
            chunk = idx[start:start + 20000]
            i = chunk % sh[0]
            j = (chunk // sh[0]) % sh[1]
            k = chunk // (sh[0] * sh[1])
            buf = io.StringIO()
            cols = [i, j, k, o[0] + (i + 0.5) * s[0], o[1] + (j + 0.5) * s[1], o[2] + (k + 0.5) * s[2]] + [arrays[f][chunk] for f in fields]
            for row in zip(*cols):
                buf.write(",".join(f"{v:.6g}" if isinstance(v, (float, np.floating)) else str(int(v)) for v in row) + "\n")
            yield buf.getvalue()

    return StreamingResponse(gen(), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{base}_blocks.csv"'})
