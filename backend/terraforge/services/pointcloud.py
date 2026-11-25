"""Point clouds (LAS/LAZ): inspection, import, statistics, preview subset, reading and classified copies.

The original file is preserved byte for byte and is the dataset's storage. Statistics are computed by streaming
the file in chunks, so a cloud never needs to fit in memory to be imported. A reproducible random subset
(``preview.npz``, at most PREVIEW_MAX points, seed 0) is stored for the 3-D viewer; processing reads the full cloud
(up to PROCESS_MAX points).
"""

from __future__ import annotations

import math
import uuid
from pathlib import Path

import numpy as np
from pyproj import CRS
from sqlalchemy.orm import Session

from ..lidar import CLASS_NAMES, decimate_indices
from ..models import Dataset, Project
from .crs_service import transformer
from .importers import ImportErrorTF, _dataset_dir, _preserve_original, _resolve_crs
from .provenance import record_completed_run
from .storage import abs_from_data, rel_to_data

POINTCLOUD_EXT = {".las", ".laz"}
PREVIEW_MAX = 1_500_000
PROCESS_MAX = 40_000_000
CHUNK = 1_000_000


def _header_info(path: Path) -> dict:
    import laspy

    with laspy.open(path) as f:
        h = f.header
        crs, crs_error = None, None
        try:
            crs = h.parse_crs()
        except Exception as exc:  # noqa: BLE001 - malformed CRS VLRs are reported, not guessed
            crs_error = str(exc)
        return {
            "format": "LAZ" if path.suffix.lower() == ".laz" else "LAS", "version": str(h.version), "point_format": int(h.point_format.id),
            "point_count": int(h.point_count), "mins": [float(v) for v in h.mins], "maxs": [float(v) for v in h.maxs],
            "scales": [float(v) for v in h.scales], "offsets": [float(v) for v in h.offsets],
            "dimensions": list(h.point_format.dimension_names), "system_identifier": str(h.system_identifier).strip("\x00 "),
            "generating_software": str(h.generating_software).strip("\x00 "),
            "creation_date": h.creation_date.isoformat() if h.creation_date else None,
            "vlrs": [str(v.description or type(v).__name__) for v in h.vlrs], "crs": crs, "crs_error": crs_error,
        }


def inspect_pointcloud(path: Path) -> dict:
    hi = _header_info(path)
    crs = hi.pop("crs")
    return {"kind": "pointcloud", **hi, "crs": {"name": crs.name, "epsg": crs.to_epsg(), "auth": f"EPSG:{crs.to_epsg()}" if crs.to_epsg() else None}
            if crs is not None else None, "crs_missing": crs is None}


def _stream_stats(path: Path, n: int, keep: np.ndarray) -> tuple[dict, dict]:
    """Class/return counts, z and intensity statistics by streaming; collects the preview subset ``keep``."""
    import laspy

    classes: dict[int, int] = {}
    returns: dict[int, int] = {}
    zmin, zmax = math.inf, -math.inf
    imin, imax = math.inf, -math.inf
    pv = {k: [] for k in ("x", "y", "z", "classification", "intensity", "return_number")}
    pos = 0
    with laspy.open(path) as f:
        has_int = "intensity" in f.header.point_format.dimension_names
        for pts in f.chunk_iterator(CHUNK):
            m = len(pts)
            c = np.asarray(pts.classification)
            for k, v in zip(*np.unique(c, return_counts=True)):
                classes[int(k)] = classes.get(int(k), 0) + int(v)
            r = np.asarray(pts.return_number)
            for k, v in zip(*np.unique(r, return_counts=True)):
                returns[int(k)] = returns.get(int(k), 0) + int(v)
            z = np.asarray(pts.z)
            zmin, zmax = min(zmin, float(z.min())), max(zmax, float(z.max()))
            if has_int:
                it = np.asarray(pts.intensity)
                imin, imax = min(imin, float(it.min())), max(imax, float(it.max()))
            sel = keep[(keep >= pos) & (keep < pos + m)] - pos
            if len(sel):
                pv["x"].append(np.asarray(pts.x)[sel]); pv["y"].append(np.asarray(pts.y)[sel]); pv["z"].append(z[sel])  # noqa: E702
                pv["classification"].append(c[sel]); pv["return_number"].append(r[sel])  # noqa: E702
                pv["intensity"].append(np.asarray(pts.intensity)[sel] if has_int else np.zeros(len(sel), np.uint16))
            pos += m
    stats = {"classes": {str(k): v for k, v in sorted(classes.items())}, "returns": {str(k): v for k, v in sorted(returns.items())},
             "z_range": [zmin, zmax], "intensity_range": [imin, imax] if has_int else None}
    return stats, {k: np.concatenate(v) if v else np.array([]) for k, v in pv.items()}


