"""1-D (layered-earth) inversion of EM soundings with SimPEG's ``Simulation1DLayered``.

Each sounding (an FDEM station with several coil pairs / frequencies, or a TDEM station with its gates) is inverted on
its own for ln σ of a fixed stack of layers whose thicknesses grow geometrically with depth over a basal half-space.
The regularisation is SimPEG's ``WeightedLeastSquares`` on the 1-D layer mesh (smallness towards a homogeneous
reference plus first-derivative smoothness in depth), with β chosen from the largest eigenvalue and cooled until the
data are fitted (χ² ≤ 1) or the iterations run out — the usual Occam-like smooth model (Constable et al. 1987).

FDEM: coil pairs HCP (vertical dipoles) or VCP (horizontal dipoles, broadside) at height h; data are in-phase and
quadrature Hs/Hp in ppm; an optional uniform magnetic susceptibility χ is held fixed (μ = μ0(1 + χ)).
TDEM: central loop (circular loop of the stated radius or of equal area), receiver at the centre, dBz/dt normalised by
the moment; step-off or linear ramp-off waveform. General (offset-loop and airborne) geometry: the transmitter is a
horizontal polygonal wire loop (exact Biot–Savart line integral, SimPEG ``LineCurrent``) or a vertical magnetic dipole,
at a height above ground, with the receiver at any offset from the loop centre (in-line, cross-line, vertical); the
z component with either source, the in-line x component with the dipole. The waveform may be any piecewise-linear
current (times ≤ 0, ending with zero current at t = 0, gates measured from t = 0), convolved with the step response by
SimPEG (Gauss–Legendre quadrature over each linear segment). Checked against the closed-form vertical-dipole
half-space response (Ward & Hohmann 1988, transient vertical dipole on a homogeneous half-space) and against an independent quadrature of the analytic central-loop
step-off response convolved with a trapezoidal waveform (tests/test_aem.py).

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


@dataclass
class TdemGeometry:
    """Transmitter and receiver of a TDEM system in the transmitter's frame: x in-line, y cross-line, z up (m).

    ``tx``: "circle" (radius; receiver must be at the centre), "polygon" (``vertices`` relative to the loop centre)
    or "dipole" (vertical magnetic dipole; data normalised by the moment). ``rx_offset``: receiver − loop centre.
    """

    tx: str
    radius: float | None = None
    vertices: np.ndarray | None = None
    rx_offset: tuple[float, float, float] = (0.0, 0.0, 0.0)
    component: str = "z"

    @property
    def area(self) -> float:
        """Factor from moment-normalised data to SimPEG's unit-current (loops) or unit-moment (dipole) response."""
        if self.tx == "circle":
            return math.pi * float(self.radius) ** 2
        if self.tx == "polygon":
            return polygon_area(self.vertices)
        return 1.0


def polygon_area(v) -> float:
    v = np.asarray(v, float)
    x, y = v[:, 0], v[:, 1]
    return float(abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))) / 2)


def regular_polygon(radius: float, n: int = 72) -> np.ndarray:
    """n-gon of the same area as the circle of ``radius`` (vertices relative to the centre)."""
    a = np.linspace(0, 2 * math.pi, n, endpoint=False)
    r = radius * math.sqrt(2 * math.pi / (n * math.sin(2 * math.pi / n)))
    return np.column_stack([r * np.cos(a), r * np.sin(a)])


def square_vertices(side: float) -> np.ndarray:
    s = side / 2
    return np.array([[-s, -s], [s, -s], [s, s], [-s, s]], float)


def check_waveform(times, currents) -> tuple[np.ndarray, np.ndarray, list[str]]:
    """Validate a piecewise-linear transmitter waveform; returns (times, currents normalised to a peak of 1, notes)."""
    t = np.asarray(times, float)
    c = np.asarray(currents, float)
    notes: list[str] = []
    if t.ndim != 1 or t.size < 2 or t.size != c.size:
        raise EMError("The waveform needs at least two (time, current) points")
    if not np.all(np.isfinite(t)) or not np.all(np.isfinite(c)):
        raise EMError("The waveform has non-numeric values")
    if np.any(np.diff(t) <= 0):
        raise EMError("Waveform times must increase strictly")
    if abs(t[-1]) > 1e-12 or abs(c[-1]) > 1e-9 * max(1.0, np.abs(c).max()):
        raise EMError("The waveform must end with zero current at t = 0 (gate times are measured from the end of the turn-off)")
    peak = float(np.abs(c).max())
    if peak <= 0:
        raise EMError("The waveform current is zero everywhere")
    if abs(peak - 1) > 1e-6:
        notes.append(f"Waveform currents divided by their peak ({peak:g}); the data must be normalised by the peak moment.")
    return t, c / peak, notes


