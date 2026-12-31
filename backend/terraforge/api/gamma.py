"""Gamma-ray spectra API: mean spectra, NASVD components and individual raw/cleaned spectra of a spectral run."""

from __future__ import annotations

import math

import numpy as np
from fastapi import APIRouter, Depends, HTTPException

from ..models import Dataset
from .deps import get_dataset

router = APIRouter(tags=["radiometrics"])


def _r(a, d=5):
    return [None if not math.isfinite(float(v)) else round(float(v), d) for v in np.asarray(a).ravel()]


@router.get("/api/datasets/{dataset_id}/gamma/spectra")
def gamma_spectra(sample: int | None = None, ds: Dataset = Depends(get_dataset)):
    """Mean raw and cleaned spectra (cps per channel), windows, NASVD singular values/explained fraction/components, and one
    stored spectrum (raw and cleaned): ``sample`` is its position among the stored spectra (default: the one nearest the
    median total count)."""
    from ..services.importers import _dataset_dir

    if not (ds.metadata_ or {}).get("gamma_spectral"):
        raise HTTPException(422, "Not the output of a spectral processing run")
    path = _dataset_dir(ds.id) / "gamma_spectra.npz"
    if not path.exists():
        raise HTTPException(404, "Spectra file missing")
    z = np.load(path)
    n = len(z["sample_index"])
    if sample is None:
        tot = z["raw"].sum(axis=1)
        sample = int(np.argmin(np.abs(tot - np.median(tot))))
    if not 0 <= sample < n:
        raise HTTPException(422, f"sample must be between 0 and {n - 1}")
    k = int(z["n_components"])
    return {
        "energy_kev": _r(z["energy"], 2), "mean_raw": _r(z["mean_raw"]), "mean_clean": _r(z["mean_clean"]),
        "windows": {str(w): [float(a), float(b)] for w, (a, b) in zip(z["window_names"], z["windows"])},
        "nasvd": {"n_components": k, "singular_values": _r(z["singular_values"][:64], 4), "explained": _r(z["explained"][:64], 7),
                  "components": [_r(c, 5) for c in z["components"][: max(k, 4)]]},
        "n_stored": n, "sample": sample, "fid": int(z["sample_fid"][sample]),
        "raw": _r(z["raw"][sample], 4), "clean": _r(z["clean"][sample], 4),
        "summary": ds.metadata_["gamma_spectral"],
    }
