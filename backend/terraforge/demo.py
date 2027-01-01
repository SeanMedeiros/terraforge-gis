"""The SYNTHETIC demonstration project.

:func:`build_demo` creates the project through the public HTTP API, exactly as a user would: every dataset is imported,
registered and processed by the same endpoints and operations, so the processing history of the demo is genuine. It is
used by the in-app "Open demo project" action (:mod:`terraforge.api.demo`, which calls the API in-process with the
user's own session) and by ``scripts/seed_demo.py``.

All data come from ``scripts/make_sample_data.py`` (the ``sample-data`` directory): synthetic, and labelled as such in
the project name, the dataset names and the project description. Nothing in the demo is a real observation.
"""

from __future__ import annotations

import json
import os
import sys
import time
import uuid
from collections.abc import Callable
from pathlib import Path

DEMO_PREFIX = "DEMO"
DEMO_NAME = "DEMO — Synthetic geology (not real data)"
_MARKER = "synthetic_dem_utm23s.tif"


class DemoError(RuntimeError):
    """The demo could not be built (a step was rejected or failed)."""


def find_sample_data() -> Path | None:
    """Directory holding the synthetic sample data: $TERRAFORGE_SAMPLE_DATA, the repository's sample-data (source
    checkout and Docker image, /app/sample-data) or the desktop runtime's share/terraforge/sample-data."""
    here = Path(__file__).resolve().parent
    cands = [Path(p) for p in [os.environ.get("TERRAFORGE_SAMPLE_DATA", "")] if p]
    cands += [here.parent.parent / "sample-data", Path(sys.prefix) / "share" / "terraforge" / "sample-data"]
    for c in cands:
        if (c / _MARKER).is_file():
            return c
    return None


def uid() -> str:
    return uuid.uuid4().hex[:8]


