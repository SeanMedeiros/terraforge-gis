"""Post-stack 2-D SEG-Y: import (segyio, LGPL-3.0-or-later), georeferencing, display rendering and filtering.

* The original SEG-Y file is preserved and checksummed; reading never modifies it.
* Coordinates come from trace headers (CDP X/Y, bytes 181/185, or source X/Y, bytes 73/77) with the
  coordinate scalar of bytes 71-72 applied as defined in SEG-Y rev 1/2 (negative = divide). The CRS is
  stated by the user; header coordinates are not reinterpreted. If the headers hold no coordinates,
  the line can be georeferenced from a start point, azimuth and trace spacing (stated).
* Display processing (band-pass, AGC, clip) is applied on the fly; saving it creates a new SEG-Y
  through the ``seismic.filter`` operation (headers copied, processing recorded).
"""

from __future__ import annotations

import io
import math
import shutil
import uuid
from typing import Literal

import geopandas as gpd
import numpy as np
import pandas as pd
from PIL import Image
from pydantic import BaseModel, Field, model_validator
from shapely.geometry import LineString
from sqlalchemy.orm import Session

from ..geophysics import seismic as sm
from ..models import Dataset, Project
from .crs_service import WGS84, parse_crs, transformer
from .importers import ImportErrorTF, _dataset_dir, _finish_vector_derived
from .inspect import upload_dir
from .provenance import record_completed_run
from .storage import rel_to_data, resolve_inside, sha256_paths

MAX_BYTES = 500 * 1024 * 1024


class SeismicImportIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    path: str
    crs: str
    coordinates: Literal["cdp", "source", "manual"] = Field(..., description="Trace-header coordinates to use, or manual georeferencing")
    line_start: list[float] | None = Field(None, min_length=2, max_length=2)
    azimuth: float | None = Field(None, ge=0, lt=360)
    trace_spacing: float | None = Field(None, gt=0)
    domain: Literal["time", "depth"] = "time"

    @model_validator(mode="after")
    def _v(self):
        if self.coordinates == "manual" and (self.line_start is None or self.azimuth is None or self.trace_spacing is None):
            raise ValueError("Manual georeferencing needs line_start, azimuth and trace_spacing")
        return self


def _segyio():
    import segyio

    return segyio


def read_headers(path) -> dict:
    segyio = _segyio()
    with segyio.open(str(path), ignore_geometry=True) as f:
        TF = segyio.TraceField
        n = f.tracecount
        ns = len(f.samples)
        dt_us = int(f.bin[segyio.BinField.Interval]) or int(f.header[0][TF.TRACE_SAMPLE_INTERVAL])
        sc = np.asarray(f.attributes(TF.SourceGroupScalar)[:], dtype=float)
        scale = np.where(sc < 0, 1.0 / np.abs(np.where(sc == 0, 1, sc)), np.where(sc > 0, sc, 1.0))
        cdpx = np.asarray(f.attributes(TF.CDP_X)[:], dtype=float) * scale
        cdpy = np.asarray(f.attributes(TF.CDP_Y)[:], dtype=float) * scale
        sx = np.asarray(f.attributes(TF.SourceX)[:], dtype=float) * scale
        sy = np.asarray(f.attributes(TF.SourceY)[:], dtype=float) * scale
        cdp = np.asarray(f.attributes(TF.CDP)[:], dtype=int)
        try:
            text = segyio.tools.wrap(f.text[0])
        except Exception:  # noqa: BLE001 - malformed textual header
            text = ""
        try:
            msys = int(f.bin[segyio.BinField.MeasurementSystem])
        except Exception:  # noqa: BLE001
            msys = 0
        fmt = int(f.format) if f.format is not None else int(f.bin[segyio.BinField.Format])
    return {"n_traces": n, "n_samples": ns, "dt_us": dt_us, "cdp_x": cdpx, "cdp_y": cdpy, "src_x": sx, "src_y": sy, "cdp": cdp,
            "scalars": sorted(set(sc.astype(int).tolist())), "text": text, "measurement_system": {0: "unknown", 1: "metres", 2: "feet"}.get(msys, str(msys)),
            "format": fmt}


def read_traces(path) -> np.ndarray:
    segyio = _segyio()
    with segyio.open(str(path), ignore_geometry=True) as f:
        return np.asarray(f.trace.raw[:], dtype=np.float32)


