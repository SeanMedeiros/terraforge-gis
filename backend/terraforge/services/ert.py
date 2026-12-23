"""Resistivity / IP line surveys: import, georeferencing, QC, pseudosections and inversion results.

A survey is a dataset of kind ``ert``. Its canonical tables are stored as CSV next to the preserved
original file (``electrodes.csv``: index, along-line x, elevation z, easting, northing;
``data.csv``: a, b, m, n (0-based electrode indices, -1 = pole at infinity), r (Ω), k (m), rhoa (Ω·m),
ip (mV/V), err (%), qc flags). Raw values are never altered: QC only writes flags.
An inversion produces a dataset of kind ``ert_model`` holding ``model.npz`` (core mesh, resistivity,
chargeability, coverage) and the inversion settings in its metadata.
"""

from __future__ import annotations

import math
import shutil
import uuid
from pathlib import Path
from typing import Literal

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from pydantic import BaseModel, Field, model_validator
from pyproj import CRS
from shapely.geometry import Point
from sqlalchemy.orm import Session

from ..geophysics import resistivity as rs
from ..models import Dataset, Project
from .crs_service import WGS84, parse_crs, transformer
from .importers import ImportErrorTF, _dataset_dir, _finish_vector_derived
from .inspect import upload_dir
from .provenance import record_completed_run
from .storage import abs_from_data, rel_to_data, resolve_inside, sha256_paths


class ColumnMap(BaseModel):
    a: str
    b: str | None = Field(None, description="Column of B position (empty/NaN = pole)")
    m: str
    n: str | None = None
    resistance: str | None = Field(None, description="Transfer resistance V/I (Ω)")
    rhoa: str | None = Field(None, description="Apparent resistivity (Ω·m); R is derived with the half-space factor")
    ip: str | None = Field(None, description="Chargeability (mV/V)")
    error: str | None = Field(None, description="Measurement error (%)")


class ERTImportIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    path: str = Field(..., description="File inside the upload")
    format: Literal["unified", "csv_positions"] = Field(..., description="'unified' = pyGIMLi/BERT data format; 'csv_positions' = table with A/B/M/N along-line positions")
    columns: ColumnMap | None = None
    crs: str = Field(..., description="Projected CRS of the line coordinates")
    line_start: list[float] = Field(..., min_length=2, max_length=2, description="Easting/northing of x = 0")
    azimuth: float | None = Field(None, ge=0, lt=360, description="Grid azimuth of increasing x (degrees)")
    line_end: list[float] | None = Field(None, min_length=2, max_length=2, description="Alternative to azimuth: a point on the line in the +x direction")
    elevation: Literal["file", "dem", "flat"] = Field(..., description="Electrode elevations: from the file, sampled from a DEM, or flat (0 m)")
    dem_id: str | None = None
    ip_units: Literal["mV/V", "ms", "percent"] = "mV/V"

    @model_validator(mode="after")
    def _v(self):
        if (self.azimuth is None) == (self.line_end is None):
            raise ValueError("Give either azimuth or line_end")
        if self.format == "csv_positions" and self.columns is None:
            raise ValueError("csv_positions needs a column mapping")
        if self.elevation == "dem" and not self.dem_id:
            raise ValueError("elevation = dem needs dem_id")
        return self


class ERTQCIn(BaseModel):
    max_recip_pct: float = Field(5.0, gt=0, le=100)
    max_k: float = Field(1e5, gt=0)
    rhoa_min: float = Field(0.1, gt=0)
    rhoa_max: float = Field(1e6, gt=0)


def _dir(ds_id) -> Path:
    return _dataset_dir(ds_id)


def load_tables(ds: Dataset) -> tuple[pd.DataFrame, pd.DataFrame]:
    d = _dir(ds.id)
    return pd.read_csv(d / "electrodes.csv"), pd.read_csv(d / "data.csv", keep_default_na=True)


def _ip_to_mvv(v: np.ndarray, units: str) -> tuple[np.ndarray, str | None]:
    if units == "mV/V":
        return v, None
    if units == "percent":
        return v * 10.0, None
    return v, "IP in ms (integral chargeability) kept as given; it is not converted to mV/V (instrument window dependent)."


