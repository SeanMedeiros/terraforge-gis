"""EM layered earth: this application's layered-earth kernel against SimPEG (HCP, VCP, susceptibility), the VCP
half-space solution, and 1-D inversions — of a SYNTHETIC layered FDEM sounding computed with the independent kernel,
and of the SYNTHETIC sample TDEM and FDEM surveys against their true models."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from terraforge.geophysics import em, em1d

from .conftest import SAMPLES
from .test_em import _fdem_reg, _tdem_reg
from .test_geophysics_api import import_csv, job


def _simpeg_fdem(f, r, h, sig, th, chi, coil):
    from simpeg import maps
    from simpeg.electromagnetics import frequency_domain as fdem

    o = "z" if coil == "HCP" else "y"
    rx = [fdem.receivers.PointMagneticFieldSecondary(np.array([[r, 0, h]]), orientation=o, data_type="ppm", component=c) for c in ("real", "imag")]
    src = fdem.sources.MagDipole(rx, frequency=f, location=np.array([0, 0, h]), orientation=o)
    kw = {"mu": em.MU0 * (1 + np.array(chi))} if chi is not None else {}
    d = fdem.Simulation1DLayered(survey=fdem.Survey([src]), thicknesses=np.array(th), sigmaMap=maps.IdentityMap(nP=len(sig)), **kw).dpred(np.array(sig))
    return complex(d[0], d[1]) * 1e-6


@pytest.mark.parametrize("case", [
    (1600, 20, 0, [0.02], [], None, "HCP"), (1600, 20, 0, [0.02], [], None, "VCP"),
    (400, 40, 1.0, [0.05, 0.005, 0.2], [10, 25], None, "HCP"), (400, 40, 1.0, [0.05, 0.005, 0.2], [10, 25], None, "VCP"),
    (6400, 10, 30, [0.01, 0.1], [15], [0.0, 0.05], "HCP"), (900, 4, 0.5, [0.001, 0.01], [2], [0.1, 0.0], "VCP")])
def test_layered_kernel_matches_simpeg(case):
    a = em.fdem_layered(*case[:3], case[3], case[4], case[5], case[6])
    b = _simpeg_fdem(*case)
    assert abs(a - b) / abs(b) < 1e-6
    if case[6] == "HCP" and len(case[3]) == 1:
        assert a == pytest.approx(em.hcp_halfspace(case[3][0], case[0], case[1], case[2]), rel=1e-12)


def test_vcp_halfspace_lin_limit_and_inverse():
    f, r = 400.0, 20.0
    for s in (1e-4, 1e-3):  # low induction number: Q → ωμ0σr²/4 for VCP too (McNeill 1980)
        q = em.halfspace_q(s, f, r, 0.0, "VCP")
        assert q == pytest.approx(2 * math.pi * f * em.MU0 * s * r ** 2 / 4, rel=0.03)
    for s, h in ((0.003, 0.0), (0.03, 1.0), (0.3, 0.5)):
        q = em.halfspace_q(s, f, r, h, "VCP")
        assert em.fdem_halfspace_sigma([q], f, r, h, coil="VCP")[0] == pytest.approx(s, rel=1e-8)


def test_geometric_layers():
    L = em1d.geometric_layers(1.0, 40.0, 20)
    assert L.n == 20 and L.tops[-1] == pytest.approx(40.0) and L.thicknesses[0] == pytest.approx(1.0)
    q = L.thicknesses[1:] / L.thicknesses[:-1]
    assert np.allclose(q, q[0]) and q[0] > 1
    with pytest.raises(em.EMError):
        em1d.geometric_layers(5, 4, 10)


def test_fdem_inversion_recovers_a_conductive_layer():
    """Three layers (10 mS/m, 5 m; 100 mS/m, 7 m; 5 mS/m), HCP and VCP at 10/20/40 m (6400/1600/400 Hz) on the
    ground; data from this application's kernel (not SimPEG's), 1 % + 5 ppm noise."""
    sig, th = [0.01, 0.1, 0.005], [5.0, 7.0]
    chans = [em1d.FdemChannel(f, r, c) for c in ("HCP", "VCP") for f, r in ((6400, 10), (1600, 20), (400, 40))]
    d = np.array([v for c in chans for z in [em.fdem_layered(c.frequency_hz, c.separation_m, 0.0, sig, th, None, c.coil) * 1e6] for v in (z.real, z.imag)])
    d = d * (1 + 0.01 * np.random.default_rng(4).standard_normal(len(d)))
    std = 0.01 * np.abs(d) + 5
    L = em1d.geometric_layers(1.0, 60.0, 25)
    r = em1d.invert_sounding(em1d.fdem_simulation(chans, 0.0, L), d, std, L, 0.02)
    mid = (L.tops[:-1] + L.tops[1:]) / 2
    s = r.sigma[:-1]
    peak = mid[np.argmax(s)]
    print("χ²", r.chi2, "peak", peak, s.max(), "top", s[mid < 2].mean())
    assert r.chi2 < 1.5
    assert 4 < peak < 14 and s.max() > 3 * s[mid < 2].mean() and s.max() > 4 * s[mid > 25].mean()


def _features(client, dsid):
    return client.get(f"/api/datasets/{dsid}/features", params={"limit": 5000}).json()["features"]


def test_tdem_sample_soundings_1d(client, project):
    ds = import_csv(client, project, SAMPLES / "synthetic_tdem_soundings_utm23s.csv")
    assert client.put(f"/api/datasets/{ds['id']}/geophysics", json=_tdem_reg()).status_code == 200
    j = job(client, project, "em.invert_1d", {"survey": ds["id"]}, {})
    oid = j["output_dataset_ids"][0]
    meta = client.get(f"/api/datasets/{oid}").json()["metadata"]["em_model"]
    assert meta["system"] == "tdem" and meta["n_inverted"] == 25 and meta["chi2"]["median"] < 1.2
    m = client.get(f"/api/datasets/{oid}/em/model").json()
    tops = np.array(m["tops"])
    mid = np.r_[(tops[:-1] + tops[1:]) / 2]
    truth = pd.read_csv(SAMPLES / "synthetic_tdem_model_truth.csv").set_index("STATION")
    top_r, bot_r, dep_r = [], [], []
    for st, sg in zip(m["station"], m["sigma"]):
        s = np.array(sg, float)
        t = truth.loc[st]
        top_r.append(np.exp(np.mean(np.log(s[:-1][mid < 0.5 * t.regolith_thickness_m]))) / t.regolith_sigma_S_m)
        bot_r.append(np.exp(np.mean(np.log(s[:-1][(mid > 2 * t.regolith_thickness_m) & (mid < 120)]))) / t.bedrock_sigma_S_m)
        half = (math.log(t.regolith_sigma_S_m) + math.log(t.bedrock_sigma_S_m)) / 2
        k = int(np.argmax(np.log(s[:-1]) < half)) if t.bedrock_sigma_S_m < t.regolith_sigma_S_m else 0
        dep_r.append(tops[k] / t.regolith_thickness_m)
    print("top", np.median(top_r), "bottom", np.median(bot_r), "interface", np.median(dep_r))
    assert 0.85 < np.median(top_r) < 1.15 and 0.6 < np.median(bot_r) < 1.4 and 0.8 < np.median(dep_r) < 1.7
    csv = client.get(f"/api/datasets/{oid}/em/model.csv").text.splitlines()
    assert csv[1].startswith("line,station") and len(csv) == 2 + 25 * 20


def test_fdem_sample_survey_1d_stride(client, project):
    ds = import_csv(client, project, SAMPLES / "synthetic_fdem_ground_utm23s.csv")
    assert client.put(f"/api/datasets/{ds['id']}/geophysics", json=_fdem_reg()).status_code == 200
    n = ds["feature_count"]
    v = client.post(f"/api/projects/{project['id']}/jobs/validate", json={"operation": "em.invert_1d", "inputs": {"survey": ds["id"]}, "parameters": {}}).json()
    assert v["valid"] == (n <= 3000)
    j = job(client, project, "em.invert_1d", {"survey": ds["id"]}, {"stride": max(1, n // 30), "susceptibility": 0.0})
    oid = j["output_dataset_ids"][0]
    meta = client.get(f"/api/datasets/{oid}").json()["metadata"]["em_model"]
    assert meta["system"] == "fdem" and meta["settings"]["inphase_used"]
    truth = pd.read_csv(SAMPLES / "synthetic_fdem_truth.csv").set_index("STATION")
    ratios = []
    for ln in meta["lines"]:
        m = client.get(f"/api/datasets/{oid}/em/model", params={"line": ln}).json()
        tops = np.array(m["tops"])
        mid = (tops[:-1] + tops[1:]) / 2
        for st, sg in zip(m["station"], m["sigma"]):
            if sg[0] is None:
                continue
            s = np.array(sg, float)
            ratios.append(np.exp(np.mean(np.log(s[:-1][mid < 20]))) / (truth.loc[int(st)].sigma_true_mS_m / 1000))
    print("FDEM median ratio", np.median(ratios), len(ratios))
    assert len(ratios) >= 25 and abs(np.median(ratios) - 1) < 0.05
