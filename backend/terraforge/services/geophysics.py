"""Geophysical survey registration, data access, QC and profiles (vector point datasets)."""

from __future__ import annotations

import math
from typing import Literal

import numpy as np
from pydantic import BaseModel, Field
from pyproj import CRS
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..geophysics import survey as sv
from ..models import Dataset, utcnow
from .provenance import record_completed_run

IMPLEMENTED_METHODS = ("magnetics", "gravity", "radiometrics", "electromagnetics")
PLANNED_METHODS = ("seismic",)  # seismic lines are SEG-Y datasets (Geophysics ▸ Import SEG-Y), not point surveys


class SurveyInfo(BaseModel):
    name: str | None = Field(None, max_length=255)
    platform: Literal["ground", "airborne", "marine", "drone", "unknown"] = "unknown"
    instrument: str | None = Field(None, max_length=255)
    acquisition_date: str | None = Field(None, max_length=64, description="Date or date range as recorded")
    sensor_height_m: float | None = Field(None, description="Nominal sensor height above ground (m)")
    line_spacing_m: float | None = Field(None, gt=0)
    line_direction_deg: float | None = Field(None, ge=0, lt=360)
    contractor: str | None = Field(None, max_length=255)
    processing_applied: str | None = Field(None, max_length=2000, description="Corrections already applied by the source (diurnal, levelling...)")
    notes: str | None = Field(None, max_length=4000)


class FieldInfo(BaseModel):
    inclination: float = Field(..., ge=-90, le=90, description="Geomagnetic field inclination, degrees, positive down")
    declination: float = Field(..., ge=-180, le=180, description="Geomagnetic field declination, degrees, east positive")
    intensity_nt: float | None = Field(None, gt=0)
    model: str | None = Field(None, max_length=64, description="Source of the values, e.g. 'IGRF-14 (NOAA calculator)'")
    epoch: str | None = Field(None, max_length=32)
    latitude: float | None = Field(None, ge=-90, le=90, description="Where the values were computed (IGRF), WGS84")
    longitude: float | None = Field(None, ge=-180, le=360)
    height_m: float | None = Field(None, description="Height above the WGS84 ellipsoid used for the values (m)")


class GravityInfo(BaseModel):
    survey_type: Literal["ground", "marine", "airborne"] | None = Field(
        None, description="ground: stations on the terrain; marine: sensor near the sea surface over a water depth; "
                          "airborne: sensor above the terrain. Default: from the survey platform")
    elevation_field: str = Field(..., description="Height of the sensor (m): station elevation (ground), sensor height above "
                                                  "sea level (marine), aircraft altitude (airborne)")
    water_depth_field: str | None = Field(None, description="Marine: water depth below the sea surface (m, positive)")
    terrain_height_field: str | None = Field(None, description="Airborne: terrain elevation below the aircraft (m), same height "
                                                               "type as the altitude")
    height_type: Literal["ellipsoidal", "orthometric"] = Field(..., description="Elevations above the ellipsoid or above the geoid (sea level)")
    geoid_field: str | None = Field(None, description="Geoid undulation N (m); with orthometric heights h = H + N")
    station_field: str | None = Field(None, description="Station identifier (repeat readings are compared)")
    time_field: str | None = Field(None, description="Reading time (decimal hours or ISO date-time) for drift correction")
    base_field: str | None = Field(None, description="Flag (1/true/yes) marking base-station readings")
    base_gravity_mgal: float | None = Field(None, gt=900000, lt=1000000, description="Absolute gravity at the base station (mGal)")
    calibration_factor: float = Field(1.0, gt=0.5, lt=1.5, description="Meter calibration factor applied to relative readings")
    datum: str | None = Field(None, max_length=128, description="Gravity datum / base tie, e.g. 'IGSN71 via base X'")


