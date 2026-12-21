"""Upload staging and file inspection (format, CRS, fields, preview)."""

from __future__ import annotations

import json
import math
import uuid
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pyogrio
import rasterio
from pyproj import CRS as PCRS
from rasterio.errors import NotGeoreferencedWarning

from ..config import get_settings
from ..principal import current_principal
from .crs_service import describe
from .storage import StorageError, resolve_inside, safe_extract_zip

VECTOR_EXT = {".gpkg", ".geojson", ".json", ".shp", ".kml", ".gpx", ".gml", ".fgb", ".sqlite"}
RASTER_EXT = {".tif", ".tiff", ".asc", ".nc", ".vrt", ".img", ".grd", ".jp2"}
TABLE_EXT = {".csv", ".txt", ".xyz", ".tsv"}
ERT_EXT = {".ohm", ".dat"}  # unified data format (pyGIMLi/BERT)
SEGY_EXT = {".sgy", ".segy"}
POINTCLOUD_EXT = {".las", ".laz"}
SIDE_CAR_ONLY = {".shx", ".dbf", ".prj", ".cpg", ".qix", ".sbn", ".sbx", ".aux", ".xml", ".ovr", ".tfw"}


class InspectionError(ValueError):
    pass


_OWNER_FILE = ".owner"


def _owner_tag() -> str:
    p = current_principal()
    if p is None or p.local:
        return "local"
    return str(p.user_id)


def upload_dir(upload_id: str) -> Path:
    """Directory of an upload owned by the calling account (another account's upload is "not found")."""
    try:
        uuid.UUID(upload_id)
    except ValueError as exc:
        raise StorageError("Invalid upload id") from exc
    d = resolve_inside(get_settings().uploads_dir, upload_id)
    p = current_principal()
    if p is not None and not p.local:
        try:
            owner = (d / _OWNER_FILE).read_text().strip()
        except OSError:
            owner = None
        if owner != str(p.user_id):
            raise StorageError("Upload not found")
    return d


def new_upload_dir() -> tuple[str, Path]:
    uid = str(uuid.uuid4())
    d = resolve_inside(get_settings().uploads_dir, uid)
    (d / "files").mkdir(parents=True)
    (d / _OWNER_FILE).write_text(_owner_tag())
    return uid, d


def candidate_files(d: Path) -> list[Path]:
    files = sorted(p for p in (d / "files").rglob("*") if p.is_file())
    extracted: list[Path] = []
    for z in [p for p in files if p.suffix.lower() == ".zip"]:
        dest = d / "extracted" / z.stem
        if not dest.exists():
            safe_extract_zip(z, dest, get_settings().max_upload_bytes * 4)
        extracted += sorted(p for p in dest.rglob("*") if p.is_file())
    allf = [p for p in files if p.suffix.lower() != ".zip"] + extracted
    return [p for p in allf if p.suffix.lower() in VECTOR_EXT | RASTER_EXT | TABLE_EXT | ERT_EXT | SEGY_EXT | POINTCLOUD_EXT]


def json_safe(v: Any) -> Any:
    if v is None:
        return None
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.floating, float)):
        f = float(v)
        return None if math.isnan(f) or math.isinf(f) else f
    if isinstance(v, (np.bool_,)):
        return bool(v)
    if isinstance(v, (pd.Timestamp,)):
        return None if pd.isna(v) else v.isoformat()
    if hasattr(v, "isoformat"):
        return v.isoformat()
    if isinstance(v, bytes):
        return v.hex()
    if isinstance(v, (list, tuple)):
        return [json_safe(x) for x in v]
    if isinstance(v, dict):
        return {str(k): json_safe(x) for k, x in v.items()}
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    return v


def _is_ascii_log(path: Path) -> bool:
    try:
        with open(path, "rb") as f:
            head = f.read(4096)
    except OSError:
        return False
    if head[:4] == b"LASF":
        return False
    text = head.decode("latin-1").lstrip()
    return text.startswith("~") or "\n~V" in text or "\n~v" in text


