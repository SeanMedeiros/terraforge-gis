"""Fence diagrams: geological sections placed in 3-D.

A section is drawn in its own (chainage d, elevation z) plane, which in map space is a vertical "fence" folded at every
bend of the section line. This module returns everything needed to show several sections together in 3-D, in one
projected CRS:

* the fence panels (polyline vertices with their chainages, and the elevation window of each section);
* interpreted lines, with a vertex added at every bend so that they follow the folded panel exactly;
* interpreted unit polygons, cut at the bends: each piece lies on one flat segment of the panel, so it can be
  triangulated in (d, z) and placed in 3-D without cutting corners;
* the topographic profile, the drillholes at their true 3-D positions (not projected onto the section), and their
  interval values;
* the tie lines where sections cross, and optionally a DEM surface around the fence.

Section coordinates are mapped to map coordinates exactly as in the section viewer and the 3-D GeoJSON export
(`geology.sections.section_to_world`): a point at chainage d lies on the section line at that chainage, at its own
elevation. When a section's CRS differs from the fence CRS, positions are transformed point by point (lines and
polygon edges are densified every 25 m first, since straight segments in one projected CRS are curved in another).
"""

from __future__ import annotations

import math
import uuid

import numpy as np
from pyproj import CRS
from shapely.geometry import Polygon, box
from shapely.validation import make_valid
from sqlalchemy.orm import Session

from .. import __version__
from ..geology import sections as sx
from ..models import Dataset, Section
from .crs_service import WGS84, transformer
from .sections import _line, _r, sample_dem, section_data, section_ties

DENSIFY_M = 25.0
TERRAIN_MAX = 160  # samples per side of the DEM surface
TERRAIN_PAD = 0.15  # fraction of the fence extent added around it


class FenceError(ValueError):
    pass


def _insert_bends(coords: list[list[float]], chainage: np.ndarray) -> list[list[float]]:
    """(d, z) vertices with a vertex added wherever the line crosses a bend chainage (z interpolated linearly in d),
    so that it follows the folded section panel."""
    if len(coords) < 2:
        return [list(map(float, c)) for c in coords]
    bends = chainage[1:-1]
    out = [list(map(float, coords[0]))]
    for (d0, z0), (d1, z1) in zip(coords[:-1], coords[1:]):
        lo, hi = min(d0, d1), max(d0, d1)
        inner = bends[(bends > lo + 1e-9) & (bends < hi - 1e-9)]
        if len(inner) and d1 != d0:
            for b in (inner if d1 > d0 else inner[::-1]):
                t = (b - d0) / (d1 - d0)
                out.append([float(b), float(z0 + t * (z1 - z0))])
        out.append([float(d1), float(z1)])
    return out


def _densify_dz(coords: list[list[float]], step: float) -> list[list[float]]:
    """Extra vertices along d every `step` metres (for a CRS change, where straight lines become curves)."""
    out = [coords[0]]
    for (d0, z0), (d1, z1) in zip(coords[:-1], coords[1:]):
        n = max(1, int(math.ceil(abs(d1 - d0) / step)))
        for k in range(1, n + 1):
            t = k / n
            out.append([d0 + t * (d1 - d0), z0 + t * (z1 - z0)])
    return out


def _split_polygon(coords: list[list[float]], chainage: np.ndarray) -> list[dict]:
    """A (d, z) polygon cut into the strips between bend chainages. Each piece: exterior and holes as (d, z) rings,
    without the closing vertex."""
    poly = Polygon(coords)
    if not poly.is_valid:
        poly = make_valid(poly)
    if poly.is_empty:
        return []
    zmin, zmax = poly.bounds[1] - 1, poly.bounds[3] + 1
    pieces = []
    for i in range(len(chainage) - 1):
        part = poly.intersection(box(float(chainage[i]), zmin, float(chainage[i + 1]), zmax))
        for g in getattr(part, "geoms", [part]):
            if g.geom_type != "Polygon" or g.area <= 1e-9:
                continue
            pieces.append({"segment": i,
                           "exterior": [list(c) for c in list(g.exterior.coords)[:-1]],
                           "holes": [[list(c) for c in list(r.coords)[:-1]] for r in g.interiors]})
    return pieces