class RadiometricsInfo(BaseModel):
    k_field: str = Field(..., description="Potassium concentration field")
    u_field: str = Field(..., description="Equivalent uranium field")
    th_field: str = Field(..., description="Equivalent thorium field")
    tc_field: str | None = Field(None, description="Total count / dose rate field (optional)")
    k_units: Literal["%", "cps"] = "%"
    u_units: Literal["ppm", "cps"] = "ppm"
    th_units: Literal["ppm", "cps"] = "ppm"
    tc_units: str | None = Field(None, max_length=16)
    corrections_applied: str | None = Field(None, max_length=2000, description="e.g. 'IAEA-TECDOC-1363 full processing by contractor'")


class FdemChannel(BaseModel):
    label: str | None = Field(None, max_length=64, description="Display name, e.g. 'HCP 9800 Hz'")
    frequency_hz: float = Field(..., gt=0, le=1e7)
    coil: Literal["HCP", "VCP"] = Field(..., description="HCP: horizontal coplanar (vertical dipoles); VCP: vertical coplanar (horizontal dipoles)")
    separation_m: float = Field(..., gt=0, le=1000)
    inphase_field: str | None = None
    quadrature_field: str | None = None
    units: Literal["ppm", "ppt", "percent", "fraction"] = Field("ppm", description="Secondary/primary field ratio units")


class TdemGate(BaseModel):
    field: str
    time_s: float = Field(..., gt=0, lt=10, description="Gate centre time after the end of the current turn-off (s)")


class WaveformPoint(BaseModel):
    time_s: float = Field(..., ge=-1, le=0, description="Time relative to the end of the turn-off (s, ≤ 0)")
    current: float = Field(..., description="Transmitter current (any units; normalised to the peak)")


class EMInfo(BaseModel):
    system: Literal["fdem", "tdem"]
    # FDEM
    fdem_channels: list[FdemChannel] = Field(default_factory=list, max_length=64)
    quadrature_sign: Literal[1, -1] = Field(1, description="+1 if a conductor gives positive quadrature in the file (most instruments)")
    # TDEM
    tdem_gates: list[TdemGate] = Field(default_factory=list, max_length=200)
    tdem_units: Literal["V/(A·m⁴)", "µV/(A·m⁴)", "nV/(A·m⁴)", "pV/(A·m⁴)"] = Field(
        "nV/(A·m⁴)", description="dBz/dt normalised by transmitter moment and receiver area")
    configuration: Literal["central_loop", "coincident_loop", "offset_loop", "airborne", "other"] = "central_loop"
    tx_loop_side_m: float | None = Field(None, gt=0, le=2000)
    tx_loop_radius_m: float | None = Field(None, gt=0, le=2000)
    tx_loop_area_m2: float | None = Field(None, gt=0, le=4e6)
    turn_off_ramp_s: float | None = Field(None, ge=0, lt=0.1, description="Linear turn-off ramp duration; gates earlier than 5× ramp are marked")
    tdem_sign: Literal[1, -1] = Field(1, description="+1 if the file stores −dBz/dt (positive decay inside a loop; most instruments)")
    tx_model: Literal["loop", "dipole"] = Field("loop", description="Transmitter modelled as the wire loop or as a vertical magnetic dipole (towed receivers far from the loop)")
    tx_loop_vertices_m: list[tuple[float, float]] | None = Field(None, max_length=128, description="Loop polygon relative to its centre (x in-line, y cross-line, m)")
    rx_offset_m: tuple[float, float, float] | None = Field(None, description="Receiver − loop centre: in-line, cross-line, vertical (up) offsets (m)")
    rx_dx_field: str | None = Field(None, description="Per-sample in-line receiver offset (m), overrides rx_offset_m")
    rx_dz_field: str | None = Field(None, description="Per-sample vertical receiver offset (m, up), overrides rx_offset_m")
    rx_component: Literal["z", "x"] = Field("z", description="Receiver component: z (dBz/dt) or in-line x (dBx/dt)")
    waveform: list[WaveformPoint] | None = Field(None, max_length=500, description="Piecewise-linear transmitter current; ends with zero current at t = 0")
    # both
    height_field: str | None = Field(None, description="Sensor height above ground per sample (m), e.g. corrected altimeter")
    height_m: float | None = Field(None, ge=0, le=500, description="Constant sensor height above ground (m) when no height field")
    station_field: str | None = None
    instrument_notes: str | None = Field(None, max_length=2000)


