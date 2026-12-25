"""1-D (layered-earth) inversion of EM soundings with SimPEG's ``Simulation1DLayered``.

Each sounding (an FDEM station with several coil pairs / frequencies, or a TDEM station with its gates) is inverted on
its own for ln σ of a fixed stack of layers whose thicknesses grow geometrically with depth over a basal half-space.
The regularisation is SimPEG's ``WeightedLeastSquares`` on the 1-D layer mesh (smallness towards a homogeneous
reference plus first-derivative smoothness in depth), with β chosen from the largest eigenvalue and cooled until the
data are fitted (χ² ≤ 1) or the iterations run out — the usual Occam-like smooth model (Constable et al. 1987).

FDEM: coil pairs HCP (vertical dipoles) or VCP (horizontal dipoles, broadside) at height h; data are in-phase and
quadrature Hs/Hp in ppm; an optional uniform magnetic susceptibility χ is held fixed (μ = μ0(1 + χ)).
TDEM: central loop (circular loop of the stated radius or of equal area), receiver at the centre, dBz/dt normalised by
the moment; step-off or linear ramp-off waveform.

The forward modelling of the FDEM case has been checked against this application's own layered-earth kernel
(:func:`terraforge.geophysics.em.fdem_layered`) to 1e-7.
"""

from __future__ import annotations

import math
import warnings
from dataclasses import dataclass, field

import numpy as np

from .em import MU0, EMError


@dataclass
class Layers:
    thicknesses: np.ndarray  # upper layers (m); the last layer is the half-space below them

    @property
    def tops(self) -> np.ndarray:
        return np.r_[0.0, np.cumsum(self.thicknesses)]

    @property
    def n(self) -> int:
        return len(self.thicknesses) + 1


def geometric_layers(first: float, depth: float, n: int) -> Layers:
    """n layers (n − 1 thicknesses + half-space) with the first thickness ``first`` and the top of the half-space at
    ``depth``; the thicknesses grow by a constant factor."""
    if not (first > 0 and depth > first and n >= 3):
        raise EMError("Need 0 < first thickness < depth and at least 3 layers")
    m = n - 1
    if abs(first * m - depth) < 1e-9:
        return Layers(np.full(m, first))
    from scipy.optimize import brentq

    g = lambda q: first * (q ** m - 1) / (q - 1) - depth  # noqa: E731
    q = brentq(g, 1 + 1e-9, 10.0) if first * m < depth else brentq(g, 1e-3, 1 - 1e-9)
    return Layers(first * q ** np.arange(m))


@dataclass
class SoundingResult:
    sigma: np.ndarray  # S/m per layer (last = half-space)
    predicted: np.ndarray
    chi2: float
    iterations: int
    warnings: list[str] = field(default_factory=list)


@dataclass
class FdemChannel:
    frequency_hz: float
    separation_m: float
    coil: str  # HCP | VCP


def _fdem_survey(channels: list[FdemChannel], h: float):
    from simpeg.electromagnetics import frequency_domain as fdem

    srcs = []
    for c in channels:
        o = "z" if c.coil == "HCP" else "y"
        rx = [fdem.receivers.PointMagneticFieldSecondary(np.array([[c.separation_m, 0.0, h]]), orientation=o, data_type="ppm", component=comp)
              for comp in ("real", "imag")]
        srcs.append(fdem.sources.MagDipole(rx, frequency=c.frequency_hz, location=np.array([0.0, 0.0, h]), orientation=o))
    return fdem.Survey(srcs)


def fdem_simulation(channels: list[FdemChannel], h: float, layers: Layers, chi: float = 0.0):
    from simpeg import maps
    from simpeg.electromagnetics import frequency_domain as fdem

    kw = {}
    if chi:
        kw["mu"] = MU0 * (1 + chi) * np.ones(layers.n)
    return fdem.Simulation1DLayered(survey=_fdem_survey(channels, h), thicknesses=layers.thicknesses,
                                    sigmaMap=maps.ExpMap(nP=layers.n), **kw)