class _Mapper:
    """(d, z) of one section → (x, y, z) in the fence CRS."""

    def __init__(self, sec: Section, fence_crs: CRS):
        self.line = _line(sec)
        self.crs = CRS.from_wkt(sec.crs_wkt)
        self.same = self.crs.equals(fence_crs)
        self.tr = None if self.same else transformer(self.crs, fence_crs)

    def xy(self, x, y) -> tuple[np.ndarray, np.ndarray]:
        x, y = np.asarray(x, float), np.asarray(y, float)
        if self.tr is None:
            return x, y
        X, Y = self.tr.transform(x, y, errcheck=True)
        return np.asarray(X), np.asarray(Y)

    def dz(self, coords) -> list[list[float]]:
        arr = np.asarray(coords, float).reshape(-1, 2)
        p = self.line.point_at(arr[:, 0])
        X, Y = self.xy(p[:, 0], p[:, 1])
        return [[_r(a), _r(b), _r(c)] for a, b, c in zip(X, Y, arr[:, 1])]


def build_fence(db: Session, sections: list[Section], crs: CRS | None = None, dem: Dataset | None = None) -> dict:
    if not sections:
        raise FenceError("No sections given")
    fence_crs = crs or CRS.from_wkt(sections[0].crs_wkt)
    if not fence_crs.is_projected:
        raise FenceError("The fence CRS must be projected (metres)")
    warnings: list[str] = []
    out_sections = []
    holes: dict[tuple[str, str], dict] = {}
    inputs: set[str] = set()
    xs: list[float] = []
    ys: list[float] = []
    zs: list[float] = []
    for sec in sections:
        m = _Mapper(sec, fence_crs)
        data = section_data(db, sec)
        inputs.update(data["provenance"]["inputs"])
        warnings += [f"{sec.name}: {w}" for w in data["warnings"]]
        ch = m.line.chainage
        vx, vy = m.xy(m.line.xy[:, 0], m.line.xy[:, 1])
        z0, z1 = (float(v) for v in data["auto_z"])
        disp = sec.display or {}
        if disp.get("z_min") is not None and disp.get("z_max") is not None and disp["z_max"] > disp["z_min"]:
            z0, z1 = float(disp["z_min"]), float(disp["z_max"])
        xs += list(vx)
        ys += list(vy)
        zs += [z0, z1]
        # panel outline, densified when the CRS changes so its edges follow the transformed line
        if m.same:
            panel = [[_r(float(d)), _r(float(x)), _r(float(y))] for d, x, y in zip(ch, vx, vy)]
        else:
            dd = np.unique(np.concatenate([ch, np.arange(0.0, float(ch[-1]), DENSIFY_M)]))
            p = m.line.point_at(dd)
            px, py = m.xy(p[:, 0], p[:, 1])
            panel = [[_r(float(d)), _r(float(x)), _r(float(y))] for d, x, y in zip(dd, px, py)]
        lines, polys = [], []
        for f in (sec.interpretation or {}).get("features", []):
            props = f.get("properties") or {}
            base = {"id": f["id"], "role": f["role"], "label": props.get("label") or props.get("unit_code"),
                    "unit_code": props.get("unit_code"), "color": props.get("color"), "certainty": props.get("certainty")}
            if f["kind"] == "line" and len(f["coords"]) >= 2:
                c = _insert_bends(f["coords"], ch)
                if not m.same:
                    c = _densify_dz(c, DENSIFY_M)
                lines.append(base | {"xyz": m.dz(c)})
            elif f["kind"] == "polygon" and len(f["coords"]) >= 3:
                for piece in _split_polygon(f["coords"], ch):
                    rings = [piece["exterior"], *piece["holes"]]
                    if not m.same:
                        rings = [_densify_dz(r + [r[0]], DENSIFY_M)[:-1] for r in rings]
                    polys.append(base | {"segment": piece["segment"], "dz": rings,
                                         "xyz": [m.dz(r) for r in rings]})
        topo = []
        if data.get("topography"):
            t = data["topography"]
            run: list[list[float]] = []
            for d, z in zip(t["d"], t["z"]):
                if z is None:
                    if len(run) > 1:
                        topo.append(m.dz(run))
                    run = []
                else:
                    run.append([d, z])
            if len(run) > 1:
                topo.append(m.dz(run))
        for h in data["boreholes"]:
            key = (h["dataset_id"], h["hole_id"])
            if key in holes or "xyz" not in h:
                continue
            hx, hy = m.xy([p[0] for p in h["xyz"]], [p[1] for p in h["xyz"]])
            ivs = []
            for iv in h["intervals"]:
                ix, iy = m.xy([p[0] for p in iv["xyz"]], [p[1] for p in iv["xyz"]])
                ivs.append({"from": iv["from"], "to": iv["to"], "value": iv["value"],
                            "xyz": [[_r(a), _r(b), _r(c[2])] for a, b, c in zip(ix, iy, iv["xyz"])]})
            holes[key] = {"dataset_id": h["dataset_id"], "hole_id": h["hole_id"], "section": sec.name,
                          "xyz": [[_r(a), _r(b), _r(c[2])] for a, b, c in zip(hx, hy, h["xyz"])], "intervals": ivs}
            zs += [p[2] for p in h["xyz"]]
        out_sections.append({
            "id": str(sec.id), "name": sec.name, "crs": sec.crs_name, "length": _r(float(ch[-1])),
            "chainage": [_r(float(v)) for v in ch], "panel": panel, "z_range": [_r(z0), _r(z1)],
            "interval_field": (sec.settings or {}).get("interval_field"), "lines": lines, "polygons": polys,
            "topography": topo, "interpretation_version": sec.interpretation_version,
        })
    ties = []
    if len(sections) > 1:
        tt = section_ties(sections)
        warnings += tt["warnings"]
        to_f = transformer(WGS84, fence_crs)
        for t in tt["ties"]:
            x, y = to_f.transform(t["lon"], t["lat"])
            ties.append({"a": t["a_name"], "b": t["b_name"], "x": _r(x), "y": _r(y), "angle": t["angle"],
                         "misties": t["misties"]})
    terrain = None
    if dem is not None:
        terrain = _terrain(dem, fence_crs, xs, ys)
        if terrain and terrain.pop("nodata_fraction", 0) > 0.5:
            warnings.append(f"DEM '{dem.name}' covers less than half of the area around the fence.")
        inputs.add(str(dem.id))
    pad = 10.0
    return {
        "crs": fence_crs.to_string() if fence_crs.to_epsg() is None else f"EPSG:{fence_crs.to_epsg()}",
        "crs_name": fence_crs.name, "sections": out_sections, "holes": list(holes.values()), "ties": ties,
        "terrain": terrain,
        "extent": [_r(min(xs) - pad), _r(max(xs) + pad), _r(min(ys) - pad), _r(max(ys) + pad), _r(min(zs)), _r(max(zs))],
        "warnings": warnings,
        "notes": ["Interpreted geometry is drawn on the vertical plane of each section (fence). Drillholes are at their "
                  "true 3-D positions, which may lie off the section planes."],
        "provenance": {"software": f"terraforge-gis {__version__}", "operation": "sections.fence", "operation_version": "1.0",
                       "sections": [{"id": str(s.id), "interpretation_version": s.interpretation_version} for s in sections],
                       "inputs": sorted(inputs), "crs": fence_crs.name},
    }