MAG_KINDS = ("total_field", "anomaly")
EM_KINDS = ("em_response", "apparent_conductivity", "apparent_resistivity")
RAD_KINDS = ("concentration", "count_rate", "dose_rate")
GRAV_KINDS = ("observed_gravity", "relative_reading", "free_air_anomaly", "bouguer_anomaly")


class GeophysicsIn(BaseModel):
    method: str = Field(..., description="Geophysical method: magnetics, gravity, radiometrics or electromagnetics")
    channel: str = Field(..., description="Field holding the measured values")
    channel_kind: Literal["total_field", "anomaly", "observed_gravity", "relative_reading", "free_air_anomaly", "bouguer_anomaly",
                          "concentration", "count_rate", "dose_rate", "em_response", "apparent_conductivity", "apparent_resistivity"] = Field(
        ..., description="Magnetics: total field / anomaly. Gravity: observed gravity, relative reading or an anomaly. Radiometrics: concentration, count rate or dose rate")
    units: str = Field("nT", max_length=32)
    line_field: str | None = Field(None, description="Field with the line number (None: one line)")
    order_field: str | None = Field(None, description="Fiducial/time field for along-line order: numbers, date-times or "
                                                      "HH:MM:SS (None: storage order)")
    data_status: Literal["raw", "corrected", "processed"] = "raw"
    survey: SurveyInfo = Field(default_factory=SurveyInfo)
    field: FieldInfo | None = None
    gravity: GravityInfo | None = None
    radiometrics: RadiometricsInfo | None = None
    em: EMInfo | None = None
    reduction: dict | None = Field(None, description="Set by TerraForge on reduced gravity layers (read-only provenance)")


class QCIn(BaseModel):
    dummies: list[float] = Field(default_factory=lambda: [-99999.0, -9999.0, 1e30, -1e30], max_length=20)
    vmin: float | None = None
    vmax: float | None = None
    spike_k: float = Field(8.0, gt=1, le=100, description="Robust z-score threshold on the 4th difference")
    spike_floor: float = Field(0.0, ge=0, description="Minimum |4th difference| (data units) to flag a spike")
    gap_factor: float = Field(3.0, gt=1, le=100)
    channel: str | None = Field(None, description="Channel to check (default: the registered channel)")


class GeophysicsError(ValueError):
    pass


def _fields(ds: Dataset) -> dict[str, str]:
    return {f["name"]: f.get("type", "") for f in (ds.metadata_ or {}).get("fields", [])}