def import_ert(db: Session, project: Project, upload_id: str, req: ERTImportIn) -> Dataset:
    crs = parse_crs(req.crs)
    if not crs.is_projected:
        raise ImportErrorTF("Line coordinates need a projected CRS (metres)")
    src = resolve_inside(upload_dir(upload_id), req.path)
    if not src.is_file():
        raise ImportErrorTF("File not found in upload")
    notes: list[str] = []
    if req.format == "unified":
        try:
            u = rs.parse_unified(src.read_text(errors="replace"))
        except rs.ERTError as exc:
            raise ImportErrorTF(f"Unified data format: {exc}") from exc
        ex, ez_file = u["electrodes"][:, 0], u["electrodes"][:, 1]
        dd = u["data"]
        a, b, m, n = dd["a"], dd["b"], dd["m"], dd["n"]
        r = dd.get("r")
        rhoa_given = dd.get("rhoa")
        ipv = dd.get("ip")
        err = dd.get("err")
    else:
        df = pd.read_csv(src, sep=None, engine="python")
        c = req.columns
        for col in [c.a, c.m] + [v for v in (c.b, c.n, c.resistance, c.rhoa, c.ip, c.error) if v]:
            if col not in df.columns:
                raise ImportErrorTF(f"Column '{col}' not found")
        pos = {k: pd.to_numeric(df[getattr(c, k)], errors="coerce").to_numpy(float) if getattr(c, k) else np.full(len(df), np.nan)
               for k in ("a", "b", "m", "n")}
        allpos = np.concatenate([p[np.isfinite(p)] for p in pos.values()])
        ex = np.unique(np.round(allpos, 6))
        idx = {round(float(v), 6): i for i, v in enumerate(ex)}
        conv = {k: np.array([idx[round(float(v), 6)] if np.isfinite(v) else -1 for v in p]) for k, p in pos.items()}
        a, b, m, n = conv["a"], conv["b"], conv["m"], conv["n"]
        ez_file = None
        r = pd.to_numeric(df[c.resistance], errors="coerce").to_numpy(float) if c.resistance else None
        rhoa_given = pd.to_numeric(df[c.rhoa], errors="coerce").to_numpy(float) if c.rhoa else None
        ipv = pd.to_numeric(df[c.ip], errors="coerce").to_numpy(float) if c.ip else None
        err = pd.to_numeric(df[c.error], errors="coerce").to_numpy(float) if c.error else None
    if len(ex) < 4:
        raise ImportErrorTF("At least four electrodes are needed")
    if np.any(a < 0) or np.any(m < 0):
        raise ImportErrorTF("A and M electrodes cannot be poles")
    try:
        k = rs.geometric_factor(ex, a, b, m, n)
    except rs.ERTError as exc:
        raise ImportErrorTF(str(exc)) from exc
    if r is None and rhoa_given is None:
        raise ImportErrorTF("Neither resistance (r) nor apparent resistivity (rhoa) is present")
    if r is None:
        r = rhoa_given / k
        notes.append("R = V/I derived from the given apparent resistivity with the flat half-space geometric factor.")
    rhoa = k * r
    if rhoa_given is not None and r is not None and req.format == "unified" and "r" in u["data"]:
        diff = np.nanmedian(np.abs(rhoa_given / rhoa - 1))
        if diff > 0.01:
            notes.append(f"Given rhoa differs from k·R by a median {diff * 100:.1f} % (file factor may include topography).")
    if ipv is not None:
        ipv, msg = _ip_to_mvv(ipv, req.ip_units)
        if msg:
            notes.append(msg)
    # georeferencing
    if req.line_end is not None:
        dxe, dye = req.line_end[0] - req.line_start[0], req.line_end[1] - req.line_start[1]
        if math.hypot(dxe, dye) < 1e-6:
            raise ImportErrorTF("line_end coincides with line_start")
        az = math.degrees(math.atan2(dxe, dye)) % 360
    else:
        az = float(req.azimuth)
    E = req.line_start[0] + ex * math.sin(math.radians(az))
    N = req.line_start[1] + ex * math.cos(math.radians(az))
    if req.elevation == "file":
        if ez_file is None:
            raise ImportErrorTF("The file has no electrode elevations; choose 'dem' or 'flat'")
        ez = ez_file
    elif req.elevation == "dem":
        dem = db.get(Dataset, uuid.UUID(req.dem_id))
        if dem is None or dem.kind != "raster" or dem.project_id != project.id:
            raise ImportErrorTF("DEM not found in this project")
        with rasterio.open(abs_from_data(dem.storage_path)) as s:
            dcrs = CRS.from_wkt(s.crs.to_wkt())
            X, Y = (E, N) if dcrs == crs else transformer(crs, dcrs).transform(E, N)
            ez = np.array([v[0] for v in s.sample(zip(X, Y), masked=True)], dtype=float)
            nod = s.nodata
        if nod is not None:
            ez = np.where(np.isclose(ez, nod), np.nan, ez)
        if not np.all(np.isfinite(ez)):
            raise ImportErrorTF("Some electrodes fall outside the DEM or on NoData")
        notes.append(f"Electrode elevations sampled from DEM '{dem.name}' (nearest cell).")
    else:
        ez = np.zeros_like(ex)
        notes.append("Flat line assumed (all electrodes at 0 m); no topography in the inversion.")
    ds = Dataset(id=uuid.uuid4(), project_id=project.id, name=req.name, kind="ert", data_status="raw", source_format=req.format,
                 crs_wkt=crs.to_wkt(), crs_epsg=crs.to_epsg(min_confidence=90), crs_name=crs.name, crs_origin="user_assigned",
                 feature_count=int(len(r)))
    d = _dir(ds.id)
    (d / "source").mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, d / "source" / src.name)
    ds.source_filename = src.name
    ds.source_sha256 = sha256_paths([d / "source" / src.name])
    ds.source_path = rel_to_data(d / "source" / src.name)
    pd.DataFrame({"index": np.arange(len(ex)), "x": ex, "z": ez, "easting": E, "northing": N}).to_csv(d / "electrodes.csv", index=False)
    types = rs.classify(ex, a, b, m, n)
    md = rs.median_depth(ex, a, b, m, n)
    pd.DataFrame({"a": a, "b": b, "m": m, "n": n, "r": r, "k": k, "rhoa": rhoa, "ip": ipv if ipv is not None else np.nan,
                  "err": err if err is not None else np.nan, "type": types, "pseudo_x": rs.pseudo_x(ex, a, b, m, n),
                  "median_depth": md, "flags": ""}).to_csv(d / "data.csv", index=False)
    lon, lat = transformer(crs, WGS84).transform(E, N)
    ds.bounds_native = [float(E.min()), float(N.min()), float(E.max()), float(N.max())]
    ds.bounds_wgs84 = [float(min(lon)), float(min(lat)), float(max(lon)), float(max(lat))]
    spacing = float(np.median(np.diff(np.sort(ex))))
    tcount: dict[str, int] = {}
    for t in types:
        tcount[t] = tcount.get(t, 0) + 1
    ds.metadata_ = {
        "ert": {"n_electrodes": int(len(ex)), "n_data": int(len(r)), "spacing_m": spacing, "length_m": float(ex.max() - ex.min()),
                "arrays": tcount, "has_ip": ipv is not None, "ip_units": "mV/V" if req.ip_units != "ms" else "ms",
                "line": {"start": req.line_start, "azimuth_grid_deg": az, "elevation": req.elevation, "dem_id": req.dem_id},
                "conventions": {"electrodes": "0-based indices, -1 = pole at infinity", "r": "V/I (Ω)", "rhoa": "k·R, flat half-space k",
                                "ip": "mV/V"},
                "max_median_depth_m": float(np.nanmax(md)), "import_notes": notes},
    }
    db.add(ds)
    db.flush()
    run = record_completed_run(db, project_id=project.id, operation="import.ert", operation_version="1.0",
                               parameters={"upload_id": upload_id, **req.model_dump()}, inputs=[], outputs=[str(ds.id)], warnings=notes,
                               message=f"Imported {len(ex)} electrodes, {len(r)} quadripoles")
    ds.produced_by_run_id = run.id
    # electrodes as a map layer
    gdf = gpd.GeoDataFrame({"electrode": np.arange(len(ex)) + 1, "x_line_m": ex, "elevation_m": ez, "line": req.name},
                           geometry=[Point(e, n_) for e, n_ in zip(E, N)], crs=crs)
    el = Dataset(id=uuid.uuid4(), project_id=project.id, kind="vector", data_status="raw", name=f"{req.name} — electrodes", source_format="derived")
    el = _finish_vector_derived(db, project, el, gdf, crs, "inherited", run.id, {"ert_dataset": str(ds.id), "role": "electrodes"})
    meta = dict(ds.metadata_)
    meta["ert"] = {**meta["ert"], "electrodes_layer": str(el.id)}
    ds.metadata_ = meta
    db.commit()
    db.refresh(ds)
    return ds


