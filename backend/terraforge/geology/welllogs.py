"""Downhole (wireline) logs: LAS 1.2 / 2.0 (read with lasio, MIT), LAS 3.0 (:mod:`.las3`) and DLIS / RP66 v1
(:mod:`.dlis`).

A file holds one or more *data sets*: the single curve section of a LAS 1.2/2.0 file, every data section of a LAS 3.0
file (``Log``, ``Core``, ``Log[2]`` …), every frame of every logical file of a DLIS file (``1:MAIN``). Each is
summarised separately; only data sets indexed by measured depth can be imported.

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
    format: str = "LAS"
    data_set: str = ""              # "" for LAS 1.2/2.0; the LAS 3.0 section or DLIS "logical file:frame"
    data_set_label: str = ""
    refused: str | None = None      # why this data set cannot be imported (None = importable)
    depth_factor: float | None = None  # metres per file depth unit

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
        refused=f"index curve {mnem} is not measured depth" if mnem in NON_MD_INDEX else None,
        depth_factor=(FT if du == "ft" else 1.0) if du else None,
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


def detect_format(path: Path | str) -> str:
    """'DLIS', 'LAS3' or 'LAS' (1.2/2.0), from the content (the extension only breaks ties)."""
    path = Path(path)
    with open(path, "rb") as fh:
        head = fh.read(4096)
    from .las3 import is_las3

    if head[4:9].startswith(b"V1.") or (len(head) > 21 and head[16:21].startswith(b"V1.")) or path.suffix.lower() == ".dlis":
        return "DLIS"
    if is_las3(head.decode("latin-1")):
        return "LAS3"
    return "LAS"


def _las3_sets(path: Path) -> list[tuple[LasSummary, list[str], dict[str, np.ndarray], np.ndarray | None]]:
    from . import las3 as L3

    try:
        f = L3.read_las3(path)
    except L3.Las3Error as exc:
        raise LasError(str(exc)) from exc
    well = {k: it.value.strip() for k, it in f.well.items()}
    out = []
    for ds in f.data_sets:
        null = L3.null_value(f, ds)
        cols, skipped = L3.numeric_columns(ds, null)
        warnings = [f"Channel {ds.definition[k].mnemonic} skipped: {why}" for k, why in skipped.items() if k > 0]
        params = {it.mnemonic.strip().upper(): {"value": it.value.strip(), "unit": it.unit, "descr": it.description}
                  for it in [*ds.parameters, *f.well.values()] if it.mnemonic.strip().upper() in HINT_PARAMS}
        idx = ds.definition[0] if ds.definition else None
        refused = None
        if idx is None or not ds.values:
            refused = "empty data section"
        elif not L3.is_depth_index(idx):
            refused = f"first channel {idx.mnemonic} ({idx.unit or 'no unit'}) is not a measured-depth index"
        elif 0 not in cols:
            refused = "the index channel has no numeric values"
        du = depth_unit_of(idx.unit) if idx else None
        from .dlis import depth_factor

        fac = depth_factor(idx.unit) if idx else None
        if refused is None and fac is None:
            warnings.append(f"Depth unit {idx.unit!r} not recognised: state metres or feet explicitly")
        names, curves_v, infos = [], {}, []
        for k, d in enumerate(ds.definition):
            if k == 0 or k not in cols:
                continue
            v = cols[k]
            fin = v[np.isfinite(v)]
            names.append(d.mnemonic)
            curves_v[d.mnemonic] = v
            infos.append(CurveInfo(d.mnemonic, d.unit, d.description, "", int(fin.size),
                                   float(fin.min()) if fin.size else None, float(fin.max()) if fin.size else None))
        if refused is None and not infos:
            refused = "no numeric curves besides the index"
        if f.unused_sections:
            warnings.append("Sections not read as logs: " + ", ".join(f.unused_sections))
        # STRT/STOP/STEP in ~Well describe at most one data set: report each section's own index range
        iv = cols.get(0)
        iv = iv[np.isfinite(iv)] if iv is not None else None
        start = float(iv[0]) if iv is not None and iv.size else None
        stop = float(iv[-1]) if iv is not None and iv.size else None
        dif = np.diff(iv) if iv is not None and iv.size > 1 else None
        step = float(np.round(np.median(dif), 9)) if dif is not None and np.allclose(dif, np.median(dif), rtol=1e-6, atol=1e-6) else None
        s = LasSummary(version=f.version, wrapped=False, well=well, params=params,
                       index_mnemonic=(idx.mnemonic.strip().upper() if idx else ""), index_unit=(idx.unit if idx else ""),
                       depth_unit=du or (idx.unit if idx and fac else None), start=start, stop=stop, step=step, null_value=null,
                       n_samples=len(ds.values), curves=infos, other=f.other, warnings=warnings, format="LAS3",
                       data_set=ds.name, data_set_label=f"~{ds.name}_Data ({len(ds.values)} rows)", refused=refused,
                       depth_factor=fac)
        out.append((s, names, curves_v, cols.get(0)))
    if not out:
        raise LasError(f"{path.name}: no data sections")
    return out


def _dlis_sets(path: Path, keep_data: bool) -> list[tuple[LasSummary, list[str], dict[str, np.ndarray], np.ndarray | None]]:
    from . import dlis as D

    try:
        f = D.read_dlis(path, keep_data=keep_data)
    except (D.DlisError, struct_error_types()) as exc:
        raise LasError(f"{path.name}: not a readable DLIS file ({exc})") from exc
    if not f.frames:
        raise LasError(f"{path.name}: no frames")
    out = []
    for fr in f.frames:
        org = next((o for o in f.origins if o["logical_file"] == fr.logical_file), f.origins[0] if f.origins else {})
        well = {k: str(v) for k, v in {"WELL": org.get("WELL-NAME"), "UWI": org.get("WELL-ID"), "FLD": org.get("FIELD-NAME"),
                                       "COMP": org.get("COMPANY"), "DATE": org.get("CREATION-TIME")}.items() if v}
        params = {k: v for k, v in f.parameters.get(fr.logical_file, {}).items() if k in HINT_PARAMS}
        refused = D.importable(fr)
        warnings = list(f.warnings)
        vals = D.frame_values(fr) if keep_data and refused is None else {}
        idx = fr.channels[0] if fr.channels else None
        names, curves_v, infos = [], {}, []
        for c in fr.channels[1:]:
            if c.code not in D.NUMERIC:
                warnings.append(f"Channel {c.name} skipped: non-numeric ({D.CODE_NAMES.get(c.code, c.code)})")
                continue
            if c.size > D.MAX_ELEMENTS:
                warnings.append(f"Channel {c.name} skipped: {c.size} values per sample (image or waveform)")
                continue
            parts = [(c.name, None)] if c.size == 1 else [(f"{c.name}[{i + 1}]", i) for i in range(c.size)]
            for nm, i in parts:
                v = vals.get(c.name)
                if v is not None:
                    v = v if i is None else v[:, i]
                    fin = v[np.isfinite(v)]
                    curves_v[nm] = v
                    infos.append(CurveInfo(nm, c.units, c.long_name, "", int(fin.size), float(fin.min()) if fin.size else None,
                                           float(fin.max()) if fin.size else None))
                else:
                    infos.append(CurveInfo(nm, c.units, c.long_name))
                names.append(nm)
        if refused is None and not names:
            refused = "no numeric curves besides the index"
        iv = vals.get(idx.name) if idx else None
        fac = D.depth_factor(idx.units) if idx else None
        du = depth_unit_of(idx.units) if idx else None
        s = LasSummary(version="RP66 v1", wrapped=False, well=well, params=params,
                       index_mnemonic=idx.name.upper() if idx else "", index_unit=idx.units if idx else "",
                       depth_unit=du or (idx.units if fac else None),
                       start=float(np.nanmin(iv)) if iv is not None and iv.size else None,
                       stop=float(np.nanmax(iv)) if iv is not None and iv.size else None,
                       step=fr.spacing, null_value=None, n_samples=fr.n_rows, curves=infos, other="", warnings=warnings,
                       format="DLIS", data_set=fr.id,
                       data_set_label=f"logical file {fr.logical_file}, frame {fr.name} ({fr.index_type or 'no index'}, {fr.n_rows} rows)",
                       refused=refused, depth_factor=fac)
        out.append((s, names, curves_v, iv))
    return out


def struct_error_types():
    import struct

    return struct.error


def inspect_file(path: Path | str) -> list[LasSummary]:
    """Summaries of every data set in a LAS 1.2/2.0, LAS 3.0 or DLIS file."""
    path = Path(path)
    fmt = detect_format(path)
    if fmt == "LAS":
        return [inspect_las(path)]
    if fmt == "LAS3":
        return [s for s, *_ in _las3_sets(path)]
    return [s for s, *_ in _dlis_sets(path, keep_data=True)]


def _load(path: Path, data_set: str | None) -> tuple[LasSummary, np.ndarray, dict[str, np.ndarray], list[str]]:
    """(summary, raw index values, {curve: values}, curve order) of one data set."""
    fmt = detect_format(path)
    if fmt == "LAS":
        if data_set:
            raise LasError(f"{path.name}: a LAS {inspect_las(path).version} file has a single data set")
        s = inspect_las(path)
        las, _ = _read(path)
        data = np.asarray(las.data, dtype=float)
        if data.size == 0:
            raise LasError(f"{path.name}: fewer than two samples")
        names = [c.mnemonic.strip() for c in las.curves]
        return s, data[:, 0], {n: data[:, k] for k, n in enumerate(names) if k > 0}, names[1:]
    sets = _las3_sets(path) if fmt == "LAS3" else _dlis_sets(path, keep_data=True)
    ids = [x[0].data_set for x in sets]
    if data_set is None:
        ok = [x for x in sets if x[0].refused is None]
        if len(ok) != 1:
            raise LasError(f"{path.name}: choose a data set ({', '.join(ids)})")
        pick = ok[0]
    else:
        pick = next((x for x in sets if x[0].data_set == data_set), None)
        if pick is None:
            raise LasError(f"{path.name}: no data set {data_set!r} (data sets: {', '.join(ids)})")
    s, names, curves_v, idx = pick
    if s.refused:
        raise LasError(f"{path.name} [{s.data_set}]: {s.refused}")
    return s, np.asarray(idx, dtype=float), curves_v, names


def read_log(path: Path | str, *, depth_unit: str | None, depth_offset_m: float, curves: list[str] | None = None,
             extra_nulls: list[float] | None = None, data_set: str | None = None
             ) -> tuple[np.ndarray, dict[str, np.ndarray], LasSummary, list[str]]:
    """Return (MD from collar in metres, {mnemonic: values}, summary, warnings) of one data set.

    ``depth_unit`` overrides the file's unit only when the file states none (a conflicting override is refused).
    """
    path = Path(path)
    s, index, cols, names = _load(path, data_set)
    tag = f"{path.name}{f' [{s.data_set}]' if s.data_set else ''}"
    if s.index_mnemonic in NON_MD_INDEX or s.refused:
        raise LasError(f"{tag}: {s.refused or f'index curve {s.index_mnemonic} is not measured depth'}")
    fac = s.depth_factor
    if fac is None:
        if depth_unit not in ("m", "ft"):
            raise LasError(f"{tag}: the file does not state a depth unit ({s.index_unit!r}); specify metres or feet")
        fac = FT if depth_unit == "ft" else 1.0
    elif depth_unit is not None and abs((FT if depth_unit == "ft" else 1.0) - fac) > 1e-12:
        raise LasError(f"{tag}: the file states depths in {s.index_unit}; refusing to reinterpret them as {depth_unit}")
    if not math.isfinite(depth_offset_m):
        raise LasError("depth offset must be a finite number")
    if index.size < 2:
        raise LasError(f"{tag}: fewer than two samples")
    warnings = list(s.warnings)
    depth = index * fac
    keep = np.isfinite(depth)
    if not keep.all():
        warnings.append(f"{int((~keep).sum())} samples without depth dropped")
    depth = depth[keep]
    cols = {n: np.asarray(v, dtype=float)[keep] for n, v in cols.items()}
    if depth[-1] < depth[0]:
        warnings.append("Logged upward (decreasing depth); samples sorted by depth")
    order = np.argsort(depth, kind="stable")
    depth = depth[order]
    cols = {n: v[order] for n, v in cols.items()}
    dup = np.concatenate([[False], np.diff(depth) <= 0])
    if dup.any():
        warnings.append(f"{int(dup.sum())} samples with repeated depth dropped (first kept)")
        depth = depth[~dup]
        cols = {n: v[~dup] for n, v in cols.items()}
    md = depth - depth_offset_m
    above = md < 0
    if above.any():
        warnings.append(f"{int(above.sum())} samples above the collar (MD < 0 after the depth offset) dropped")
        md = md[~above]
        cols = {n: v[~above] for n, v in cols.items()}
    wanted = [n for n in names if curves is None or n in curves]
    if curves is not None:
        missing = sorted(set(curves) - set(names))
        if missing:
            raise LasError(f"{tag}: curves not in file: {', '.join(missing)}")
    extra = [float(v) for v in (extra_nulls or [])]
    out: dict[str, np.ndarray] = {}
    for n in wanted:
        v = cols[n].copy()
        v[~np.isfinite(v)] = np.nan
        for e in extra:
            v[np.isclose(v, e, rtol=0, atol=1e-9)] = np.nan
        if np.isnan(v).all():
            warnings.append(f"Curve {n} has no valid samples; skipped")
            continue
        out[n] = v
    if not out:
        raise LasError(f"{tag}: no curve with valid samples")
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
