"""SEG-Y import, georeferencing, rendering, spectrum and filtering on the SYNTHETIC line."""

import io

import numpy as np
import pytest
from PIL import Image

from terraforge.services.seismic import read_traces
from terraforge.services.storage import abs_from_data

from .conftest import SAMPLES, upload
from .test_geophysics_api import _storage, job

SGY = SAMPLES / "synthetic_seismic_line_utm23s.sgy"


def _import(client, project, **kw):
    up = upload(client, SGY)
    assert up["items"][0]["kind"] == "seismic" and up["items"][0]["has_cdp_xy"] and not up["items"][0]["has_source_xy"]
    body = {"name": "Seismic line (synthetic)", "path": up["items"][0]["path"], "crs": "EPSG:31983", "coordinates": "cdp"} | kw
    return client.post(f"/api/projects/{project['id']}/seismic/import?upload_id={up['upload_id']}", json=body)


def test_import_headers_and_georeferencing(client, project):
    assert _import(client, project, coordinates="source").status_code == 422  # source X/Y are zero in this file
    assert _import(client, project, coordinates="manual").status_code == 422  # manual needs start/azimuth/spacing
    r = _import(client, project)
    assert r.status_code == 201, r.text
    ds = r.json()
    s = ds["metadata"]["seismic"]
    assert (s["n_traces"], s["n_samples"], s["dt_ms"], s["record_length"]) == (409, 751, 2.0, 1500.0)
    assert s["coordinate_scalars"] == [-100] and s["trace_spacing_median_m"] == pytest.approx(12.5, abs=0.01)
    assert "SYNTHETIC" in s["textual_header"]
    # scalar -100 applied: first CDP at the section start (607180, 7794460)
    ax = client.get(f"/api/datasets/{ds['id']}/seismic/axes").json()
    assert ax["distance_m"][1] == pytest.approx(12.5, abs=0.01) and ax["cdp"][0] == 1001
    assert ds["bounds_native"][0] == pytest.approx(605200 + 1.2 * -1100, abs=13)
    line = client.get(f"/api/datasets/{s['line_layer']}").json()
    assert line["geometry_type"] == "LineString"


def test_render_spectrum_and_filter(client, project):
    ds = _import(client, project).json()
    r = client.get(f"/api/datasets/{ds['id']}/seismic/image.png", params={"max_width": 200, "max_height": 300})
    img = Image.open(io.BytesIO(r.content))
    assert r.status_code == 200 and img.size == (137, 251)  # 409 traces / step 3, 751 samples / step 3 (never upsampled)
    sp = client.get(f"/api/datasets/{ds['id']}/seismic/spectrum").json()
    f, a = np.array(sp["frequency_hz"]), np.array(sp["amplitude_db"])
    band = (f > 8) & (f < 120)
    assert f[band][np.argmax(a[band])] == pytest.approx(30, abs=6)  # Ricker peak dominates above the 3 Hz swell
    assert client.get(f"/api/datasets/{ds['id']}/seismic/image.png", params={"low": 300}).status_code == 422
    j = job(client, project, "seismic.filter", {"line": ds["id"]}, {"low": 8, "high": 80, "agc_ms": 300})
    assert any("relative amplitudes" in w for w in j["warnings"])
    out = client.get(f"/api/datasets/{j['output_dataset_ids'][0]}").json()
    assert out["kind"] == "seismic" and out["data_status"] == "processed"
    assert out["metadata"]["seismic"]["processing"][0]["parameters"]["low"] == 8
    raw = read_traces(abs_from_data(_storage(ds["id"])))
    flt = read_traces(abs_from_data(_storage(out["id"])))
    assert flt.shape == raw.shape
    # 3 Hz swell removed: the low-frequency content of the filtered data is small
    from terraforge.geophysics.seismic import amplitude_spectrum

    fr, s_raw = amplitude_spectrum(raw / np.sqrt((raw ** 2).mean()), 0.002)
    _, s_flt = amplitude_spectrum(flt / np.sqrt((flt ** 2).mean()), 0.002)
    lo = (fr > 1) & (fr < 4)
    assert s_flt[lo].mean() < 0.1 * s_raw[lo].mean()
    # AGC equalises amplitudes down the trace (1/t decay removed)
    rms = lambda a, s: float(np.sqrt((a[:, s] ** 2).mean()))  # noqa: E731
    assert rms(raw, slice(100, 250)) / rms(raw, slice(550, 700)) > 2
    assert rms(flt, slice(100, 250)) / rms(flt, slice(550, 700)) == pytest.approx(1.0, abs=0.35)
    d = client.get(f"/api/datasets/{out['id']}/seismic/download.sgy")
    assert d.status_code == 200 and len(d.content) > 1_000_000