def run_qc(db: Session, ds: Dataset, body: ERTQCIn) -> dict:
    el, dat = load_tables(ds)
    q = rs.qc(dat.a, dat.b, dat.m, dat.n, dat.r.to_numpy(float), dat.k.to_numpy(float), dat.ip.to_numpy(float),
              max_k=body.max_k, max_recip_pct=body.max_recip_pct, rhoa_range=(body.rhoa_min, body.rhoa_max))
    dat["flags"] = [";".join(f) for f in q.flags]
    dat["reciprocal_error_pct"] = q.reciprocal_error
    dat.to_csv(_dir(ds.id) / "data.csv", index=False)
    run = record_completed_run(db, project_id=ds.project_id, operation="ert.qc", operation_version="1.0", parameters=body.model_dump(),
                               inputs=[str(ds.id)], outputs=[], message=f"QC: {q.summary['n_flagged']} of {q.summary['n_data']} flagged")
    meta = dict(ds.metadata_ or {})
    meta["ert"] = {**meta["ert"], "qc": q.summary | {"run_id": str(run.id)}}
    ds.metadata_ = meta
    db.commit()
    return meta["ert"]["qc"]


def pseudosection(ds: Dataset) -> dict:
    el, dat = load_tables(ds)
    clean = lambda s: [None if not (isinstance(v, (int, float)) and math.isfinite(v)) else float(v) for v in s]  # noqa: E731
    return {"x": clean(dat.pseudo_x), "depth": clean(dat.median_depth), "rhoa": clean(dat.rhoa), "ip": clean(dat.ip), "r": clean(dat.r),
            "type": dat["type"].astype(str).tolist(), "flags": dat["flags"].fillna("").astype(str).tolist(),
            "reciprocal_error_pct": clean(dat.get("reciprocal_error_pct", pd.Series([np.nan] * len(dat)))),
            "electrodes": {"x": clean(el.x), "z": clean(el.z)}, "has_ip": bool((ds.metadata_ or {}).get("ert", {}).get("has_ip"))}