def _tdem_waveform(ramp_s: float, waveform):
    from simpeg.electromagnetics import time_domain as tdem

    if waveform is not None:
        t, c, _ = check_waveform(*waveform)
        return tdem.sources.PiecewiseLinearWaveform(t, c), 0.0
    if ramp_s > 0:  # with a ramp the times are measured from the end of the ramp; SimPEG counts them from its start
        return tdem.sources.RampOffWaveform(ramp_start=0.0, ramp_end=ramp_s), ramp_s
    return tdem.sources.StepOffWaveform(), 0.0


def tdem_simulation(times: np.ndarray, radius, layers: Layers, h: float = 0.0, ramp_s: float = 0.0, waveform=None):
    """SimPEG 1-D TDEM simulation for one sounding; ``radius`` is a loop radius (central loop) or a TdemGeometry.

    ``waveform``: optional (times, currents) of a piecewise-linear current (overrides ``ramp_s``). Predicted data are
    dBz/dt (or dBx/dt) in T/s for a unit current (loops) or a unit moment (dipole); h is the transmitter height."""
    from simpeg import maps
    from simpeg.electromagnetics import time_domain as tdem

    geo = radius if isinstance(radius, TdemGeometry) else TdemGeometry("circle", radius=float(radius))
    wave, shift = _tdem_waveform(ramp_s, waveform)
    t = np.asarray(times, float) + shift
    dx, dy, dz = (float(v) for v in geo.rx_offset)
    if h + dz < 0:
        raise EMError(f"Receiver below the ground (transmitter height {h:g} m, receiver offset dz {dz:g} m)")
    if geo.component not in ("z", "x"):
        raise EMError("Receiver component must be z or x")
    rx = tdem.receivers.PointMagneticFluxTimeDerivative(np.array([[dx, dy, h + dz]]), t, orientation=geo.component)
    if geo.tx == "dipole":
        src = tdem.sources.MagDipole(receiver_list=[rx], location=np.array([0.0, 0.0, h]), orientation="z", moment=1.0, waveform=wave)
    else:
        if geo.component != "z":
            raise EMError("The x component is modelled only with the dipole transmitter")
        if geo.tx == "circle" and math.hypot(dx, dy) == 0:
            src = tdem.sources.CircularLoop(receiver_list=[rx], location=np.array([0.0, 0.0, h]), radius=geo.radius, waveform=wave)
        else:
            v = geo.vertices if geo.tx == "polygon" else regular_polygon(float(geo.radius))
            if v is None or len(v) < 3:
                raise EMError("The loop needs at least 3 vertices")
            v = np.asarray(v, float)
            path = np.column_stack([np.r_[v[:, 0], v[0, 0]], np.r_[v[:, 1], v[0, 1]], np.full(len(v) + 1, h)])
            src = tdem.sources.LineCurrent(receiver_list=[rx], location=path, current=1.0, waveform=wave)
    return tdem.Simulation1DLayered(survey=tdem.Survey([src]), thicknesses=layers.thicknesses, sigmaMap=maps.ExpMap(nP=layers.n))


def halfspace_start(sim, dobs: np.ndarray, std: np.ndarray, n: int) -> float:
    """Conductivity of the best-fitting homogeneous half-space, as a starting model: misfit on a grid of 9 values
    (1e-4–1 S/m, half a decade apart), refined by a parabola through the best three in log σ."""
    ok = np.isfinite(dobs) & np.isfinite(std) & (std > 0)
    ls = np.linspace(math.log(1e-4), 0.0, 9)
    phi = np.array([float(np.sum(((sim.dpred(np.full(n, v)) - dobs)[ok] / std[ok]) ** 2)) for v in ls])
    k = int(np.argmin(phi))
    if 0 < k < len(ls) - 1:
        a, b, c = phi[k - 1], phi[k], phi[k + 1]
        den = a - 2 * b + c
        if den > 0:
            return float(math.exp(ls[k] + 0.5 * (ls[1] - ls[0]) * (a - c) / den))
    return float(math.exp(ls[k]))


def tdem_data_sign(eta_measured: np.ndarray, radius, sign: int = 1) -> np.ndarray:
    """Measured dB/dt / moment (V/(A·m⁴)) → SimPEG dB/dt for a unit current or moment (T/s): −sign·η·area.

    ``sign`` = +1 when the file stores −dBz/dt (positive decays inside a loop, the usual convention)."""
    area = radius.area if isinstance(radius, TdemGeometry) else math.pi * float(radius) ** 2
    return -sign * np.asarray(eta_measured, float) * area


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


__all__ = ["FdemChannel", "Layers", "SoundingResult", "TdemGeometry", "check_waveform", "fdem_simulation", "geometric_layers", "halfspace_start",
           "invert_sounding", "polygon_area", "regular_polygon", "square_vertices", "tdem_data_sign", "tdem_simulation"]