def register(db: Session, ds: Dataset, body: GeophysicsIn) -> dict:
    if body.method not in IMPLEMENTED_METHODS:
        if body.method in PLANNED_METHODS:
            raise GeophysicsError(f"Method '{body.method}' is not a point-survey method here (seismic: use Geophysics ▸ Import SEG-Y)")
        raise GeophysicsError(f"Unknown method '{body.method}'")
    if ds.kind != "vector" or not (ds.geometry_type or "").endswith("Point"):
        raise GeophysicsError("A survey must be a point layer (stations or line samples)")
    crs = CRS.from_wkt(ds.crs_wkt) if ds.crs_wkt else None
    if crs is None or not crs.is_projected:
        raise GeophysicsError("Survey coordinates must be in a projected CRS (metres). Reproject the layer first (Processing ▸ Reproject vector layer).")
    f = _fields(ds)
    checks = [(body.channel, True), (body.line_field, False), (body.order_field, False)]
    if body.order_field and body.order_field in f and f[body.order_field] not in ("real", "integer", "float", "int"):
        from ..geophysics.levelling import LevellingError, parse_times

        sample = db.execute(text("SELECT properties ->> :o FROM features WHERE dataset_id = :d ORDER BY id LIMIT 500"),
                            {"o": body.order_field, "d": str(ds.id)}).scalars().all()
        try:
            parse_times(sample)
        except LevellingError as exc:
            raise GeophysicsError(f"Order field '{body.order_field}' must hold numbers, date-times or HH:MM:SS") from exc
    if body.method == "magnetics":
        if body.channel_kind not in MAG_KINDS:
            raise GeophysicsError(f"Channel kind '{body.channel_kind}' is not a magnetic quantity")
        body.gravity = None
        body.radiometrics = None
        body.em = None
    elif body.method == "electromagnetics":
        if body.channel_kind not in EM_KINDS:
            raise GeophysicsError(f"Channel kind '{body.channel_kind}' is not an electromagnetic quantity")
        ei = body.em
        if ei is None:
            raise GeophysicsError("Electromagnetic surveys need the EM section (system and channels or gates)")
        body.field = body.gravity = body.radiometrics = None
        if ei.system == "fdem":
            if not ei.fdem_channels:
                raise GeophysicsError("FDEM: give at least one channel (frequency, coil, separation, in-phase/quadrature fields)")
            for c in ei.fdem_channels:
                if not (c.inphase_field or c.quadrature_field):
                    raise GeophysicsError(f"FDEM channel {c.frequency_hz:g} Hz has neither an in-phase nor a quadrature field")
                checks += [(c.inphase_field, True), (c.quadrature_field, True)]
            ei.tdem_gates = []
        else:
            if not ei.tdem_gates:
                raise GeophysicsError("TDEM: give the gate fields and their centre times")
            ts = [g_.time_s for g_ in ei.tdem_gates]
            if any(b <= a for a, b in zip(ts, ts[1:])):
                raise GeophysicsError("TDEM gate times must increase strictly")
            checks += [(g_.field, True) for g_ in ei.tdem_gates]
            ei.fdem_channels = []
            from ..geophysics import em1d
            from ..geophysics.em import EMError

            if ei.waveform:
                try:
                    em1d.check_waveform([w.time_s for w in ei.waveform], [w.current for w in ei.waveform])
                except EMError as exc:
                    raise GeophysicsError(f"Waveform: {exc}") from exc
            if ei.tx_loop_vertices_m is not None and (len(ei.tx_loop_vertices_m) < 3 or em1d.polygon_area(ei.tx_loop_vertices_m) <= 0):
                raise GeophysicsError("The transmitter loop polygon needs at least 3 vertices enclosing an area")
            if ei.rx_component == "x" and ei.tx_model != "dipole":
                raise GeophysicsError("The x component is modelled only with the dipole transmitter model")
            checks += [(ei.rx_dx_field, True), (ei.rx_dz_field, True)]
        checks += [(ei.height_field, True), (ei.station_field, False)]
    elif body.method == "radiometrics":
        if body.channel_kind not in RAD_KINDS:
            raise GeophysicsError(f"Channel kind '{body.channel_kind}' is not a radiometric quantity")
        body.em = None
        ri = body.radiometrics
        if ri is None:
            raise GeophysicsError("Radiometric surveys need the K, eU and eTh fields")
        body.field = None
        body.gravity = None
        checks += [(ri.k_field, True), (ri.u_field, True), (ri.th_field, True), (ri.tc_field, True)]
    else:
        body.radiometrics = None
        body.em = None
        if body.channel_kind not in GRAV_KINDS:
            raise GeophysicsError(f"Channel kind '{body.channel_kind}' is not a gravity quantity")
        gi = body.gravity
        if gi is None:
            raise GeophysicsError("Gravity surveys need the gravity section (elevation field and height type)")
        body.field = None
        from_platform = {"marine": "marine", "airborne": "airborne", "drone": "airborne"}.get(body.survey.platform if body.survey else "", "ground")
        if gi.survey_type is None:
            gi.survey_type = from_platform
        elif body.survey and body.survey.platform not in ("unknown", None) and gi.survey_type != from_platform:
            raise GeophysicsError(f"Survey type '{gi.survey_type}' contradicts the platform '{body.survey.platform}'")
        if gi.survey_type == "marine" and not gi.water_depth_field:
            raise GeophysicsError("A marine survey needs the water depth field")
        if gi.survey_type == "airborne" and not gi.terrain_height_field:
            raise GeophysicsError("An airborne survey needs the field with the terrain elevation below the aircraft")
        if gi.survey_type != "marine":
            gi.water_depth_field = None
        if gi.survey_type != "airborne":
            gi.terrain_height_field = None
        checks += [(gi.elevation_field, True), (gi.geoid_field, True), (gi.station_field, False), (gi.time_field, False), (gi.base_field, False),
                   (gi.water_depth_field, True), (gi.terrain_height_field, True)]
        if body.channel_kind == "relative_reading" and not (gi.time_field and gi.base_field and gi.base_gravity_mgal):
            raise GeophysicsError("Relative readings need a time field, a base-station flag field and the base-station gravity for the drift correction")
    for name, need_num in checks:
        if name is None:
            continue
        if name not in f:
            raise GeophysicsError(f"Field '{name}' does not exist")
        if need_num and f[name] not in ("real", "integer", "float", "int"):
            raise GeophysicsError(f"Field '{name}' is not numeric ({f[name]})")
    meta = dict(ds.metadata_ or {})
    prev = meta.get("geophysics") or {}
    g = body.model_dump()
    g["registered_at"] = utcnow().isoformat()
    if prev.get("qc") and prev.get("channel") == body.channel:
        g["qc"] = prev["qc"]
    meta["geophysics"] = g
    ds.metadata_ = meta
    ds.data_status = body.data_status
    warnings = []
    if body.method == "gravity":
        gi = body.gravity
        if gi.height_type == "orthometric" and not gi.geoid_field:
            warnings.append("Orthometric heights without a geoid undulation field: choose a geoid model in the reduction "
                            "(built-in EGM96 or an imported grid) for ellipsoidal heights; otherwise the anomalies are the classical (geoidal) ones.")
        if body.channel_kind == "relative_reading":
            warnings.append("Earth tide: unless the meter already corrected it, enable the Earth tide option in the reduction.")
    elif body.method == "electromagnetics":
        ei = body.em
        if ei.system == "fdem":
            if body.survey.platform in ("airborne", "drone") and not (ei.height_field or ei.height_m is not None):
                warnings.append("Airborne FDEM without sensor height: half-space apparent conductivity needs a height field or constant height.")
        else:
            if ei.configuration != "central_loop":
                warnings.append(f"Configuration '{ei.configuration}': apparent resistivity is implemented for the central-loop configuration only; data can be viewed and gridded.")
            if not (ei.tx_loop_side_m or ei.tx_loop_radius_m or ei.tx_loop_area_m2):
                warnings.append("Transmitter loop size not given: the exact half-space apparent resistivity needs it (late-time ρa does not).")
            if ei.turn_off_ramp_s is None and not ei.waveform:
                warnings.append("Turn-off ramp not given: a step-off is assumed; early gates may be biased.")
            if ei.configuration in ("offset_loop", "airborne"):
                if ei.rx_offset_m is None and not (ei.rx_dx_field or ei.rx_dz_field):
                    warnings.append("Receiver offset not given: the receiver is assumed at the loop centre.")
                if ei.configuration == "airborne" and not (ei.height_field or ei.height_m is not None):
                    warnings.append("Airborne TDEM without transmitter height: the 1-D inversion needs a height field or constant height.")
                if ei.tx_model == "loop" and not (ei.tx_loop_vertices_m or ei.tx_loop_side_m or ei.tx_loop_radius_m or ei.tx_loop_area_m2):
                    warnings.append("Loop geometry not given: the 1-D inversion needs the loop polygon, side, radius or area (or the dipole model).")
    elif body.method == "radiometrics":
        ri = body.radiometrics
        if body.data_status == "raw":
            warnings.append("Raw radiometric window data: background, stripping and height corrections are applied only to multichannel spectra (Geophysics ▸ Process gamma-ray spectra); derived products assume corrected concentrations.")
        if "cps" in (ri.k_units, ri.u_units, ri.th_units):
            warnings.append("Channels in cps: dose rate and ratios of concentrations are not available until converted to %/ppm.")
    elif body.field is None:
        warnings.append("No geomagnetic field direction given: reduction to the pole/equator will require it as a parameter.")
    elif abs(body.field.inclination) < 20:
        warnings.append(f"Low magnetic latitude (I = {body.field.inclination:g}°): reduction to the pole is unstable; consider RTE or the analytic signal.")
    if body.method == "magnetics" and body.channel_kind == "total_field" and body.data_status == "raw":
        warnings.append("Raw total field: diurnal correction, levelling and IGRF removal are not performed by TerraForge (state them in 'processing_applied').")
    return {"geophysics": g, "warnings": warnings}