def _terrain(dem: Dataset, crs: CRS, xs: list[float], ys: list[float]) -> dict | None:
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    span = max(x1 - x0, y1 - y0, 1.0)
    x0, x1, y0, y1 = x0 - TERRAIN_PAD * span, x1 + TERRAIN_PAD * span, y0 - TERRAIN_PAD * span, y1 + TERRAIN_PAD * span
    step = max(x1 - x0, y1 - y0) / (TERRAIN_MAX - 1)
    nx, ny = int(math.ceil((x1 - x0) / step)) + 1, int(math.ceil((y1 - y0) / step)) + 1
    gx, gy = np.meshgrid(x0 + step * np.arange(nx), y0 + step * np.arange(ny))
    z, info = sample_dem(dem, crs, gx.ravel(), gy.ravel())
    if np.all(np.isnan(z)):
        return None
    return {"dem_id": str(dem.id), "dem_name": dem.name, "x0": _r(x0), "y0": _r(y0), "step": _r(step), "nx": nx, "ny": ny,
            "z": [None if not math.isfinite(v) else _r(float(v), 2) for v in z],
            "nodata_fraction": float(np.isnan(z).mean()), "method": "bilinear"}


def parse_ids(ids: str) -> list[uuid.UUID]:
    return [uuid.UUID(i.strip()) for i in ids.split(",") if i.strip()]


__all__ = ["FenceError", "build_fence", "sx"]