def model_payload(ds: Dataset) -> dict:
    z = np.load(_dir(ds.id) / "model.npz")
    meta = (ds.metadata_ or {}).get("ert_model", {})

    def grid(a):
        return [[None if not math.isfinite(v) else round(float(v), 6) for v in row] for row in a]

    out = {"x_nodes": z["x_nodes"].round(4).tolist(), "z_nodes": z["z_nodes"].round(4).tolist(), "rho": grid(z["rho"]),
           "coverage": grid(z["coverage"]), "eta": grid(z["eta"]) if "eta" in z.files else None,
           "electrodes": {"x": z["ex"].round(4).tolist(), "z": z["ez"].round(4).tolist()},
           "observed_rhoa": z["obs_rhoa"].round(6).tolist(), "predicted_rhoa": z["pred_rhoa"].round(6).tolist(),
           "pseudo_x": z["pseudo_x"].round(4).tolist(), "median_depth": z["median_depth"].round(4).tolist(), "meta": meta,
           "doi_index": grid(z["doi_index"]) if "doi_index" in z.files else None,
           "rho_baseline": grid(z["rho_baseline"]) if "rho_baseline" in z.files else None,
           "change": grid(z["change"]) if "change" in z.files else None,
           "doi_depth": [None if not math.isfinite(v) else round(float(v), 4) for v in z["doi_depth"]] if "doi_depth" in z.files else None}
    return out