def survey_arrays(db: Session, ds: Dataset, channel: str | None = None) -> dict:
    g = (ds.metadata_ or {}).get("geophysics")
    if not g:
        raise GeophysicsError("Layer is not registered as a geophysical survey")
    ch = channel or g["channel"]
    rows = db.execute(text(
        "SELECT id, properties -> :c, properties ->> :l, properties -> :o, ST_X(geom_native), ST_Y(geom_native) FROM features "
        "WHERE dataset_id = :d AND geom_native IS NOT NULL ORDER BY id"),
        {"d": str(ds.id), "c": ch, "l": g.get("line_field") or "", "o": g.get("order_field") or ""}).all()

    def num(v):
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else math.nan

    ids = np.array([r[0] for r in rows], dtype=np.int64)
    out = {
        "ids": ids,
        "v": np.array([num(r[1]) for r in rows]),
        "line": np.array([r[2] if (g.get("line_field") and r[2] is not None) else "1" for r in rows], dtype=object).astype(str),
        "order": np.array([num(r[3]) if g.get("order_field") else float(i) for i, r in enumerate(rows)]),
        "x": np.array([r[4] if r[4] is not None else math.nan for r in rows], dtype=float),
        "y": np.array([r[5] if r[5] is not None else math.nan for r in rows], dtype=float),
        "channel": ch, "meta": g,
    }
    if g.get("order_field"):
        raw = [r[3] for r in rows]
        if len(raw) and np.isnan(out["order"]).mean() > 0.9 and any(isinstance(v, str) for v in raw):
            from ..geophysics.levelling import LevellingError, parse_times

            try:  # date-times or HH:MM:SS: seconds
                out["order"] = parse_times([v if isinstance(v, str) else None for v in raw])[0]
            except LevellingError:
                pass
        bad = ~np.isfinite(out["order"])
        out["order"][bad] = np.arange(len(rows))[bad]  # missing fiducials keep storage order
    return out