def classify(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in RASTER_EXT:
        return "raster"
    if ext in TABLE_EXT:
        return "table"
    if ext in ERT_EXT:
        return "ert"
    if ext in SEGY_EXT:
        return "seismic"
    if ext == ".dlis":  # RP66 v1 downhole logs (imported through a borehole dataset)
        return "welllog"
    if ext in POINTCLOUD_EXT:
        # ".las" is both the ASPRS lidar format (binary, signature "LASF") and the CWLS log ASCII standard
        # for downhole logs (text starting with a "~V" section). Decide by content, not by extension.
        if ext == ".las" and _is_ascii_log(path):
            return "welllog"
        return "pointcloud"
    if ext == ".json":
        # GeoJSON vs. arbitrary JSON: rely on GDAL to decide
        return "vector"
    return "vector"


def inspect_vector(path: Path, layer: str | None = None, preview_rows: int = 10) -> dict:
    layers = [str(row[0]) for row in pyogrio.list_layers(path)]
    if not layers:
        raise InspectionError("No layers found")
    lyr = layer or layers[0]
    if lyr not in layers:
        raise InspectionError(f"Layer {lyr!r} not found")
    info = pyogrio.read_info(path, layer=lyr)
    crs_info = None
    if info.get("crs"):
        from pyproj import CRS

        crs_info = describe(CRS.from_user_input(info["crs"])).to_dict()
    df = pyogrio.read_dataframe(path, layer=lyr, max_features=preview_rows)
    preview = [
        {k: json_safe(v) for k, v in row.items() if k != "geometry"} for row in df.to_dict(orient="records")
    ]
    fields = [{"name": n, "type": str(t)} for n, t in zip(info["fields"], info["dtypes"])]
    return {
        "kind": "vector",
        "driver": info.get("driver"),
        "layers": layers,
        "layer": lyr,
        "geometry_type": info.get("geometry_type"),
        "feature_count": int(info.get("features", -1)),
        "fields": fields,
        "crs": crs_info,
        "crs_missing": crs_info is None,
        "bounds": [json_safe(b) for b in info["total_bounds"]] if info.get("total_bounds") is not None else None,
        "preview": preview,
    }


def inspect_raster(path: Path) -> dict:
    import warnings

    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always", NotGeoreferencedWarning)
        with rasterio.open(path) as src:
            georef = not any(issubclass(x.category, NotGeoreferencedWarning) for x in w)
            crs_info = describe(PCRS.from_wkt(src.crs.to_wkt())).to_dict() if src.crs else None
            bands = []
            for i in range(1, src.count + 1):
                bands.append(
                    {
                        "index": i,
                        "dtype": src.dtypes[i - 1],
                        "nodata": json_safe(src.nodatavals[i - 1]),
                        "description": src.descriptions[i - 1],
                        "units": src.units[i - 1] if src.units else None,
                    }
                )
            return {
                "kind": "raster",
                "driver": src.driver,
                "width": src.width,
                "height": src.height,
                "count": src.count,
                "bands": bands,
                "transform": list(src.transform)[:6],
                "resolution": list(src.res),
                "bounds": list(src.bounds),
                "crs": crs_info,
                "crs_missing": crs_info is None,
                "georeferenced": georef,
                "tags": json_safe(src.tags()),
            }


def inspect_table(path: Path, preview_rows: int = 10, delimiter: str | None = None) -> dict:
    sep = delimiter
    if sep is None:
        sep = r"\s+" if path.suffix.lower() == ".xyz" else None
    df = pd.read_csv(path, sep=sep, engine="python", nrows=200)
    cols = [str(c) for c in df.columns]
    numeric = [c for c in cols if pd.api.types.is_numeric_dtype(df[c])]

    def guess(cands: list[str]) -> str | None:
        for c in cols:
            if c.strip().lower() in cands:
                return c
        return None

    return {
        "kind": "table",
        "columns": cols,
        "numeric_columns": numeric,
        "guess_x": guess(["x", "lon", "long", "longitude", "easting", "east", "e"]),
        "guess_y": guess(["y", "lat", "latitude", "northing", "north", "n"]),
        "guess_z": guess(["z", "elev", "elevation", "rl", "height"]),
        "preview": [{k: json_safe(v) for k, v in r.items()} for r in df.head(preview_rows).to_dict(orient="records")],
        "crs": None,
        "crs_missing": True,
        "note": "Delimited text files carry no CRS. You must state the CRS of the coordinate columns.",
    }


def inspect_ert(path: Path) -> dict:
    from ..geophysics.resistivity import ERTError, parse_unified

    try:
        u = parse_unified(path.read_text(errors="replace"))
    except ERTError as exc:
        raise InspectionError(f"Not a readable unified (pyGIMLi/BERT) data file: {exc}") from exc
    x = u["electrodes"][:, 0]
    return {"kind": "ert", "format": "unified", "n_electrodes": len(x), "n_data": len(u["data"]["a"]),
            "fields": u["fields"], "x_range": [float(x.min()), float(x.max())],
            "has_topography": bool(float(u["electrodes"][:, 1].max() - u["electrodes"][:, 1].min()) > 0)}


def inspect_segy(path: Path) -> dict:
    from .seismic import read_headers

    try:
        h = read_headers(path)
    except Exception as exc:
        raise InspectionError(f"Not a readable SEG-Y file: {exc}") from exc
    has = lambda a, b: bool((a != 0).any() or (b != 0).any())
    return {"kind": "seismic", "format": "SEG-Y", "n_traces": h["n_traces"], "n_samples": h["n_samples"], "dt_ms": h["dt_us"] / 1000.0,
            "has_cdp_xy": has(h["cdp_x"], h["cdp_y"]), "has_source_xy": has(h["src_x"], h["src_y"]), "coordinate_scalars": h["scalars"],
            "textual_header": h["text"][:3200]}


def inspect_path(path: Path, layer: str | None = None) -> dict:
    kind = classify(path)
    try:
        if kind == "raster":
            res = inspect_raster(path)
        elif kind == "table":
            res = inspect_table(path)
        elif kind == "ert":
            res = inspect_ert(path)
        elif kind == "seismic":
            res = inspect_segy(path)
        elif kind == "pointcloud":
            from .pointcloud import inspect_pointcloud

            res = inspect_pointcloud(path)
        elif kind == "welllog":
            from ..geology.welllogs import inspect_file

            sums = inspect_file(path)
            s = next((x for x in sums if x.refused is None), sums[0])
            kind_name = "DLIS (RP66 v1)" if s.format == "DLIS" else f"LAS {s.version}"
            res = {"kind": "welllog", "driver": f"{kind_name} (downhole log)", "well": s.well.get("WELL", ""),
                   "curves": [c.mnemonic for c in s.curves], "depth_unit": s.depth_unit, "samples": s.n_samples,
                   "data_sets": [{"id": x.data_set, "label": x.data_set_label, "importable": x.refused is None} for x in sums if x.data_set],
                   "note": "Downhole log: add it to a drillhole dataset with Drillholes → Import downhole logs (LAS/DLIS)."}
        else:
            res = inspect_vector(path, layer)
    except (InspectionError, StorageError):
        raise
    except Exception as exc:
        raise InspectionError(f"Could not read {path.name}: {exc}") from exc
    res["file"] = path.name
    return res


def inspect_upload(upload_id: str) -> dict:
    d = upload_dir(upload_id)
    files = candidate_files(d)
    # Hide shapefile sidecars etc; list primary candidates
    results = []
    errors = []
    for f in files:
        try:
            r = inspect_path(f)
            r["path"] = str(f.relative_to(d))
            results.append(r)
        except Exception as exc:  # report but continue
            errors.append({"file": f.name, "error": str(exc)})
    manifest = {"upload_id": upload_id, "items": results, "errors": errors}
    (d / "inspection.json").write_text(json.dumps(manifest, default=str))
    return manifest