def tdem_simulation(times: np.ndarray, radius: float, layers: Layers, h: float = 0.0, ramp_s: float = 0.0):
    from simpeg import maps
    from simpeg.electromagnetics import time_domain as tdem

    wave = tdem.sources.RampOffWaveform(ramp_start=0.0, ramp_end=ramp_s) if ramp_s > 0 else tdem.sources.StepOffWaveform()
    # with a ramp the times are measured from the end of the ramp; SimPEG counts them from its start
    t = np.asarray(times, float) + (ramp_s if ramp_s > 0 else 0.0)
    rx = tdem.receivers.PointMagneticFluxTimeDerivative(np.array([[0.0, 0.0, h]]), t, orientation="z")
    src = tdem.sources.CircularLoop(receiver_list=[rx], location=np.array([0.0, 0.0, h]), radius=radius, waveform=wave)
    return tdem.Simulation1DLayered(survey=tdem.Survey([src]), thicknesses=layers.thicknesses, sigmaMap=maps.ExpMap(nP=layers.n))


def tdem_data_sign(eta_measured: np.ndarray, radius: float) -> np.ndarray:
    """Measured |dBz/dt|/m (V/(A·m⁴)) → SimPEG dBz/dt for a unit current (T/s): −η·πa²."""
    return -np.asarray(eta_measured, float) * math.pi * radius ** 2


def invert_sounding(sim, dobs: np.ndarray, std: np.ndarray, layers: Layers, sigma0: float, *, max_iter: int = 40,
                    alpha_s: float = 1e-3, chifact: float = 1.0) -> SoundingResult:
    """Smooth 1-D inversion of one sounding (ln σ per layer)."""
    import discretize
    from simpeg import data as sdata
    from simpeg import data_misfit, directives, inverse_problem, inversion, optimization, regularization

    ok = np.isfinite(dobs) & np.isfinite(std) & (std > 0)
    if ok.sum() < 3:
        raise EMError("Fewer than 3 usable data in the sounding")
    hz = np.r_[layers.thicknesses, layers.thicknesses[-1]]
    mesh = discretize.TensorMesh([hz])
    import contextlib
    import io

    with warnings.catch_warnings(), contextlib.redirect_stdout(io.StringIO()):  # SimPEG prints every iteration
        warnings.simplefilter("ignore")
        dat = sdata.Data(sim.survey, dobs=np.where(ok, dobs, 0.0), standard_deviation=np.where(ok, std, 1e30))
        dmis = data_misfit.L2DataMisfit(data=dat, simulation=sim)
        reg = regularization.WeightedLeastSquares(mesh, alpha_s=alpha_s, alpha_x=1.0, reference_model=np.full(layers.n, np.log(sigma0)))
        opt = optimization.InexactGaussNewton(maxIter=max_iter, cg_maxiter=30)
        opt.tolF, opt.tolX = 1e-8, 1e-8
        prob = inverse_problem.BaseInvProblem(dmis, reg, opt)
        hist = []

        class _Track(directives.InversionDirective):
            def endIter(self):
                hist.append(float(self.invProb.phi_d) / int(ok.sum()))

        dirs = [directives.BetaEstimate_ByEig(beta0_ratio=1.0, random_seed=1), directives.BetaSchedule(coolingFactor=2, coolingRate=1),
                directives.TargetMisfit(chifact=chifact * ok.sum() / len(ok)), _Track()]
        m = inversion.BaseInversion(prob, directiveList=dirs).run(np.full(layers.n, np.log(sigma0)))
        pred = sim.dpred(m)
    chi2 = float(np.mean(((pred - dobs)[ok] / std[ok]) ** 2))
    warn = []
    if chi2 > 2 * chifact:
        warn.append(f"χ² {chi2:.2f}")
    return SoundingResult(np.exp(m), pred, chi2, len(hist), warn)


__all__ = ["FdemChannel", "Layers", "SoundingResult", "fdem_simulation", "geometric_layers", "invert_sounding", "tdem_data_sign", "tdem_simulation"]
