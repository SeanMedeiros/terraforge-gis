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


def _model_npz(ds: Dataset):
    import numpy as np

    from ..services.importers import _dataset_dir

    if ds.kind != "em_model":
        raise HTTPException(422, "Not an EM 1-D model")
    return np.load(_dataset_dir(ds.id) / "em_model.npz")


@router.get("/api/datasets/{dataset_id}/em/model")
def em_model(line: str | None = None, ds: Dataset = Depends(get_dataset)):
    """1-D models of one line (default the first), in along-line order: σ (S/m) per layer, χ², data and predictions, and the
    inverted uniform susceptibility per sounding (SI) when it was inverted (otherwise null)."""
    import math

    import numpy as np

    z = _model_npz(ds)
    lines = sorted(set(z["line"].tolist()))
    ln = line if line is not None else lines[0]
    if ln not in lines:
        raise HTTPException(404, f"No line {ln}")
    sel = np.flatnonzero(z["line"] == ln)

    def clean(a, nd=6):
        return [[None if not math.isfinite(v) else round(float(v), nd) for v in row] for row in np.atleast_2d(a)]

    return {"line": ln, "lines": lines, "distance": z["distance"][sel].round(3).tolist(), "station": z["station"][sel].tolist(),
            "x": z["x"][sel].round(3).tolist(), "y": z["y"][sel].round(3).tolist(), "tops": z["tops"].round(4).tolist(),
            "sigma": clean(z["sigma"][sel], 7), "chi2": [None if not math.isfinite(v) else round(float(v), 4) for v in z["chi2"][sel]],
            "dobs": clean(z["dobs"][sel], 10 if (ds.metadata_ or {}).get("em_model", {}).get("system") == "tdem" else 4),
            "dpred": clean(z["dpred"][sel], 10 if (ds.metadata_ or {}).get("em_model", {}).get("system") == "tdem" else 4),
            "susceptibility": ([None if not math.isfinite(v) else round(float(v), 6) for v in z["chi"][sel]] if "chi" in z.files else None),
            "segment": (z["segment"][sel].astype(int).tolist() if "segment" in z.files else [-1] * int(sel.size)),
            "meta": (ds.metadata_ or {}).get("em_model", {})}


@router.get("/api/datasets/{dataset_id}/em/model.csv")
def em_model_csv(ds: Dataset = Depends(get_dataset)):
    import numpy as np
    import pandas as pd
    from fastapi.responses import Response

    z = _model_npz(ds)
    tops = z["tops"]
    has_chi = "chi" in z.files
    rows = []
    for i in range(len(z["x"])):
        for k in range(len(tops)):
            rows.append((z["line"][i], z["station"][i], z["x"][i], z["y"][i], z["distance"][i], k + 1, tops[k],
                         tops[k + 1] if k + 1 < len(tops) else np.nan, z["sigma"][i, k], 1 / z["sigma"][i, k], z["chi2"][i])
                        + ((z["chi"][i],) if has_chi else ()))
    df = pd.DataFrame(rows, columns=["line", "station", "x", "y", "distance_m", "layer", "top_m", "bottom_m", "sigma_S_m", "rho_ohm_m", "chi2"]
                      + (["susceptibility_SI"] if has_chi else []))
    meta = (ds.metadata_ or {}).get("em_model", {})
    head = f"# TerraForge GIS EM 1-D models ({meta.get('system', '').upper()}, {meta.get('settings', {}).get('engine', '')}); CRS {ds.crs_name}; bottom of the last layer = half-space\n"
    name = "".join(c if c.isalnum() or c in "-_" else "_" for c in ds.name)
    return Response(head + df.to_csv(index=False), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{name}.csv"'})
