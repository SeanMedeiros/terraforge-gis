"""Downhole (wireline) logs in LAS 1.2 / 2.0 format, read with lasio (MIT).

Conventions enforced here, never guessed:

* **Depth index** must be measured depth (``DEPT``/``DEPTH``/``MD``). TVD/elevation-indexed files are refused,
  because they cannot be placed along a deviated hole without knowing how they were computed.
* **Depth unit** comes from the index curve (or STRT) unit: metres or feet. If the file does not state a
  recognisable unit, the caller must supply it; otherwise the import is refused.
* **Depth reference**: LAS depths are measured from the logging datum (ground, rig floor, kelly bushing …).
  The stored depth is ``MD from collar = log depth − offset``; the offset is an explicit input (0 when the
  log is referenced to the collar). DREF/EDF/EKB/EGL header values are reported as hints only.
* **Nulls**: only the header ``NULL`` value (plus caller-supplied extra values) becomes "no data"; common
  sentinel values such as -999 are *not* assumed. ±inf is always treated as no data.
* Logs recorded upward (decreasing depth) are sorted; duplicate depths are dropped (first kept) with a warning.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

FT = 0.3048
MD_INDEX = {"DEPT", "DEPTH", "MD", "DEP", "TDEP"}
NON_MD_INDEX = {"TVD", "TVDSS", "TVDSD", "ELEV", "Z", "TIME", "ETIM"}
_M_UNITS = {"M", "METER", "METERS", "METRE", "METRES", "MTR"}
_FT_UNITS = {"F", "FT", "FEET", "FOOT", "FT."}
HINT_PARAMS = ("DREF", "PDAT", "LMF", "DMF", "EDF", "EKB", "EGL", "ELZ", "APD", "EPD")


class LasError(ValueError):
    pass


def depth_unit_of(unit: str | None) -> str | None:
    u = (unit or "").strip().upper()
    if u in _M_UNITS:
        return "m"
    if u in _FT_UNITS:
        return "ft"
    return None


def normalize_name(s: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (s or "").upper())


@dataclass
class CurveInfo:
    mnemonic: str
    unit: str
    description: str
    api_code: str = ""
    n_valid: int = 0
    min: float | None = None
    max: float | None = None


@dataclass
class LasSummary:
    version: str
    wrapped: bool
    well: dict[str, str]
    params: dict[str, dict]
    index_mnemonic: str
    index_unit: str
    depth_unit: str | None
    start: float | None
    stop: float | None
    step: float | None
    null_value: float | None
    n_samples: int
    curves: list[CurveInfo]
    other: str = ""
    warnings: list[str] = field(default_factory=list)

    def name_candidates(self) -> list[str]:
        return [v for k in ("WELL", "UWI", "API", "NAME") if (v := (self.well.get(k) or "").strip())]


def _read(path: Path):
    import lasio

    try:
        # null_policy="strict": only the header NULL value is replaced by NaN
        las = lasio.read(str(path), null_policy="strict", ignore_header_errors=False, engine="normal")
    except Exception as exc:  # lasio raises a variety of exception types
        raise LasError(f"{path.name}: not a readable LAS file ({exc.__class__.__name__}: {exc})") from exc
    vers = str(las.version["VERS"].value).strip() if "VERS" in las.version else ""
    if vers.startswith("3"):
        raise LasError(f"{path.name}: LAS {vers} is not supported (LAS 1.2 and 2.0 are)")
    if not las.curves:
        raise LasError(f"{path.name}: no curves")
    return las, vers


def _num(v) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def inspect_las(path: Path) -> LasSummary:
    las, vers = _read(path)
    idx = las.curves[0]
    mnem = idx.mnemonic.strip().upper()
    warnings: list[str] = []
    unit = idx.unit or (las.well["STRT"].unit if "STRT" in las.well else "")
    du = depth_unit_of(unit)
    if du is None:
        warnings.append(f"Depth unit {unit!r} not recognised: state metres or feet explicitly")
    if mnem in NON_MD_INDEX:
        warnings.append(f"Index curve {mnem} is not measured depth; this file cannot be imported")
    elif mnem not in MD_INDEX:
        warnings.append(f"Index curve {mnem!r} is assumed to be measured depth; check the file")
    well = {it.mnemonic.strip().upper(): str(it.value).strip() for it in las.well}
    params = {it.mnemonic.strip().upper(): {"value": str(it.value).strip(), "unit": it.unit, "descr": it.descr}
              for it in las.params if it.mnemonic.strip().upper() in HINT_PARAMS}
    data = las.data
    curves = []
    for k, c in enumerate(las.curves[1:], start=1):
        col = np.asarray(data[:, k], dtype=float) if data.size else np.array([])
        col = col[np.isfinite(col)]
        curves.append(CurveInfo(c.mnemonic.strip(), (c.unit or "").strip(), (c.descr or "").strip(), str(c.value or "").strip(),
                                int(col.size), float(col.min()) if col.size else None, float(col.max()) if col.size else None))
    wrap = str(las.version["WRAP"].value).strip().upper() == "YES" if "WRAP" in las.version else False
    return LasSummary(
        version=vers, wrapped=wrap, well=well, params=params, index_mnemonic=mnem, index_unit=(unit or "").strip(),
        depth_unit=du, start=_num(well.get("STRT")), stop=_num(well.get("STOP")), step=_num(well.get("STEP")),
        null_value=_num(well.get("NULL")), n_samples=int(data.shape[0]) if data.size else 0, curves=curves,
        other=str(las.other or "")[:2000], warnings=warnings,
    )


def depth_offset_hint(s: LasSummary) -> dict:
    """Describe what the header says about the depth reference. Never used to set the offset automatically."""
    p = {k: v["value"] for k, v in s.params.items()}
    out: dict = {"reference": p.get("DREF") or p.get("PDAT") or p.get("LMF") or p.get("DMF") or None}
    datum = next((_num(p.get(k)) for k in ("EDF", "EKB", "EPD", "APD") if _num(p.get(k)) is not None), None)
    ground = _num(p.get("EGL"))
    if datum is not None and ground is not None:
        out["datum_minus_ground_m"] = round(datum - ground, 4)
    return out


def read_log(path: Path, *, depth_unit: str | None, depth_offset_m: float, curves: list[str] | None = None,
             extra_nulls: list[float] | None = None) -> tuple[np.ndarray, dict[str, np.ndarray], LasSummary, list[str]]:
    """Return (MD from collar in metres, {mnemonic: values}, summary, warnings).

    ``depth_unit`` overrides the file's unit only when the file states none (a conflicting override is refused).
    """
    s = inspect_las(path)
    if s.index_mnemonic in NON_MD_INDEX:
        raise LasError(f"{path.name}: index curve {s.index_mnemonic} is not measured depth")
    unit = s.depth_unit
    if unit is None:
        if depth_unit not in ("m", "ft"):
            raise LasError(f"{path.name}: the file does not state a depth unit ({s.index_unit!r}); specify metres or feet")
        unit = depth_unit
    elif depth_unit is not None and depth_unit != unit:
        raise LasError(f"{path.name}: the file states depths in {unit}; refusing to reinterpret them as {depth_unit}")
    if not math.isfinite(depth_offset_m):
        raise LasError("depth offset must be a finite number")
    las, _ = _read(path)
    data = np.asarray(las.data, dtype=float)
    if data.size == 0 or data.shape[0] < 2:
        raise LasError(f"{path.name}: fewer than two samples")
    warnings = list(s.warnings)
    depth = data[:, 0] * (FT if unit == "ft" else 1.0)
    keep = np.isfinite(depth)
    if not keep.all():
        warnings.append(f"{int((~keep).sum())} samples without depth dropped")
    data, depth = data[keep], depth[keep]
    if depth[-1] < depth[0]:
        warnings.append("Logged upward (decreasing depth); samples sorted by depth")
    order = np.argsort(depth, kind="stable")
    depth, data = depth[order], data[order]
    dup = np.concatenate([[False], np.diff(depth) <= 0])
    if dup.any():
        warnings.append(f"{int(dup.sum())} samples with repeated depth dropped (first kept)")
        depth, data = depth[~dup], data[~dup]
    md = depth - depth_offset_m
    above = md < 0
    if above.any():
        warnings.append(f"{int(above.sum())} samples above the collar (MD < 0 after the depth offset) dropped")
        md, data = md[~above], data[~above]
    names = [c.mnemonic.strip() for c in las.curves]
    wanted = [n for n in names[1:] if curves is None or n in curves]
    if curves is not None:
        missing = sorted(set(curves) - set(names[1:]))
        if missing:
            raise LasError(f"{path.name}: curves not in file: {', '.join(missing)}")
    extra = [float(v) for v in (extra_nulls or [])]
    out: dict[str, np.ndarray] = {}
    for n in wanted:
        v = data[:, names.index(n)].copy()
        v[~np.isfinite(v)] = np.nan
        for e in extra:
            v[np.isclose(v, e, rtol=0, atol=1e-9)] = np.nan
        if np.isnan(v).all():
            warnings.append(f"Curve {n} has no valid samples; skipped")
            continue
        out[n] = v
    if not out:
        raise LasError(f"{path.name}: no curve with valid samples")
    return md, out, s, warnings


def match_hole(s: LasSummary, hole_ids: list[str]) -> tuple[str | None, str]:
    """Suggest the drillhole a LAS file belongs to from its WELL/UWI fields: (hole_id, how)."""
    by_norm: dict[str, list[str]] = {}
    for h in hole_ids:
        by_norm.setdefault(normalize_name(h), []).append(h)
    for cand in s.name_candidates():
        if cand in hole_ids:
            return cand, "exact"
        hits = by_norm.get(normalize_name(cand), [])
        if len(hits) == 1:
            return hits[0], f"normalised ({cand!r})"
    return None, "no match"


def resample_regular(md: np.ndarray, v: np.ndarray, step: float) -> tuple[np.ndarray, np.ndarray]:
    """Block-average onto a regular grid (for compact display / export); NaN blocks stay NaN."""
    edges = np.arange(math.floor(md[0] / step) * step, md[-1] + step, step)
    idx = np.digitize(md, edges) - 1
    n = edges.size - 1
    s = np.bincount(idx, weights=np.nan_to_num(v), minlength=n)[:n]
    c = np.bincount(idx, weights=np.isfinite(v).astype(float), minlength=n)[:n]
    with np.errstate(invalid="ignore", divide="ignore"):
        mean = np.where(c > 0, s / np.maximum(c, 1), np.nan)
    return edges[:-1] + step / 2, mean