def run_qc(db: Session, ds: Dataset, body: QCIn) -> dict:
    a = survey_arrays(db, ds, body.channel)
    g = a["meta"]
    vmin, vmax = body.vmin, body.vmax
    defaults = []
    if g["channel_kind"] == "total_field" and vmin is None and vmax is None:
        vmin, vmax = 20000.0, 70000.0
        defaults.append("Range 20 000-70 000 nT applied (Earth's total field); set vmin/vmax to override.")
    res = sv.qc_lines(a["ids"], a["x"], a["y"], a["v"], a["line"], a["order"], dummies=tuple(body.dummies), vmin=vmin, vmax=vmax,
                      spike_k=body.spike_k, spike_floor=body.spike_floor, gap_factor=body.gap_factor)
    params = body.model_dump() | {"vmin": vmin, "vmax": vmax, "channel": a["channel"]}
    run = record_completed_run(db, project_id=ds.project_id, operation="geophysics.qc", operation_version="1.0", parameters=params,
                               inputs=[str(ds.id)], outputs=[], warnings=defaults,
                               message=f"QC: {res['counts']['flagged']} flagged of {res['n_records']} records")
    summary = {"run_id": str(run.id), "at": utcnow().isoformat(), "parameters": params, "counts": res["counts"],
               "flagged_ids": res["flagged_ids"][:200000], "n_records": res["n_records"], "n_lines": res["n_lines"],
               "lines": [{k: v for k, v in lq.items() if k not in ("missing", "out_of_range")} | {"n_missing": len(lq["missing"]), "n_out_of_range": len(lq["out_of_range"])}
                         for lq in res["lines"]], "notes": defaults}
    meta = dict(ds.metadata_ or {})
    by_ch = dict(meta["geophysics"].get("qc_by_channel") or {})
    by_ch[a["channel"]] = {"run_id": summary["run_id"], "flagged_ids": summary["flagged_ids"], "counts": summary["counts"]}
    meta["geophysics"] = {**meta["geophysics"], "qc": summary, "qc_by_channel": by_ch}
    ds.metadata_ = meta
    db.commit()
    return summary | {"bad_coordinate_ids": res["bad_coordinate_ids"], "repeated_position_ids": res["repeated_position_ids"]}