def import_segy(db: Session, project: Project, upload_id: str, req: SeismicImportIn) -> Dataset:
    crs = parse_crs(req.crs)
    if not crs.is_projected:
        raise ImportErrorTF("Seismic line coordinates need a projected CRS")
    src = resolve_inside(upload_dir(upload_id), req.path)
    if not src.is_file():
        raise ImportErrorTF("File not found in upload")
    if src.stat().st_size > MAX_BYTES:
        raise ImportErrorTF(f"SEG-Y larger than {MAX_BYTES // 2**20} MB")
    try:
        h = read_headers(src)
    except Exception as exc:  # noqa: BLE001 - segyio raises various errors on malformed files
        raise ImportErrorTF(f"Not a readable SEG-Y file: {exc}") from exc
    notes: list[str] = []
    if req.coordinates == "manual":
        d = np.arange(h["n_traces"]) * req.trace_spacing
        az = math.radians(req.azimuth)
        x = req.line_start[0] + d * math.sin(az)
        y = req.line_start[1] + d * math.cos(az)
        notes.append(f"Manual georeferencing: start {req.line_start}, azimuth {req.azimuth}°, spacing {req.trace_spacing} m.")
    else:
        x, y = (h["cdp_x"], h["cdp_y"]) if req.coordinates == "cdp" else (h["src_x"], h["src_y"])
        if np.all(x == 0) and np.all(y == 0):
            raise ImportErrorTF(f"The {req.coordinates.upper()} coordinate headers are all zero; use the other headers or manual georeferencing")
        if h["measurement_system"] == "feet":
            notes.append("Binary header declares feet: coordinates are used as given in the stated CRS (no conversion).")
    seg = np.hypot(np.diff(x), np.diff(y))
    if np.any(seg == 0):
        notes.append(f"{int(np.sum(seg == 0))} consecutive traces share a position.")
    dist = np.concatenate([[0.0], np.cumsum(seg)])
    ds = Dataset(id=uuid.uuid4(), project_id=project.id, name=req.name, kind="seismic", data_status="raw", source_format="SEG-Y",
                 crs_wkt=crs.to_wkt(), crs_epsg=crs.to_epsg(min_confidence=90), crs_name=crs.name, crs_origin="user_assigned",
                 feature_count=int(h["n_traces"]))
    d = _dataset_dir(ds.id)
    (d / "source").mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, d / "source" / src.name)
    ds.source_filename = src.name
    ds.source_sha256 = sha256_paths([d / "source" / src.name])
    ds.source_path = rel_to_data(d / "source" / src.name)
    ds.storage_path = rel_to_data(d / "source" / src.name)
    pd.DataFrame({"trace": np.arange(h["n_traces"]) + 1, "cdp": h["cdp"], "x": x, "y": y, "distance_m": dist}).to_csv(d / "traces.csv", index=False)
    lon, lat = transformer(crs, WGS84).transform(x, y)
    ds.bounds_native = [float(x.min()), float(y.min()), float(x.max()), float(y.max())]
    ds.bounds_wgs84 = [float(min(lon)), float(min(lat)), float(max(lon)), float(max(lat))]
    ds.metadata_ = {"seismic": {
        "n_traces": h["n_traces"], "n_samples": h["n_samples"], "dt_ms": h["dt_us"] / 1000.0, "domain": req.domain,
        "record_length": (h["n_samples"] - 1) * h["dt_us"] / 1000.0, "format_code": h["format"], "coordinate_scalars": h["scalars"],
        "coordinates": req.coordinates, "measurement_system": h["measurement_system"], "length_m": float(dist[-1]),
        "trace_spacing_median_m": float(np.median(seg)) if len(seg) else None, "cdp_range": [int(h["cdp"].min()), int(h["cdp"].max())],
        "textual_header": h["text"], "import_notes": notes, "processing": []}}
    db.add(ds)
    db.flush()
    run = record_completed_run(db, project_id=project.id, operation="import.segy", operation_version="1.0",
                               parameters={"upload_id": upload_id, **req.model_dump()}, inputs=[], outputs=[str(ds.id)], warnings=notes,
                               message=f"Imported {h['n_traces']} traces × {h['n_samples']} samples")
    ds.produced_by_run_id = run.id
    step = max(1, len(x) // 500)
    pts = list(zip(x[::step], y[::step]))
    if (x[-1], y[-1]) != pts[-1]:
        pts.append((x[-1], y[-1]))
    gdf = gpd.GeoDataFrame({"line": [req.name], "n_traces": [h["n_traces"]], "cdp_first": [int(h["cdp"][0])], "cdp_last": [int(h["cdp"][-1])],
                            "length_m": [round(float(dist[-1]), 2)]}, geometry=[LineString(pts)], crs=crs)
    lyr = Dataset(id=uuid.uuid4(), project_id=project.id, kind="vector", data_status="raw", name=f"{req.name} — line", source_format="derived")
    lyr = _finish_vector_derived(db, project, lyr, gdf, crs, "inherited", run.id, {"seismic_dataset": str(ds.id), "role": "seismic_line"})
    meta = dict(ds.metadata_)
    meta["seismic"] = {**meta["seismic"], "line_layer": str(lyr.id)}
    ds.metadata_ = meta
    db.commit()
    db.refresh(ds)
    return ds


class DisplayIn(BaseModel):
    low: float | None = Field(None, gt=0)
    high: float | None = Field(None, gt=0)
    agc_ms: float | None = Field(None, gt=0, le=5000)
    clip_pct: float = Field(99.0, gt=50, le=100)
    cmap: Literal["gray", "seismic", "RdBu_r"] = "gray"
    max_width: int = Field(1600, ge=100, le=6000)
    max_height: int = Field(1000, ge=100, le=6000)


def _path(ds: Dataset):
    from .storage import abs_from_data

    return abs_from_data(ds.storage_path)


def processed(ds: Dataset, p: DisplayIn) -> np.ndarray:
    dt = ds.metadata_["seismic"]["dt_ms"] / 1000.0
    a = read_traces(_path(ds)).astype(float)
    if p.low or p.high:
        a = sm.bandpass(a, dt, p.low, p.high)
    if p.agc_ms:
        a = sm.agc(a, dt, p.agc_ms / 1000.0)
    return a


def render_png(ds: Dataset, p: DisplayIn) -> tuple[bytes, dict]:
    from matplotlib import colormaps

    a = processed(ds, p)
    ntr, ns = a.shape
    st = max(1, math.ceil(ntr / p.max_width))
    ss = max(1, math.ceil(ns / p.max_height))
    sub = a[::st, ::ss].T  # rows = time
    lim = sm.clip_limits(a, p.clip_pct) or 1.0
    norm = np.clip((sub / lim + 1) / 2, 0, 1)
    cm = colormaps["gray_r" if p.cmap == "gray" else p.cmap]
    rgb = (cm(norm)[:, :, :3] * 255).astype(np.uint8)
    buf = io.BytesIO()
    Image.fromarray(rgb).save(buf, format="PNG", optimize=True)
    return buf.getvalue(), {"trace_step": st, "sample_step": ss, "clip": lim, "width": int(sub.shape[1]), "height": int(sub.shape[0])}


def spectrum(ds: Dataset, p: DisplayIn) -> dict:
    dt = ds.metadata_["seismic"]["dt_ms"] / 1000.0
    a = processed(ds, p)
    f, s = sm.amplitude_spectrum(a[:: max(1, a.shape[0] // 200)], dt)
    smax = float(s.max()) or 1.0
    return {"frequency_hz": [round(float(v), 4) for v in f], "amplitude_db": [round(20 * math.log10(max(v / smax, 1e-6)), 3) for v in s]}


def axes(ds: Dataset) -> dict:
    t = pd.read_csv(_dataset_dir(ds.id) / "traces.csv")
    s = ds.metadata_["seismic"]
    return {"distance_m": t.distance_m.round(3).tolist(), "cdp": t.cdp.tolist(), "dt_ms": s["dt_ms"], "n_samples": s["n_samples"], "domain": s["domain"]}


def write_filtered(ds: Dataset, p: DisplayIn, out_path) -> None:
    """Copy the SEG-Y (headers unchanged) with processed traces as IEEE float32."""
    segyio = _segyio()
    a = processed(ds, p).astype(np.float32)
    src = _path(ds)
    with segyio.open(str(src), ignore_geometry=True) as f:
        spec = segyio.tools.metadata(f)
        spec.format = 5
        with segyio.create(str(out_path), spec) as g:
            g.text[0] = f.text[0]
            g.bin = f.bin
            g.bin.update(format=5)
            for i in range(f.tracecount):
                g.header[i] = f.header[i]
                g.trace[i] = a[i]