def build_demo(c, samples: Path, progress: Callable[[int, int, str], None] | None = None,
               log: Callable[[str], None] = lambda s: None) -> str:
    """Build the demo project with the API client `c` (httpx-compatible: get/post/put/delete returning responses with
    raise_for_status() and json()). `progress(step, total, label)` is called before each stage. Returns the project id.
    Raises DemoError when a step is rejected or fails."""
    total = len(STEPS)
    count = [0]

    def step(label: str) -> None:
        count[0] += 1
        log(f"[{count[0]}/{total}] {label}")
        if progress:
            progress(count[0], total, label)

    if not (samples / _MARKER).exists():
        raise DemoError(f"Sample data not found in {samples}")

    p = c.post("/api/projects", json={
        "name": DEMO_NAME, "crs": "EPSG:31983",
        "description": "Demonstration project built from SYNTHETIC data (scripts/make_sample_data.py). Not real observations. "
                       "Open the Demo tour panel to see what each part shows.",
    }).raise_for_status().json()
    pid = p["id"]

    def upload(path: Path) -> dict:
        with open(path, "rb") as f:
            return c.post("/api/uploads", files=[("files", (path.name, f.read()))]).raise_for_status().json()

    def imp(up: dict, **body) -> dict:
        item = up["items"][0]
        return c.post(f"/api/projects/{pid}/datasets/import", params={"upload_id": up["upload_id"]},
                      json={"path": item["path"], **body}).raise_for_status().json()

    step('Importing geology, terrain and soil samples')
    g = upload(samples / "synthetic_geology_utm23s.gpkg")
    units = imp(g, layer="geological_units", name="Geological units (synthetic)")
    struct = imp(g, layer="structural_measurements", name="Structural measurements (synthetic)")
    faults = imp(g, layer="faults", name="Faults (synthetic)")
    dem = imp(upload(samples / "synthetic_dem_utm23s.tif"), name="DEM 25 m (synthetic)")
    soils = imp(upload(samples / "synthetic_soil_samples_utm23s.csv"), name="Soil samples (synthetic)",
                x_field="easting", y_field="northing", assign_crs="EPSG:31983")

    step('Importing drillholes and downhole logs')
    # Drillholes: collar / survey / lithology / assay tables (dip in the "negative downward" convention)
    dh_files = [samples / f"synthetic_dh_{n}.csv" for n in ("collar", "survey", "lithology", "assay")]
    multi = [("files", (f.name, f.read_bytes())) for f in dh_files]
    dup = c.post("/api/uploads", files=multi).raise_for_status().json()
    path = {i["file"]: i["path"] for i in dup["items"]}
    bh = c.post(f"/api/projects/{pid}/boreholes/import", params={"upload_id": dup["upload_id"]}, json={
        "name": "Drillholes (synthetic)", "crs": "EPSG:31983", "dip_convention": "negative_down",
        "collar": {"path": path["synthetic_dh_collar.csv"], "hole_id": "HOLE_ID", "x": "EAST", "y": "NORTH", "z": "RL",
                   "total_depth": "MAX_DEPTH", "azimuth": "AZI", "dip": "DIP"},
        "survey": {"path": path["synthetic_dh_survey.csv"], "hole_id": "HOLE_ID", "depth": "DEPTH", "azimuth": "AZI", "dip": "DIP"},
        "intervals": [
            {"path": path["synthetic_dh_lithology.csv"], "table": "lithology", "hole_id": "HOLE_ID", "depth_from": "FROM", "depth_to": "TO", "full_coverage": True},
            {"path": path["synthetic_dh_assay.csv"], "table": "assay", "hole_id": "HOLE_ID", "depth_from": "FROM", "depth_to": "TO",
             "units": {"Au_ppm": "ppm", "Cu_ppm": "ppm"}},
        ]}).raise_for_status().json()
    der = bh["metadata"]["derived"]
    log(f"Drillholes: {bh['metadata']['holes']} holes, {bh['metadata']['validation']['errors']} validation errors (deliberate)")

    # Downhole logs (LAS). DH-06 was logged from a rig floor 0.80 m above the collar (DREF=RF in its header):
    # the offset is stated here explicitly, exactly as a user must state it in the import dialog.
    lup = c.post("/api/uploads", files=[("files", (p.name, p.read_bytes())) for p in
                                        (samples / f"synthetic_log_syn_dh_{h}.las" for h in ("01", "03", "04", "06"))]).raise_for_status().json()
    linsp = c.get(f"/api/datasets/{bh['id']}/boreholes/logs/inspect", params={"upload_id": lup["upload_id"]}).raise_for_status().json()
    offsets = {"SYN-DH-06": 0.80}
    lres = c.post(f"/api/datasets/{bh['id']}/boreholes/logs/import", params={"upload_id": lup["upload_id"]}, json={
        "log_set": "WL-synthetic", "files": [{"path": f["path"], "hole_id": f["suggested_hole"],
                                              "depth_offset_m": offsets.get(f["suggested_hole"], 0.0)} for f in linsp["files"]],
    }).raise_for_status().json()
    log(f"Downhole logs: {sum(len(f['curves']) for f in lres['files'])} curves in {len(lres['files'])} holes (log set WL-synthetic)")

    # The same kind of logs delivered as LAS 3.0 (DH-02: a log section and a core section; a tops section that is
    # refused because it is not indexed by depth) and DLIS (DH-05: depth in 0.1 in from a rig floor 1.20 m above the
    # collar; a time-indexed frame that is refused). Every importable data set is its own row with its own offset.
    xup = c.post("/api/uploads", files=[("files", (p.name, p.read_bytes())) for p in
                                        (samples / "synthetic_log_syn_dh_02_las3.las", samples / "synthetic_log_syn_dh_05.dlis")]).raise_for_status().json()
    xinsp = c.get(f"/api/datasets/{bh['id']}/boreholes/logs/inspect", params={"upload_id": xup["upload_id"]}).raise_for_status().json()
    xoff = {"SYN-DH-05": 1.20}
    ok = [f for f in xinsp["files"] if f["importable"]]
    xres = c.post(f"/api/datasets/{bh['id']}/boreholes/logs/import", params={"upload_id": xup["upload_id"]}, json={
        "log_set": "WL-synthetic-LAS3-DLIS", "files": [{"path": f["path"], "data_set": f["data_set"], "hole_id": f["suggested_hole"],
                                                        "depth_offset_m": xoff.get(f["suggested_hole"], 0.0)} for f in ok],
    }).raise_for_status().json()
    log(f"Downhole logs (LAS 3.0 / DLIS): {len(xres['files'])} data sets imported, "
        f"{len(xinsp['files']) - len(ok)} refused (not depth-indexed)")

    step('Checking geological attributes')
    # Bind the geological attribute schemas (fields matched by name; reported, not assumed)
    for ds_, sid in ((struct, "builtin:structural_measurement"), (faults, "builtin:fault"), (units, "builtin:geological_unit")):
        r = c.put(f"/api/datasets/{ds_['id']}/geology", json={"schema_id": sid}).raise_for_status().json()
        for w in r.get("warnings", []):
            log("schema warning:", ds_["name"], w)
        qc = c.get(f"/api/datasets/{ds_['id']}/geology/qc").json()
        log(f"QC {ds_['name']}: {qc['features_with_issues']}/{qc['feature_count']} with issues")

    step('Computing the hillshade')
    run = c.post(f"/api/projects/{pid}/jobs", json={"operation": "terrain.hillshade", "inputs": {"dem": dem["id"]},
                                                    "parameters": {"azimuth": 315, "altitude": 35, "z_factor": 3,
                                                                   "output_name": "Hillshade (synthetic, z×3)"}}).raise_for_status().json()
    for _ in range(120):
        j = c.get(f"/api/jobs/{run['id']}").json()
        if j["status"] in ("succeeded", "failed"):
            break
        time.sleep(0.5)
    if j["status"] != "succeeded":
        raise DemoError(f"hillshade failed: {j.get('error')}")
    hs_id = j["output_dataset_ids"][0]

    step('Magnetics: QC, gridding, reduction to the pole')
    # Magnetics (SYNTHETIC airborne survey): register, QC, grid (QC flags excluded), RTP
    mag = imp(upload(samples / "synthetic_mag_survey_utm23s.csv"), name="Aeromagnetic survey (synthetic)",
              x_field="X", y_field="Y", assign_crs="EPSG:31983")
    c.put(f"/api/datasets/{mag['id']}/geophysics", json={
        "method": "magnetics", "channel": "TMI", "channel_kind": "total_field", "units": "nT", "line_field": "LINE", "order_field": "FID",
        "data_status": "corrected",
        "survey": {"name": "Synthetic aeromagnetic survey", "platform": "airborne", "sensor_height_m": 100, "line_spacing_m": 200,
                   "line_direction_deg": 90, "processing_applied": "SYNTHETIC: computed from dipole sources; no diurnal or levelling needed"},
        "field": {"inclination": -36.5, "declination": -22.0, "intensity_nt": 23500, "model": "nominal values for the synthetic block (not IGRF)"},
    }).raise_for_status()
    qc = c.post(f"/api/datasets/{mag['id']}/geophysics/qc", json={}).raise_for_status().json()
    log(f"Magnetics QC: {qc['counts']}")

    def job(op, inputs, params, all_outputs=False):
        rr = c.post(f"/api/projects/{pid}/jobs", json={"operation": op, "inputs": inputs, "parameters": params})
        if rr.status_code >= 400:
            raise DemoError(f"{op} rejected: {rr.text}")
        r = rr.json()
        for _ in range(1200):
            jj = c.get(f"/api/jobs/{r['id']}").json()
            if jj["status"] in ("succeeded", "failed"):
                break
            time.sleep(0.5)
        if jj["status"] != "succeeded":
            raise DemoError(f"{op} failed: {jj.get('error')}")
        return jj["output_dataset_ids"] if all_outputs else jj["output_dataset_ids"][0]

    tmi_id = job("geophysics.grid", {"survey": mag["id"]}, {"cell_size": 50, "method": "cubic", "blank_distance": 250,
                                                             "exclude_flagged": True, "output_name": "TMI grid 50 m (synthetic)"})
    rtp_id = job("magnetics.reduction_to_pole", {"grid": tmi_id}, {"output_name": "TMI RTP (synthetic)"})
    rtp = c.get(f"/api/datasets/{rtp_id}").json()
    rs = rtp["metadata"]["stats"][0]

    step("Magnetics: ordinary kriging with its standard deviation")
    kr_id, kr_sd_id = job("geophysics.grid", {"survey": mag["id"]}, {
        "cell_size": 50, "method": "ordinary_kriging", "blank_distance": 250, "exclude_flagged": True,
        "output_name": "TMI kriged 50 m (synthetic)"}, all_outputs=True)
    krs = c.get(f"/api/datasets/{kr_id}").json()["metadata"]["stats"][0]
    kss = c.get(f"/api/datasets/{kr_sd_id}").json()["metadata"]["stats"][0]

    step("Magnetics: diurnal correction, tie-line levelling, minimum curvature")
    lev = imp(upload(samples / "synthetic_mag_levelling_utm23s.csv"), name="Aeromag lines for levelling (synthetic)",
              x_field="X", y_field="Y", assign_crs="EPSG:31983")
    base = imp(upload(samples / "synthetic_mag_base_station.csv"), name="Magnetic base station (synthetic)", attribute_table=True)
    c.put(f"/api/datasets/{lev['id']}/geophysics", json={
        "method": "magnetics", "channel": "TMI", "channel_kind": "total_field", "units": "nT", "line_field": "LINE",
        "order_field": "TIME", "data_status": "raw",
        "survey": {"name": "Synthetic aeromagnetic levelling block", "platform": "airborne", "line_spacing_m": 200,
                   "line_direction_deg": 90, "processing_applied": "SYNTHETIC raw readings: diurnal, line offsets and drifts included"},
    }).raise_for_status()
    c.post(f"/api/datasets/{lev['id']}/geophysics/qc", json={}).raise_for_status()
    dc_id = job("magnetics.diurnal", {"survey": lev["id"], "base": base["id"]},
                {"base_time_field": "TIME", "base_value_field": "BASEMAG", "output_name": "Levelling block — diurnal corrected (synthetic)"})
    lev_id, xing_id = job("geophysics.tie_line_levelling", {"survey": dc_id},
                          {"method": "dc_trend", "output_name": "Levelling block — tie-line levelled (synthetic)"}, all_outputs=True)
    levg_id = job("geophysics.grid", {"survey": lev_id}, {"cell_size": 50, "method": "minimum_curvature", "blank_distance": 300,
                                                          "output_name": "Levelled TMI, minimum curvature 50 m (synthetic)"})
    lgs = c.get(f"/api/datasets/{levg_id}").json()["metadata"]["stats"][0]
    log(f"Magnetics: kriged {kr_id} (+ std {kr_sd_id}); levelled grid {levg_id}")

    step('Gravity: drift, reduction with terrain correction, gridding')
    # Gravity (SYNTHETIC ground survey, relative readings): register, drift + full reduction with terrain correction, grid
    gbase = json.loads((samples / "synthetic_gravity_base.json").read_text())
    grav = imp(upload(samples / "synthetic_gravity_stations_utm23s.csv"), name="Gravity stations (synthetic)",
               x_field="X", y_field="Y", assign_crs="EPSG:31983")
    c.put(f"/api/datasets/{grav['id']}/geophysics", json={
        "method": "gravity", "channel": "READING", "channel_kind": "relative_reading", "units": "meter units", "data_status": "raw",
        "survey": {"name": "Synthetic ground gravity survey", "platform": "ground", "instrument": "relative meter (synthetic)"},
        "gravity": {"elevation_field": "ELEV", "height_type": "ellipsoidal", "station_field": "STATION", "time_field": "TIME_H", "base_field": "BASE",
                    "base_gravity_mgal": gbase["gravity_mgal"], "calibration_factor": gbase["calibration_factor"], "datum": "synthetic base BASE-1"},
    }).raise_for_status()
    red_id = job("gravity.reduce", {"survey": grav["id"]}, {"density": 2.67, "terrain_dem_id": dem["id"],
                                                          "output_name": "Gravity stations — reduced (synthetic)"})
    cba_id = job("geophysics.grid", {"survey": red_id}, {"cell_size": 100, "method": "cubic", "blank_distance": 600, "exclude_flagged": False,
                                                        "output_name": "Complete Bouguer anomaly 100 m (synthetic)"})
    cs = c.get(f"/api/datasets/{cba_id}").json()["metadata"]["stats"][0]
    log("Gravity: reduced and gridded (complete Bouguer anomaly)")

    step('Resistivity/IP: QC and inversion')
    # Resistivity / IP (SYNTHETIC line across the NE fault): import, QC, SimPEG inversion
    einfo = json.loads((samples / "synthetic_ert_line.json").read_text())
    up_e = upload(samples / "synthetic_ert_line.ohm")
    ert_ds = c.post(f"/api/projects/{pid}/ert/import", params={"upload_id": up_e["upload_id"]}, json={
        "name": "ERT/IP line across the fault (synthetic)", "path": up_e["items"][0]["path"], "format": "unified", "crs": einfo["crs"],
        "line_start": einfo["line_start"], "azimuth": einfo["azimuth_grid_deg"], "elevation": "file"}).raise_for_status().json()
    eqc = c.post(f"/api/datasets/{ert_ds['id']}/ert/qc", json={}).raise_for_status().json()
    ert_model_id = job("resistivity.invert", {"survey": ert_ds["id"]}, {"max_iter": 12, "doi": True, "output_name": "ERT/IP line — inverted model (synthetic)"})
    # a repeat survey of the same line after an infiltration (SYNTHETIC), for the time-lapse inversion (run by the user)
    up_m = upload(samples / "synthetic_ert_line_monitor.ohm")
    ert_mon = c.post(f"/api/projects/{pid}/ert/import", params={"upload_id": up_m["upload_id"]}, json={
        "name": "ERT line — repeat survey after infiltration (synthetic)", "path": up_m["items"][0]["path"], "format": "unified", "crs": einfo["crs"],
        "line_start": einfo["line_start"], "azimuth": einfo["azimuth_grid_deg"], "elevation": "file"}).raise_for_status().json()
    c.post(f"/api/datasets/{ert_mon['id']}/ert/qc", json={}).raise_for_status()
    # four parallel lines over a 3-D lens and dyke (SYNTHETIC), for the 3-D inversion (run by the user)
    e3info = json.loads((samples / "synthetic_ert3d.json").read_text())
    for ln in e3info["lines"]:
        up3 = upload(samples / ln["file"])
        d3 = c.post(f"/api/projects/{pid}/ert/import", params={"upload_id": up3["upload_id"]}, json={
            "name": f"ERT 3-D grid {ln['file'][-9:-4].replace('line', 'line ')} (synthetic)", "path": up3["items"][0]["path"], "format": "unified",
            "crs": e3info["crs"], "line_start": ln["line_start"], "azimuth": ln["azimuth_grid_deg"], "elevation": "file"}).raise_for_status().json()
        c.post(f"/api/datasets/{d3['id']}/ert/qc", json={}).raise_for_status()
    log(f"ERT: QC flagged {eqc['n_flagged']}, inverted model {ert_model_id}")

    step('Radiometrics: grids, ternary image, ratios')
    # Radiometrics (SYNTHETIC airborne gamma-ray, already corrected concentrations): register, grids, ternary, dose rate/ratios
    rad = imp(upload(samples / "synthetic_radiometrics_utm23s.csv"), name="Gamma-ray survey (synthetic)",
              x_field="X", y_field="Y", assign_crs="EPSG:31983")
    c.put(f"/api/datasets/{rad['id']}/geophysics", json={
        "method": "radiometrics", "channel": "K_PCT", "channel_kind": "concentration", "units": "%", "line_field": "LINE", "order_field": "FID",
        "data_status": "corrected", "survey": {"name": "Synthetic airborne gamma-ray survey", "platform": "airborne", "line_spacing_m": 100, "sensor_height_m": 60},
        "radiometrics": {"k_field": "K_PCT", "u_field": "EU_PPM", "th_field": "ETH_PPM", "k_units": "%", "u_units": "ppm", "th_units": "ppm",
                         "corrections_applied": "synthetic concentrations (no spectral processing simulated)"},
    }).raise_for_status()
    rgrid = {ch: job("geophysics.grid", {"survey": rad["id"]}, {"channel": ch, "cell_size": 50, "method": "cubic", "blank_distance": 200, "exclude_flagged": False,
                                                                 "output_name": f"{ch} grid 50 m (synthetic)"}) for ch in ("K_PCT", "ETH_PPM", "EU_PPM")}
    tern_id = job("radiometrics.ternary", {"k": rgrid["K_PCT"], "th": rgrid["ETH_PPM"], "u": rgrid["EU_PPM"]}, {"output_name": "Ternary K–eTh–eU (synthetic)"})
    rad_der = job("radiometrics.derived", {"survey": rad["id"]}, {})
    # 256-channel spectra of three lines (SYNTHETIC) → system file → NASVD (3 components, from the singular values) and the
    # IAEA-TECDOC-1363 corrections → K %, eU ppm, eTh ppm
    gsys = json.loads((samples / "synthetic_gamma_system.json").read_text())
    gspec = imp(upload(samples / "synthetic_gamma_spectra_utm23s.csv"), name="Gamma-ray spectra, 3 lines (synthetic)", x_field="X", y_field="Y", assign_crs="EPSG:31983")
    gamma_id = job("radiometrics.spectral", {"spectra": gspec["id"]}, {
        "spectrum_prefix": gsys["spectrum_prefix"], "gain_kev": gsys["gain_kev"], "offset_kev": gsys["offset_kev"], "live_time_field": gsys["live_time_field"],
        "cosmic_field": gsys["cosmic_field"], "cosmic_units": gsys["cosmic_units"], "height_field": gsys["height_field"],
        "temperature_field": gsys["temperature_field"], "pressure_field": gsys["pressure_field"], "nasvd_components": 3,
        "calibration": {k: gsys[k] for k in ("aircraft_cps", "cosmic_per_cps", "radon_cps", "stripping", "attenuation_per_m", "sensitivity", "nominal_height_m")},
        "output_name": "Gamma-ray spectra → K, eU, eTh (synthetic)"})
    log(f"Radiometrics: grids {list(rgrid)}, ternary {tern_id}, derived {rad_der}, spectra {gamma_id}")

    step('Seismic: import and filtering')
    # Seismic (SYNTHETIC post-stack line along A–A′; CDP X/Y in the trace headers)
    up_s = upload(samples / "synthetic_seismic_line_utm23s.sgy")
    seis = c.post(f"/api/projects/{pid}/seismic/import", params={"upload_id": up_s["upload_id"]}, json={
        "name": "Seismic line A–A′ (synthetic)", "path": up_s["items"][0]["path"], "crs": "EPSG:31983", "coordinates": "cdp", "domain": "time"}).raise_for_status().json()
    seis_f = job("seismic.filter", {"line": seis["id"]}, {"low": 8, "high": 60, "agc_ms": 250, "output_name": "Seismic line A–A′ — 8–60 Hz, AGC 250 ms (synthetic)"})
    # Horizons picked on the stored line as an interpreter would: seeds clicked on each reflector on both sides of the fault
    # (times a few ms off the event, then snapped), best-first tracking on 10–60 Hz band-passed traces; the weaker R2 needs
    # seeds every ~100 traces. R4, the weakest reflector, is left unpicked: the tracker stops in its noise.
    import csv as _csv

    with open(samples / "synthetic_seismic_horizons_truth.csv", newline="") as fh:
        tru = list(_csv.DictReader(line for line in fh if not line.startswith("#")))
    hz_def = [("R1", "peak", "#e8590c", (20, 380)), ("R2", "trough", "#1c7ed6", (20, 120, 220, 300, 390)), ("R3", "peak", "#2f9e44", (20, 380)),
              ("R5", "peak", "#ae3ec9", (20, 380))]
    for r, ev, col, seeds in hz_def:
        h = c.post(f"/api/datasets/{seis['id']}/seismic/horizons", json={"name": f"{r} (synthetic reflector)", "event": ev, "colour": col}).raise_for_status().json()
        c.post(f"/api/seismic/horizons/{h['id']}/track", json={"base_version": h["version"], "seeds": [
            {"trace": s_, "t_ms": float(tru[s_][f"{r}_TWT_MS"]) + (3.0 if i % 2 else -3.0)} for i, s_ in enumerate(seeds)]}).raise_for_status()
    hz_pts = job("seismic.horizon_export", {"line": seis["id"]}, {"horizon": "R3 (synthetic reflector)", "output_name": "Horizon R3 — two-way time (synthetic)"})
    # Time → depth with the checkshot survey of well SYN-S1 (SYNTHETIC, 0.5 ms picking noise); the sample defines no datum
    # elevation, so the seismic reference datum is left at 0 m and ELEV_M = −depth.
    with open(samples / "synthetic_seismic_checkshot_syn_s1.csv", newline="") as fh:
        chk = list(_csv.DictReader(line for line in fh if not line.startswith("#")))
    hz_depth = job("seismic.horizons_to_depth", {"line": seis["id"]}, {
        "model": "table", "table": [f"{r_['TWT_MS']}:{r_['DEPTH_M']}" for r_ in chk], "datum_elevation_m": 0,
        "output_name": "Horizons A–A′ — depth, checkshot SYN-S1 (synthetic)"})
    log(f"Seismic: {seis['metadata']['seismic']['n_traces']} traces, filtered copy {seis_f}, horizons {len(hz_def)}, R3 points {hz_pts}, "
        f"depth points {hz_depth}")

    step('Electromagnetics: FDEM conductivity, TDEM resistivity')
    # Electromagnetics (SYNTHETIC): ground FDEM (EM34-style HCP), central-loop TDEM soundings along A–A′, an airborne TDEM line
    fsys = json.loads((samples / "synthetic_fdem_system.json").read_text())
    fdem_ds = imp(upload(samples / "synthetic_fdem_ground_utm23s.csv"), name="FDEM ground survey (synthetic)",
                  x_field="X", y_field="Y", assign_crs="EPSG:31983")
    c.put(f"/api/datasets/{fdem_ds['id']}/geophysics", json={
        "method": "electromagnetics", "channel": "Q_10M_PPM", "channel_kind": "em_response", "units": "ppm", "line_field": "LINE", "order_field": "FID",
        "data_status": "corrected", "survey": {"name": "Synthetic ground FDEM survey", "platform": "ground", "line_spacing_m": 200},
        "em": {"system": "fdem", "height_m": 0, "station_field": "STATION", "fdem_channels": [ch | {"coil": "HCP", "units": "ppm"} for ch in fsys["channels"]]},
    }).raise_for_status()
    sig_id = job("em.fdem_apparent_conductivity", {"survey": fdem_ds["id"]}, {"method": "halfspace", "output_name": "FDEM σa — half-space (synthetic)"})
    sig_grid = job("geophysics.grid", {"survey": sig_id}, {"channel": "sa_hcp_1600hz_20m", "cell_size": 50, "method": "linear", "blank_distance": 150,
                                                          "exclude_flagged": False, "transform": "log10", "output_name": "σa HCP 1600 Hz 20 m grid (synthetic)"})
    tsys = json.loads((samples / "synthetic_tdem_system.json").read_text())
    tdem_ds = imp(upload(samples / "synthetic_tdem_soundings_utm23s.csv"), name="TDEM soundings A–A′ (synthetic)",
                  x_field="X", y_field="Y", assign_crs="EPSG:31983")
    c.put(f"/api/datasets/{tdem_ds['id']}/geophysics", json={
        "method": "electromagnetics", "channel": "G10", "channel_kind": "em_response", "units": tsys["units"], "line_field": "LINE", "order_field": "DIST_M",
        "data_status": "corrected", "survey": {"name": "Synthetic central-loop TDEM soundings", "platform": "ground"},
        "em": {"system": "tdem", "tdem_gates": tsys["gates"], "tdem_units": tsys["units"], "configuration": "central_loop",
               "tx_loop_side_m": tsys["tx_loop_side_m"], "turn_off_ramp_s": 0, "station_field": "STATION"},
    }).raise_for_status()
    rho_id = job("em.tdem_apparent_resistivity", {"survey": tdem_ds["id"]}, {"method": "halfspace", "output_name": "TDEM ρa — half-space (synthetic)"})
    em1d_id = job("em.invert_1d", {"survey": tdem_ds["id"]}, {"output_name": "TDEM soundings A–A′ — 1-D models (synthetic)"})
    lci_id = job("em.invert_1d", {"survey": tdem_ds["id"]}, {"mode": "lci", "output_name": "TDEM soundings A–A′ — LCI models (synthetic)"})
    # airborne TDEM line (generic helicopter-style system: polygonal loop at a height, offset receiver, trapezoidal waveform)
    asys = json.loads((samples / "synthetic_aem_system.json").read_text())
    aem_ds = imp(upload(samples / "synthetic_aem_line_utm23s.csv"), name="Airborne TDEM line L1010 (synthetic)", x_field="X", y_field="Y", assign_crs="EPSG:31983")
    c.put(f"/api/datasets/{aem_ds['id']}/geophysics", json={
        "method": "electromagnetics", "channel": "Z08", "channel_kind": "em_response", "units": asys["units"], "line_field": "LINE", "order_field": "DIST_M",
        "data_status": "corrected", "survey": {"name": "Synthetic airborne TDEM line", "platform": "airborne"},
        "em": {"system": "tdem", "tdem_gates": asys["gates"], "tdem_units": asys["units"], "configuration": "airborne", "tx_model": asys["tx_model"],
               "tx_loop_vertices_m": asys["tx_loop_vertices_m"], "rx_offset_m": asys["rx_offset_m"], "rx_component": asys["rx_component"],
               "tdem_sign": asys["tdem_sign"], "height_field": asys["height_field"], "waveform": asys["waveform"], "station_field": "FID"},
    }).raise_for_status()
    aem1d_id = job("em.invert_1d", {"survey": aem_ds["id"]}, {"stride": 2, "floor": 0.001, "output_name": "Airborne TDEM L1010 — 1-D models (synthetic)"})
    # airborne FDEM line (generic helicopter bird, 5 frequencies HCP) crossing a susceptible (magnetite-bearing) segment
    hsys = json.loads((samples / "synthetic_hem_system.json").read_text())
    hem_ds = imp(upload(samples / "synthetic_hem_line_utm23s.csv"), name="Airborne FDEM line L1020 (synthetic)", x_field="X", y_field="Y", assign_crs="EPSG:31983")
    c.put(f"/api/datasets/{hem_ds['id']}/geophysics", json={
        "method": "electromagnetics", "channel": "Q8200", "channel_kind": "em_response", "units": "ppm", "line_field": "LINE", "order_field": "DIST_M",
        "data_status": "corrected", "survey": {"name": "Synthetic helicopter FDEM line", "platform": "airborne"},
        "em": {"system": "fdem", "height_field": hsys["height_field"], "station_field": "FID",
               "fdem_channels": [ch | {"coil": hsys["coil"], "units": hsys["units"]} for ch in hsys["channels"]]},
    }).raise_for_status()
    hem1d_id = job("em.invert_1d", {"survey": hem_ds["id"]}, {"stride": 4, "rel_error": 0.02, "floor": 5.0, "invert_susceptibility": True,
                                                              "output_name": "Airborne FDEM L1020 — 1-D models with susceptibility (synthetic)"})
    log(f"EM: FDEM σa {sig_id} (grid {sig_grid}), TDEM ρa {rho_id}, 1-D models {em1d_id}, LCI {lci_id}, airborne 1-D models {aem1d_id}, "
        f"airborne FDEM with susceptibility {hem1d_id}")

    step('Lidar: ground classification, DTM, height above ground')
    # Lidar tile (SYNTHETIC, delivered unclassified): import, ground classification, DTM and height above ground
    pc = imp(upload(samples / "synthetic_lidar_unclassified_utm23s.laz"), name="Lidar tile (synthetic)")
    pc_cl = job("pointcloud.classify_ground", {"cloud": pc["id"]}, {"output_name": "Lidar tile — ground classified (synthetic)"})
    pc_dtm = job("pointcloud.rasterize", {"cloud": pc_cl}, {"product": "dtm", "resolution_m": 2.0, "output_name": "Lidar DTM 2 m (synthetic)"})
    pc_chm = job("pointcloud.rasterize", {"cloud": pc_cl}, {"product": "chm", "resolution_m": 2.0, "output_name": "Lidar height above ground 2 m (synthetic)"})
    pc_fp = pc["metadata"]["pointcloud"]["footprint_layer"]
    log(f"Lidar: {pc['feature_count']} points, classified {pc_cl}, DTM {pc_dtm}, CHM {pc_chm}")

    step('Terrain: contours and statistics per unit')
    # Contours of the DEM and zonal statistics of elevation per mapped unit (raster tools)
    cont_id = job("raster.contours", {"raster": dem["id"]}, {"interval": 25.0, "index_every": 4, "output_name": "Contours 25 m (synthetic DEM)"})
    zs_id = job("raster.zonal_stats", {"raster": dem["id"], "zones": units["id"]}, {"output_name": "Elevation statistics per unit (synthetic)"})
    log(f"Contours {cont_id}, zonal statistics {zs_id}")

    step('3-D geological model (GemPy)')
    # 3-D geological model (GemPy) from the mapped contacts and the foliation/bedding measurements (an interpretation)
    gm_spec = {"name": "3-D model — metamorphic pile (synthetic)", "extent": [600000, 610000, 7792500, 7800000, -240, 1110], "resolution": [50, 40, 30],
               "series": [{"name": "Metamorphic pile", "kind": "stratigraphic", "relation": "erode", "units": ["Pmv", "Pms"]}], "basement": "Pmq",
               "colors": {"Pmq": "#e8d9a8", "Pms": "#b8c9a1", "Pmv": "#7fa58a"},
               "sources": [{"type": "map_units", "dataset_id": units["id"], "unit_field": "unit_code", "spacing_m": 100},
                           {"type": "orientations", "dataset_id": struct["id"], "unit": "Pms", "convention": "dip_direction", "azimuth_field": "dip_direction",
                            "dip_field": "dip", "azimuth_reference": "true_north", "filter_field": "structure_type", "filter_values": ["foliation", "bedding"]}]}
    r = c.post(f"/api/projects/{pid}/jobs", json={"operation": "geomodel.compute", "inputs": {"dem": dem["id"]}, "parameters": gm_spec})
    if r.status_code >= 400:
        raise DemoError(f"geomodel rejected: {r.text}")
    for _ in range(1200):
        jj = c.get(f"/api/jobs/{r.json()['id']}").json()
        if jj["status"] in ("succeeded", "failed"):
            break
        time.sleep(0.5)
    if jj["status"] != "succeeded":
        raise DemoError(f"geomodel failed: {jj.get('error')}")
    gm_id, gm_map_id = jj["output_dataset_ids"]
    log(f"3-D model {gm_id} (geological map {gm_map_id})")

    step("Drillholes: 4 m composites and a fitted variogram")
    job("borehole.composite", {"boreholes": bh["id"]},
        {"table": "assay", "output_table": "comp_4m", "fields": [{"name": "Au_ppm"}, {"name": "Cu_ppm"}], "length": 4})
    src = {"table": "comp_4m", "field": "Au_ppm"}
    # Lag = the composite length: the Au grades are correlated over about 20 m along the holes, so the structure is
    # only visible at short lags (at 25 m lags the variogram is already at the sill).
    ex = c.post(f"/api/datasets/{bh['id']}/boreholes/variogram/experimental", json={
        **src, "directions": [{"azimuth": 0, "dip": 0, "angle_tol": 90, "label": "omnidirectional"}], "lag": 4, "n_lags": 15,
    }).raise_for_status().json()
    var_au = (ex.get("data") or {}).get("variance") or 1.0
    start = {"nugget": 0.1 * var_au, "structures": [{"type": "spherical", "sill": 0.9 * var_au, "ranges": [20, 20, 20]}],
             "azimuth": 0, "dip": 0, "rake": 0}
    ft = c.post(f"/api/projects/{pid}/variograms/fit", json={"experimental": ex["directions"], "model": start,
                                                             "data_variance": var_au}).raise_for_status().json()
    vm = ft["model"]
    r0 = vm["structures"][0]["ranges"][0]
    vm["structures"][0]["ranges"] = [r0, r0, r0]  # omnidirectional fit: isotropic model (stated in the notes)
    c.post(f"/api/projects/{pid}/variograms", json={
        "name": "Au 4 m composites (omnidirectional)", "dataset_id": bh["id"], "source": src, "model": vm,
        "experimental": ex, "fit": {k: ft[k] for k in ft if k != "curves"},
        "notes": (f"Demo, SYNTHETIC data. Fitted to the omnidirectional experimental variogram (lag 4 m), so the model is "
                  f"isotropic; the pairs are along the holes. Range about {r0:.0f} m, while the 7 holes are about 2 km "
                  "apart: no pair between holes falls within the range, so a block model between the holes would not be "
                  "supported by these data and none is built.")}).raise_for_status()
    log(f"Variogram: range {r0:.0f} m, nugget {vm['nugget']:.3g}")
    # Declustering (2 km cells: one per hole, so each hole counts equally) and global change of support for 10 m blocks
    gs = c.get(f"/api/datasets/{bh['id']}/boreholes/stats", params={**src, "decluster": True, "decluster_cell": 2000}).raise_for_status().json()
    dcl = gs["groups"]["All"]["declustering"]
    vid = next(v["id"] for v in c.get(f"/api/projects/{pid}/variograms").json() if v["name"].startswith("Au 4 m"))
    cos = c.post(f"/api/variograms/{vid}/change-of-support", json={
        "block_size": [10, 10, 5], "decluster": {"cell_size": 2000}}).raise_for_status().json()
    log(f"Declustered Au mean {dcl['naive_mean']:.3f} -> {dcl['mean']:.3f} ppm; 10 x 10 x 5 m blocks: variance "
        f"{cos['variance_reduction']:.0%} of the samples', r = {cos['r']:.2f}")
    # Indicator variograms at the median, upper quartile and ninth decile (for multiple-indicator kriging). Each is fitted
    # freely; when the fit cannot settle (no structure at the 4 m lag spacing: range or sill at their bounds), it is refitted
    # with the range fixed at that of the grade variogram, and the notes say so.
    desc = gs["groups"]["All"]["describe"]
    ind_log = []
    for q, label in (("p50", "median"), ("p75", "upper quartile"), ("p90", "ninth decile")):
        t = float(f"{desc[q]:.3g}")
        exi = c.post(f"/api/datasets/{bh['id']}/boreholes/variogram/experimental", json={
            **src, "indicator_threshold": t, "directions": [{"azimuth": 0, "dip": 0, "angle_tol": 90, "label": "omnidirectional"}],
            "lag": 4, "n_lags": 15}).raise_for_status().json()
        pv = exi["data"]["variance"]
        start = {"nugget": 0.6 * pv, "structures": [{"type": "spherical", "sill": 0.4 * pv, "ranges": [40, 40, 40]}],
                 "azimuth": 0, "dip": 0, "rake": 0}
        fti = c.post(f"/api/projects/{pid}/variograms/fit", json={"experimental": exi["directions"], "model": start,
                                                                  "data_variance": pv}).raise_for_status().json()
        fixed = any("upper bound" in w or "data variance" in w for w in fti["warnings"])
        if fixed:
            start["structures"][0]["ranges"] = [r0, r0, r0]
            fti = c.post(f"/api/projects/{pid}/variograms/fit", json={"experimental": exi["directions"], "model": start,
                                                                      "data_variance": pv, "fix_ranges": True}).raise_for_status().json()
        vi = fti["model"]
        ri = vi["structures"][0]["ranges"][0]
        vi["structures"][0]["ranges"] = [ri, ri, ri]
        share = vi["structures"][0]["sill"] / max(vi["nugget"] + vi["structures"][0]["sill"], 1e-12)
        c.post(f"/api/projects/{pid}/variograms", json={
            "name": f"Au 4 m ≤ {t:g} ppm ({label} indicator)", "dataset_id": bh["id"],
            "source": {**src, "indicator_threshold": t}, "model": vi, "experimental": exi,
            "fit": {k: fti[k] for k in fti if k != "curves"},
            "notes": (f"Demo, SYNTHETIC data. Indicator 1 where Au ≤ {t:g} ppm (the {label} of the 4 m composites); "
                      f"proportion below {exi['data']['indicator']['proportion_below']:.2f}. Omnidirectional, so isotropic. "
                      + (f"No spatial structure at the 4 m lag spacing (the experimental points scatter around p(1 − p)); "
                         f"refitted with the range fixed at {r0:.0f} m, the range of the grade variogram, so the model is "
                         f"almost pure nugget ({share:.0%} of the sill structured). "
                         if fixed else f"Range {ri:.0f} m, {share:.0%} of the sill structured. ")
                      + "For multiple-indicator kriging; no block model is built: the holes are about 2 km apart.")}).raise_for_status()
        ind_log.append(f"{label} {t:g}: {'nugget only' if fixed else f'range {ri:.0f} m'}, {share:.0%} structured")
    log("Indicator variograms (Au): " + "; ".join(ind_log))

    # Coregionalisation of Au with Cu. In these synthetic data the two are generated independently, so the cross
    # variogram scatters around zero and co-kriging cannot improve on kriging: the demo shows the tool saying so.
    csrc = {**src, "secondary_field": "Cu_ppm"}
    cexp = c.post(f"/api/datasets/{bh['id']}/boreholes/coregionalisation/experimental", json={
        **csrc, "directions": [{"azimuth": 0, "dip": 0, "angle_tol": 90, "label": "omnidirectional"}], "lag": 4,
        "n_lags": 15}).raise_for_status().json()
    cfit = c.post(f"/api/projects/{pid}/coregionalisation/fit", json={
        "variables": cexp["variables"], "experimental": cexp["variograms"],
        "structures": [{"type": "spherical", "ranges": [r0, r0, r0]}]}).raise_for_status().json()
    rho = cexp["data"]["correlation"]
    c.post(f"/api/projects/{pid}/coregionalisations", json={
        "name": "Au with Cu, 4 m composites (coregionalisation)", "dataset_id": bh["id"], "source": csrc,
        "model": cfit["model"], "experimental": cexp, "fit": {"stats": cfit["stats"], "correlation": cfit["correlation"]},
        "notes": (f"Demo, SYNTHETIC data. Au and Cu are generated independently in these data: correlation {rho:.2f} "
                  f"at the {cexp['data']['isotopic']} composites. Structure range fixed at {r0:.0f} m (the Au grade "
                  "variogram); sills fitted by Goulard–Voltz. Co-kriging with this model adds almost nothing to kriging, "
                  "which is the correct outcome for uncorrelated variables.")}).raise_for_status()
    log(f"Coregionalisation Au–Cu: correlation {rho:.2f}, Goulard–Voltz in {cfit['stats']['iterations']} sweeps")
    sgs = c.get(f"/api/datasets/{sig_grid}").json()["metadata"]["stats"][0]

    step('Layers, styles and map view')
    uniq = c.get(f"/api/datasets/{units['id']}/unique-values", params={"field": "unit_code"}).json()
    feats = c.get(f"/api/datasets/{units['id']}/features", params={"limit": 100}).json()["features"]
    color = {f["properties"]["unit_code"]: f["properties"]["color"] for f in feats}
    dem_stats = dem["metadata"]["stats"][0]

    def vec(ds, name, filter=None, **style):
        base = {"mode": "single", "fill": "#4e79a7", "fillOpacity": 0.6, "stroke": "#222222", "strokeWidth": 1, "pointRadius": 4}
        return {"id": uid(), "type": "layer", "kind": "vector", "datasetId": ds["id"], "name": name, "visible": True,
                "opacity": 1, "vectorStyle": {**base, **style}, "filter": filter}

    lith_vals = c.get(f"/api/datasets/{der['intervals']['lithology']}/unique-values", params={"field": "LITH"}).json()
    pal = ["#4e79a7", "#f28e2b", "#e15759", "#76b7b2", "#59a14f", "#edc948", "#b07aa1", "#9c755f", "#bab0ac"]
    dh_group = {"id": uid(), "type": "group", "name": "Drillholes", "visible": True, "expanded": True, "children": [
        vec({"id": der["collars"]}, "Collars", fill="#ffffff", stroke="#1d2a33", strokeWidth=1.6, pointRadius=4.5),
        vec({"id": der["intervals"]["assay"]}, "Au (ppm), 2 m samples", mode="graduated", field="Au_ppm", strokeWidth=6,
            classes=[{"min": 0, "max": 0.1, "color": "#ffffb2"}, {"min": 0.1, "max": 0.3, "color": "#fecc5c"},
                     {"min": 0.3, "max": 1, "color": "#fd8d3c"}, {"min": 1, "max": 100, "color": "#bd0026"}]),
        vec({"id": der["intervals"]["lithology"]}, "Downhole lithology", mode="categorized", field="LITH", strokeWidth=6, visible_=False,
            categories=[{"value": v["value"], "color": pal[i % len(pal)], "label": v["value"]} for i, v in enumerate(lith_vals) if v["value"]]),
        vec({"id": der["traces"]}, "Traces", stroke="#1d2a33", fill="#1d2a33", strokeWidth=1.2),
    ]}
    for ch in dh_group["children"]:
        if ch["vectorStyle"].pop("visible_", True) is False:
            ch["visible"] = False
    layers = [
        dh_group,
        {"id": uid(), "type": "group", "name": "Observations", "visible": True, "expanded": True, "children": [
            vec(struct, "Planar structures", filter={"field": "structure_type", "op": "ne", "value": "mineral_lineation"}, mode="structural", structural={
                "convention": "dip_direction/dip", "azimuthField": "dip_direction", "inclinationField": "dip",
                "typeField": "structure_type", "color": "#1d2a33", "size": 1, "labels": True}),
            vec(struct, "Mineral lineations", filter={"field": "structure_type", "op": "eq", "value": "mineral_lineation"}, mode="structural", structural={
                "convention": "trend/plunge", "azimuthField": "trend", "inclinationField": "plunge",
                "typeField": "structure_type", "color": "#7b2cbf", "size": 1, "labels": True}),
            vec(soils, "Soil samples — Au ppm", mode="graduated", field="Au_ppm", pointRadius=4, ramp="YlOrBr",
                classes=[{"min": 0, "max": 0.1, "color": "#fff7bc"}, {"min": 0.1, "max": 0.3, "color": "#fec44f"},
                         {"min": 0.3, "max": 1, "color": "#ec7014"}, {"min": 1, "max": 10, "color": "#8c2d04"}]),
        ]},
        {"id": uid(), "type": "group", "name": "Geology", "visible": True, "expanded": True, "children": [
            vec({"id": gm_map_id}, "Modelled geological map (3-D model)", mode="categorized", field="unit", fillOpacity=0.55, strokeWidth=0.4, visible_=False,
                categories=[{"value": u, "color": col, "label": u} for u, col in gm_spec["colors"].items()]),
            vec(faults, "Faults", mode="fault", fault={"typeField": "fault_type", "certaintyField": "certainty",
                                                       "sideField": "hanging_wall_side", "color": "#c92a2a", "width": 2.4}),
            vec(units, "Geological units", mode="categorized", field="unit_code", fillOpacity=0.55, strokeWidth=0.8,
                patternField="pattern", patternColor="#4a4a4a",
                categories=[{"value": u["value"], "color": color.get(u["value"], "#cccccc"), "label": u["value"]} for u in uniq]),
        ]},
        {"id": uid(), "type": "group", "name": "Lidar", "visible": True, "expanded": False, "children": [
            vec({"id": pc_fp}, "Lidar tile footprint", fill="#ffffff", fillOpacity=0.0, stroke="#f08c00", strokeWidth=2),
            {"id": uid(), "type": "layer", "kind": "raster", "datasetId": pc_chm, "name": "Height above ground (lidar)", "visible": False, "opacity": 0.9,
             "rasterStyle": {"mode": "pseudocolor", "bands": [1], "cmap": "viridis", "vmin": [0], "vmax": [15], "resampling": "nearest"}},
            {"id": uid(), "type": "layer", "kind": "raster", "datasetId": pc_dtm, "name": "Lidar DTM 2 m", "visible": False, "opacity": 1,
             "rasterStyle": {"mode": "pseudocolor", "bands": [1], "cmap": "terrain", "vmin": [dem_stats["p2"]], "vmax": [dem_stats["p98"]], "resampling": "bilinear"}},
        ]},
        {"id": uid(), "type": "group", "name": "Geophysics", "visible": True, "expanded": True, "children": [
            vec({"id": rho_id}, "TDEM soundings (ρa)", pointRadius=4.5, fill="#f59f00", stroke="#1d2a33", strokeWidth=1),
            {"id": uid(), "type": "layer", "kind": "raster", "datasetId": sig_grid, "name": "FDEM σa HCP 1600 Hz 20 m", "visible": False, "opacity": 0.85,
             "rasterStyle": {"mode": "pseudocolor", "bands": [1], "cmap": "viridis", "vmin": [sgs["p2"]], "vmax": [sgs["p98"]], "resampling": "bilinear"}},
            vec({"id": seis["metadata"]["seismic"]["line_layer"]}, "Seismic line A–A′", stroke="#0b7285", strokeWidth=2.2),
            {"id": uid(), "type": "layer", "kind": "raster", "datasetId": tern_id, "name": "Radiometric ternary K–eTh–eU", "visible": False, "opacity": 0.9,
             "rasterStyle": {"mode": "rgb", "bands": [1, 2, 3], "cmap": "gray", "vmin": [0, 0, 0], "vmax": [255, 255, 255], "resampling": "bilinear"}},
            vec({"id": ert_ds["metadata"]["ert"]["electrodes_layer"]}, "ERT electrodes", pointRadius=3, fill="#7048e8", stroke="#ffffff", strokeWidth=1),
            vec(mag, "Aeromag samples (TMI)", pointRadius=1.5, fill="#495057", stroke="#495057", strokeWidth=0, visible_=False),
            {"id": uid(), "type": "layer", "kind": "raster", "datasetId": kr_sd_id, "name": "TMI kriging standard deviation", "visible": False,
             "opacity": 0.85, "rasterStyle": {"mode": "pseudocolor", "bands": [1], "cmap": "viridis", "vmin": [kss["p2"]], "vmax": [kss["p98"]],
                                              "resampling": "bilinear"}},
            {"id": uid(), "type": "layer", "kind": "raster", "datasetId": kr_id, "name": "TMI ordinary kriging", "visible": False, "opacity": 0.85,
             "rasterStyle": {"mode": "pseudocolor", "bands": [1], "cmap": "turbo", "vmin": [krs["p2"]], "vmax": [krs["p98"]], "resampling": "bilinear"}},
            vec({"id": xing_id}, "Levelling: line crossings", pointRadius=2.5, fill="#e8590c", stroke="#ffffff", strokeWidth=0.6, visible_=False),
            {"id": uid(), "type": "layer", "kind": "raster", "datasetId": levg_id, "name": "Levelled TMI (levelling block)", "visible": False,
             "opacity": 0.9, "rasterStyle": {"mode": "pseudocolor", "bands": [1], "cmap": "turbo", "vmin": [lgs["p2"]], "vmax": [lgs["p98"]],
                                             "resampling": "bilinear"}},
            {"id": uid(), "type": "layer", "kind": "raster", "datasetId": rtp_id, "name": "TMI reduced to pole", "visible": False, "opacity": 0.85,
             "rasterStyle": {"mode": "pseudocolor", "bands": [1], "cmap": "turbo", "vmin": [rs["p2"]], "vmax": [rs["p98"]], "resampling": "bilinear"}},
            vec({"id": red_id}, "Gravity stations (CBA)", mode="graduated", field="cba_mgal", pointRadius=4, visible_=False,
                classes=[{"min": -10, "max": 2, "color": "#2b83ba"}, {"min": 2, "max": 5, "color": "#abdda4"},
                         {"min": 5, "max": 8, "color": "#fdae61"}, {"min": 8, "max": 30, "color": "#d7191c"}]),
            {"id": uid(), "type": "layer", "kind": "raster", "datasetId": cba_id, "name": "Complete Bouguer anomaly", "visible": False, "opacity": 0.85,
             "rasterStyle": {"mode": "pseudocolor", "bands": [1], "cmap": "RdBu_r", "vmin": [cs["p2"]], "vmax": [cs["p98"]], "resampling": "bilinear"}},
        ]},
        {"id": uid(), "type": "group", "name": "Terrain analysis", "visible": True, "expanded": False, "children": [
            vec({"id": cont_id}, "Contours 25 m (index 100 m)", mode="categorized", field="index", stroke="#6b4f2c", strokeWidth=0.7, visible_=False,
                categories=[{"value": True, "color": "#5a3e1b", "label": "index (100 m)"}, {"value": False, "color": "#9c7a4f", "label": "25 m"}]),
            vec({"id": zs_id}, "Mean elevation per unit", mode="graduated", field="zs_mean", fillOpacity=0.5, visible_=False,
                classes=[{"min": 0, "max": 800, "color": "#ffffcc"}, {"min": 800, "max": 900, "color": "#a1dab4"}, {"min": 900, "max": 1000, "color": "#41b6c4"},
                         {"min": 1000, "max": 3000, "color": "#225ea8"}]),
        ]},
        {"id": uid(), "type": "layer", "kind": "raster", "datasetId": hs_id, "name": "Hillshade", "visible": True, "opacity": 0.55,
         "rasterStyle": {"mode": "pseudocolor", "bands": [1], "cmap": "gray", "vmin": [1], "vmax": [255], "resampling": "bilinear"}},
        {"id": uid(), "type": "layer", "kind": "raster", "datasetId": dem["id"], "name": "Elevation", "visible": True, "opacity": 1,
         "rasterStyle": {"mode": "pseudocolor", "bands": [1], "cmap": "terrain", "vmin": [dem_stats["p2"]], "vmax": [dem_stats["p98"]], "resampling": "bilinear"}},
    ]
    for grp in layers:
        for ch in grp.get("children", []):
            if ch.get("vectorStyle") and ch["vectorStyle"].pop("visible_", True) is False:
                ch["visible"] = False
    b = dem["bounds_wgs84"]
    state = {"layers": layers, "view": {"center": [(b[0] + b[2]) / 2, (b[1] + b[3]) / 2], "zoom": 12.6, "bearing": 0, "pitch": 0},
             "bookmarks": [{"id": uid(), "name": "Granite intrusion (synthetic)", "view": {"center": [-43.9585, -19.9468], "zoom": 14, "bearing": 0, "pitch": 0}}],
             "displayCrs": "EPSG:31983", "coordFormat": "crs",
             "layouts": [{
                 "id": uid(), "name": "Geological map A3 (demo)", "page": {"size": "A3", "orientation": "landscape"},
                 "center": [(b[0] + b[2]) / 2, (b[1] + b[3]) / 2], "scale": 25000,
                 "title": "DEMO — Synthetic geological map (not real data)",
                 "subtitle": "Geological units, faults, structures and drillholes",
                 "author": "TerraForge GIS demonstration project", "organization": "", "date": time.strftime("%Y-%m-%d"),
                 "notes": "All data are SYNTHETIC, generated by scripts/make_sample_data.py. Not real observations.",
                 "sources": "SYNTHETIC data (TerraForge GIS sample data). Map produced with TerraForge GIS.",
                 "grid": {"show": True, "crs": "EPSG:31983", "interval": None},
                 "show": {"legend": True, "northArrow": True, "scaleBar": True, "crsInfo": True, "inset": True},
                 "exportDpi": 300}]}
    c.put(f"/api/projects/{pid}/state", json={"state": state}).raise_for_status()

    step('Cross-section A–A′')
    # Cross-section A-A' through SYN-DH-04 and SYN-DH-03 (holes drilled roughly along the section azimuth)
    h4, h3 = (606300.0, 7795500.0), (605200.0, 7796800.0)
    dx, dy = h3[0] - h4[0], h3[1] - h4[1]
    line = [[h4[0] - 0.8 * dx, h4[1] - 0.8 * dy], [h3[0] + 1.2 * dx, h3[1] + 1.2 * dy]]
    sec = c.post(f"/api/projects/{pid}/sections", json={
        "name": "A–A′", "crs": "EPSG:31983", "line_crs": "EPSG:31983", "line": line, "width": 600,
        "settings": {"dem_id": dem["id"], "layer_ids": [units["id"], faults["id"], struct["id"]], "borehole_dataset_ids": [bh["id"]],
                     "interval_table": "lithology", "interval_field": "LITH", "azimuth_reference_default": "true_north",
                     "profile_raster_ids": [rtp_id, cba_id], "log_curve": "GR"},
        "display": {"ve": 2}}).raise_for_status().json()
    data = c.get(f"/api/sections/{sec['id']}/data").raise_for_status().json()
    step("Cross-section A–A′: interpreted fault and contact")
    feats = _interpretation(data, line, samples)
    r = c.put(f"/api/sections/{sec['id']}/interpretation", json={"base_version": sec.get("interpretation_version", 0),
                                                                  "features": feats})
    if r.status_code >= 400:
        raise DemoError(f"Section interpretation rejected: {r.text}")
    log(f"Section {sec['name']}: {data['length']:.0f} m, {len(data['boreholes'])} holes, {len(data['structures'])} measurements, "
          f"{len(data['line_crossings'])} crossings; interpretation: {len(feats)} feature(s), labelled interpreted")

    step("Cross-section B–B′ and a fence diagram")
    # B-B' bends once: from SYN-DH-05 north-east to a turning point, then east to SYN-DH-06; it crosses A-A'.
    h5, h6 = (604300.0, 7794400.0), (607400.0, 7797900.0)
    line_b = [[h5[0] - 300.0, h5[1] - 400.0], [605900.0, 7796300.0], [h6[0] + 300.0, h6[1] + 150.0]]
    sec_b = c.post(f"/api/projects/{pid}/sections", json={
        "name": "B–B′", "crs": "EPSG:31983", "line_crs": "EPSG:31983", "line": line_b, "width": 600,
        "settings": {"dem_id": dem["id"], "layer_ids": [units["id"], faults["id"], struct["id"]], "borehole_dataset_ids": [bh["id"]],
                     "interval_table": "lithology", "interval_field": "LITH", "azimuth_reference_default": "true_north"},
        "display": {"ve": 2}}).raise_for_status().json()
    data_b = c.get(f"/api/sections/{sec_b['id']}/data").raise_for_status().json()
    feats_b = _interpretation(data_b, line_b, samples)
    if feats_b:
        r = c.put(f"/api/sections/{sec_b['id']}/interpretation", json={"base_version": sec_b.get("interpretation_version", 0),
                                                                        "features": feats_b})
        if r.status_code >= 400:
            raise DemoError(f"Section interpretation rejected: {r.text}")
    fence = c.get(f"/api/projects/{pid}/fence", params={"ids": f"{sec['id']},{sec_b['id']}", "dem_id": dem["id"]})
    fence.raise_for_status()
    log(f"Section {sec_b['name']}: {data_b['length']:.0f} m, {len(data_b['boreholes'])} holes; interpretation: "
        f"{len(feats_b)} feature(s); fence diagram with {len(fence.json()['ties'])} tie(s)")
    return pid