def profile(db: Session, ds: Dataset, line: str, channel: str | None = None) -> dict:
    a = survey_arrays(db, ds, channel)
    sel = np.where(a["line"] == line)[0]
    if not len(sel):
        raise GeophysicsError(f"Line {line!r} not found")
    sel = sel[np.argsort(a["order"][sel], kind="stable")]
    x, y, v = a["x"][sel], a["y"][sel], a["v"][sel]
    step = np.hypot(np.diff(x), np.diff(y))
    step = np.where(np.isfinite(step), step, 0.0)
    dist = np.concatenate([[0.0], np.cumsum(step)])
    qc = (a["meta"].get("qc") or {})
    flagged = set(qc.get("flagged_ids", []))
    spikes = set(i for lq in qc.get("lines", []) if lq["line"] == line for i in lq.get("spikes", []))
    d4 = sv.fourth_difference(np.where(np.isfinite(v), v, np.nan))
    clean = lambda arr: [None if not np.isfinite(t) else round(float(t), 6) for t in arr]  # noqa: E731
    return {"line": line, "channel": a["channel"], "units": a["meta"].get("units"), "ids": a["ids"][sel].tolist(),
            "distance": clean(dist), "value": clean(v), "fourth_difference": clean(d4), "x": clean(x), "y": clean(y),
            "flagged": [int(i) for i in a["ids"][sel] if int(i) in flagged], "spikes": sorted(int(i) for i in spikes),
            "qc_run": qc.get("run_id")}


def lines_summary(db: Session, ds: Dataset) -> list[dict]:
    a = survey_arrays(db, ds)
    qc = {lq["line"]: lq for lq in ((a["meta"].get("qc") or {}).get("lines") or [])}
    out = []
    for ln in sorted(set(a["line"].tolist()), key=lambda s: (len(s), s)):
        m = a["line"] == ln
        v = a["v"][m]
        q = qc.get(ln, {})
        out.append({"line": ln, "n": int(m.sum()), "min": float(np.nanmin(v)) if np.isfinite(v).any() else None,
                    "max": float(np.nanmax(v)) if np.isfinite(v).any() else None,
                    "spikes": len(q.get("spikes", [])), "gaps": len(q.get("gaps", [])), "n_missing": q.get("n_missing"),
                    "median_spacing_m": q.get("median_spacing_m"), "noise_d4_mad": q.get("noise_d4_mad")})
    return out