def import_pointcloud(db: Session, project: Project, path: Path, *, name: str | None, assign_crs: str | None, upload_id: str) -> Dataset:
    from shapely.geometry import MultiPoint

    try:
        hi = _header_info(path)
    except Exception as exc:  # noqa: BLE001
        raise ImportErrorTF(f"Could not read {path.name} as LAS/LAZ: {exc}") from exc
    crs, origin = _resolve_crs(hi.pop("crs"), assign_crs)
    if not crs.is_projected:
        raise ImportErrorTF("Point clouds must be in a projected CRS (metres) for gridding and filtering; this file is geographic.")
    n = hi["point_count"]
    if n < 3:
        raise ImportErrorTF("The file holds fewer than 3 points")
    ds = Dataset(id=uuid.uuid4(), project_id=project.id, kind="pointcloud", data_status="raw", source_format=hi["format"],
                 crs_wkt=crs.to_wkt(), crs_epsg=crs.to_epsg(min_confidence=90), crs_name=crs.name, crs_origin=origin, feature_count=n)
    src, sha = _preserve_original(path, ds.id)
    keep = decimate_indices(n, PREVIEW_MAX, seed=0)
    stats, pv = _stream_stats(src, n, keep)
    d = _dataset_dir(ds.id)
    off = np.array(hi["offsets"])
    np.savez(d / "preview.npz", x=(pv["x"] - off[0]).astype(np.float32), y=(pv["y"] - off[1]).astype(np.float32), z=pv["z"].astype(np.float32),
             classification=pv["classification"].astype(np.uint8), intensity=pv["intensity"].astype(np.uint16),
             return_number=pv["return_number"].astype(np.uint8), offset=off[:2])
    hull = MultiPoint(np.column_stack([pv["x"], pv["y"]])[:: max(1, len(pv["x"]) // 200000)]).convex_hull
    area = hull.area if hull.area > 0 else None
    x0, y0, x1, y1 = hi["mins"][0], hi["mins"][1], hi["maxs"][0], hi["maxs"][1]
    lon, lat = transformer(crs, CRS.from_epsg(4326)).transform([x0, x1, x1, x0], [y0, y0, y1, y1])
    warnings = []
    if origin == "user_assigned":
        warnings.append(f"CRS was not present in the file and was assigned by the user: {crs.name}.")
    if not any(s.is_vertical for s in getattr(crs, "sub_crs_list", []) or []) and not crs.is_vertical:
        warnings.append("No vertical CRS in the file: heights are used as stored (datum not stated).")
    if hi.get("crs_error"):
        warnings.append(f"CRS VLR could not be parsed: {hi['crs_error']}")
    unclassified = sum(v for k, v in stats["classes"].items() if int(k) in (0, 1))
    meta = {"pointcloud": {**hi, **stats, "density_per_m2": round(n / area, 3) if area else None, "footprint_area_m2": round(area, 1) if area else None,
                           "class_names": {str(k): CLASS_NAMES.get(int(k), "user/reserved") for k in stats["classes"]},
                           "fraction_unclassified": round(unclassified / n, 4), "preview": {"n": int(len(keep)), "seed": 0, "method": "uniform random subset"},
                           "processing": [], "warnings": warnings}}
    ds.name = name or path.stem
    ds.source_filename = path.name
    ds.source_sha256 = sha
    ds.source_path = rel_to_data(src)
    ds.storage_path = rel_to_data(src)
    ds.bounds_native = [x0, y0, x1, y1]
    ds.bounds_wgs84 = [min(lon), min(lat), max(lon), max(lat)]
    ds.metadata_ = meta
    db.add(ds)
    db.flush()
    run = record_completed_run(db, project_id=project.id, operation="import.pointcloud", operation_version="1.0",
                               parameters={"upload_id": upload_id, "file": path.name, "assign_crs": assign_crs, "crs_origin": origin,
                                           "preview_max": PREVIEW_MAX}, inputs=[], outputs=[str(ds.id)], warnings=warnings,
                               message=f"Imported {n:,} points ({hi['format']} {hi['version']}, format {hi['point_format']})")
    ds.produced_by_run_id = run.id
    _footprint_layer(db, project, ds, hull, crs, run.id)
    db.commit()
    db.refresh(ds)
    return ds


def _footprint_layer(db: Session, project: Project, ds: Dataset, hull, crs: CRS, run_id) -> None:
    import geopandas as gpd

    from .importers import _finish_vector_derived

    pc = ds.metadata_["pointcloud"]
    gdf = gpd.GeoDataFrame([{"cloud": ds.name, "points": ds.feature_count, "density_m2": pc["density_per_m2"], "z_min": pc["z_range"][0],
                             "z_max": pc["z_range"][1]}], geometry=[hull], crs=crs)
    fd = Dataset(id=uuid.uuid4(), project_id=project.id, kind="vector", data_status="processed", name=f"{ds.name} — footprint", source_format="derived")
    _finish_vector_derived(db, project, fd, gdf, crs, "inherited", run_id, {"derived_from": str(ds.id), "pointcloud_footprint": True})
    meta = dict(ds.metadata_)
    meta["pointcloud"] = {**meta["pointcloud"], "footprint_layer": str(fd.id)}
    ds.metadata_ = meta


def read_points(ds: Dataset, dims: tuple[str, ...] = ("x", "y", "z", "classification")) -> dict[str, np.ndarray]:
    import laspy

    if ds.feature_count and ds.feature_count > PROCESS_MAX:
        raise ImportErrorTF(f"{ds.feature_count:,} points exceed the processing limit of {PROCESS_MAX:,}; tile the cloud first.")
    las = laspy.read(abs_from_data(ds.storage_path))
    return {d: np.asarray(getattr(las, d)) for d in dims}


def write_classified_copy(src: Dataset, dst_path: Path, classification: np.ndarray) -> None:
    """Copy of the source cloud (all dimensions, VLRs, header) with a new classification, written as LAZ."""
    import laspy

    las = laspy.read(abs_from_data(src.storage_path))
    if len(classification) != len(las.points):
        raise ValueError("Classification length differs from the point count")
    las.classification = classification.astype(np.uint8)
    las.write(dst_path)