def _down_dip(d0: float, z0: float, apparent_dip: float, depth: float) -> list[list[float]]:
    """Two vertices of a planar trace in section coordinates (d, z, true metres): from the surface point (d0, z0) down
    to `depth` below it along the signed apparent dip (positive = dipping towards A′, increasing d)."""
    import math

    a = max(min(abs(apparent_dip), 89.0), 5.0)
    dd = depth / math.tan(math.radians(a)) * (1 if apparent_dip >= 0 else -1)
    return [[round(d0, 2), round(z0, 2)], [round(d0 + dd, 2), round(z0 - depth, 2)]]


def _interpretation(data: dict, line: list[list[float]], samples: Path) -> list[dict]:
    """A demonstration interpretation of A–A′, built from what the section shows and labelled as interpreted:
    - fault F1: where its mapped trace crosses the section, dipping 70° towards grid azimuth 127.9° as in the
      synthetic resistivity model (synthetic_ert_line.json), projected to its apparent dip on the section;
    - the Pmv/Pms contact: where the mapped contact crosses the section, with the median apparent dip of the planar
      measurements projected onto the section."""
    import math

    from .geology.sections import apparent_dip

    def sec_az(d: float) -> float:
        """Grid azimuth of the section segment at chainage d (sections may bend)."""
        for sg in data["segments"]:
            if sg["d0"] <= d <= sg["d1"]:
                return float(sg["azimuth_grid"])
        return float(data["segments"][-1]["azimuth_grid"])
    topo = data["topography"]

    def z_at(d: float) -> float:
        import numpy as np

        return float(np.interp(d, topo["d"], topo["z"]))

    feats: list[dict] = []
    ert = json.loads((samples / "synthetic_ert_line.json").read_text())
    fz = ert["model"]["fault_zone"]
    for x in data["line_crossings"]:
        if str((x.get("properties") or {}).get("fault_id")) != "F1":
            continue
        ad = apparent_dip(float(ert["azimuth_grid_deg"]), float(fz["dip_deg"]), sec_az(x["d"]))
        feats.append({"id": "demo-fault-f1", "kind": "line", "role": "fault",
                      "coords": _down_dip(x["d"], x["z_surface"], ad, 600.0),
                      "properties": {"label": "F1 (normal)", "certainty": "inferred",
                                     "basis": f"mapped trace + {fz['dip_deg']}° dip of the synthetic ERT fault zone "
                                              f"(apparent dip {ad:.0f}° on this section)"}})
    units = data["surface_units"]
    planar = [s["apparent_dip"] for s in data["structures"] if s.get("kind") == "planar" and s.get("apparent_dip") is not None
              and s.get("label") in ("foliation", "bedding")]
    if len(units) >= 2 and planar:
        planar.sort()
        ad = planar[len(planar) // 2]
        d0 = units[0]["d1"]
        feats.append({"id": "demo-contact-pmv-pms", "kind": "line", "role": "contact",
                      "coords": _down_dip(d0, z_at(d0), ad, 400.0),
                      "properties": {"label": f"{units[0]['label']} / {units[1]['label']} contact", "certainty": "inferred",
                                     "basis": f"mapped contact + median apparent dip of {len(planar)} foliation/bedding "
                                              f"measurements ({ad:.0f}°)"}})
    return feats


STEPS = [
    'Importing geology, terrain and soil samples',
    'Importing drillholes and downhole logs',
    'Checking geological attributes',
    'Computing the hillshade',
    'Magnetics: QC, gridding, reduction to the pole',
    "Magnetics: ordinary kriging with its standard deviation",
    "Magnetics: diurnal correction, tie-line levelling, minimum curvature",
    'Gravity: drift, reduction with terrain correction, gridding',
    'Resistivity/IP: QC and inversion',
    'Radiometrics: grids, ternary image, ratios',
    'Seismic: import and filtering',
    'Electromagnetics: FDEM conductivity, TDEM resistivity',
    'Lidar: ground classification, DTM, height above ground',
    'Terrain: contours and statistics per unit',
    '3-D geological model (GemPy)',
    "Drillholes: 4 m composites and a fitted variogram",
    'Layers, styles and map view',
    'Cross-section A–A′',
    "Cross-section A–A′: interpreted fault and contact",
    "Cross-section B–B′ and a fence diagram",
]