def model_csv(ds: Dataset) -> str:
    z = np.load(_dir(ds.id) / "model.npz")
    meta = (ds.metadata_ or {}).get("ert_model", {})
    line = meta.get("line", {})
    az = math.radians(line.get("azimuth_grid_deg", 0.0))
    st = line.get("start", [0.0, 0.0])
    xc = (z["x_nodes"][:-1] + z["x_nodes"][1:]) / 2
    zc = (z["z_nodes"][:-1] + z["z_nodes"][1:]) / 2
    X, Z = np.meshgrid(xc, zc)
    rows = {"x_line_m": X.ravel(), "elevation_m": Z.ravel(), "easting": st[0] + X.ravel() * math.sin(az), "northing": st[1] + X.ravel() * math.cos(az),
            "resistivity_ohm_m": z["rho"].ravel(), "coverage_log10": z["coverage"].ravel()}
    if "eta" in z.files:
        rows["chargeability_mV_V"] = z["eta"].ravel() * 1000
    if "doi_index" in z.files:
        rows["doi_index"] = z["doi_index"].ravel()
    if "change" in z.files:
        rows["baseline_resistivity_ohm_m"] = z["rho_baseline"].ravel()
        rows["change_pct"] = z["change"].ravel()
    df = pd.DataFrame(rows).dropna(subset=["resistivity_ohm_m"])
    head = f"# TerraForge GIS inverted resistivity model ({meta.get('settings', {}).get('engine', '')}); CRS {meta.get('crs_name', '')}; cell centres\n"
    return head + df.to_csv(index=False)


__all__ = ["ERTImportIn", "ERTQCIn", "import_ert", "run_qc", "pseudosection", "model_payload", "model_csv", "load_tables"]


def model3d_payload(ds: Dataset) -> dict:
    """3-D model: cell values as flat lists (x fastest, then y, then z ascending; null = above the surface)."""
    z = np.load(_dir(ds.id) / "model3d.npz")
    meta = (ds.metadata_ or {}).get("ert_model3d", {})

    def flat(a, nd=5):
        return [None if not math.isfinite(v) else round(float(v), nd) for v in a.ravel()]

    nz, ny, nx = z["rho"].shape
    el = z["electrodes"]
    return {"origin": z["origin"].round(4).tolist(), "size": z["size"].round(4).tolist(), "shape": [nx, ny, nz],
            "rho": flat(z["rho"]), "coverage": flat(z["coverage"], 3),
            "electrodes": {"e": el[:, 0].round(3).tolist(), "n": el[:, 1].round(3).tolist(), "z": el[:, 2].round(3).tolist()},
            "observed_rhoa": z["obs_rhoa"].round(6).tolist(), "predicted_rhoa": z["pred_rhoa"].round(6).tolist(),
            "line": z["line"].tolist(), "meta": meta}


def model3d_vti(ds: Dataset) -> bytes:
    return (_dir(ds.id) / "model3d.vti").read_bytes()


def model3d_csv(ds: Dataset) -> str:
    z = np.load(_dir(ds.id) / "model3d.npz")
    meta = (ds.metadata_ or {}).get("ert_model3d", {})
    nz, ny, nx = z["rho"].shape
    o, s = z["origin"], z["size"]
    Z, Y, X = np.meshgrid(o[2] + (np.arange(nz) + 0.5) * s[2], o[1] + (np.arange(ny) + 0.5) * s[1], o[0] + (np.arange(nx) + 0.5) * s[0], indexing="ij")
    df = pd.DataFrame({"easting": X.ravel(), "northing": Y.ravel(), "elevation_m": Z.ravel(), "resistivity_ohm_m": z["rho"].ravel(),
                       "coverage_log10": z["coverage"].ravel()}).dropna(subset=["resistivity_ohm_m"])
    head = f"# TerraForge GIS 3-D resistivity model ({meta.get('settings', {}).get('engine', '')}); CRS {meta.get('crs_name', '')}; cell centres\n"
    return head + df.to_csv(index=False)
