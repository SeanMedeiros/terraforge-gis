"""Multichannel gamma-ray spectrum processing (airborne/ground spectrometry), pure functions.

Implements the standard reduction of 256/512-channel spectra to ground concentrations of K (%), eU and eTh
(ppm), following IAEA-TECDOC-1363 (2003), chapter 5:

1. **Live time**: counts / live time → count rates (cps).
2. **NASVD noise reduction** (optional; Hovgaard 1997; Hovgaard & Grasty 1997; Minty & McFadden 1998): each
   spectrum is divided by sqrt(c_i · m_j) — c_i its total count, m_j the mean spectral shape (unit sum) — so that
   Poisson noise has about unit variance in every channel; the matrix is decomposed by SVD, and the spectra are
   rebuilt from the first k components only.
3. **Windows**: counts in the standard energy windows (IAEA 1991; TECDOC-1363 Table 3.1) from a linear energy
   calibration E = offset + gain · channel (channel centre), splitting channels that straddle a window edge in
   proportion to their overlap.
4. **Aircraft and cosmic background** (eq. 5.4): n_bkg = a + b · n_cosmic per window.
5. **Radon background**: a constant count rate per window, as estimated by the survey (e.g. over water or from
   upward detectors); it is NOT estimated here.
6. **Stripping** (eq. 5.11), with α, β, γ increasing linearly with the STP height (Table 5.1):
       Th_c = (Th − a·U) / (1 − aα),   U_c = (U − α·Th) / (1 − aα),   K_c = K − β·Th_c − γ·U_c
   When the optional reverse ratios b (K into Th) and g (K into U) are non-zero, the full 3 × 3 system
   n_obs = M · n_c with M = [[1, γ, β], [g, 1, α], [b, a, 1]] (rows K, U, Th) is solved instead; it reduces to
   the equations above for b = g = 0.
7. **Effective height** (eq. 5.13): h_STP = h · (273.15 / (273.15 + T)) · (P / 101.325), T in °C, P in kPa.
8. **Height attenuation** (eq. 5.12): n(H) = n(h_STP) · exp(−μ (H − h_STP)) to the nominal survey height H.
9. **Concentrations** (eq. 5.14): C = n / S, with S the window sensitivity at the nominal height.

All calibration constants (background, radon, stripping ratios, attenuation coefficients, sensitivities) are
system-specific and must come from the spectrometer's calibration; none are assumed.

References
----------
IAEA (2003). Guidelines for radioelement mapping using gamma ray spectrometry data. IAEA-TECDOC-1363, Vienna.
IAEA (1991). Airborne gamma ray spectrometer surveying. Technical Reports Series No. 323, Vienna.
Hovgaard, J. (1997). A new processing technique for airborne gamma-ray spectrometer data (noise adjusted
  singular value decomposition). ANS Sixth Topical Meeting on Emergency Preparedness and Response, 123–127.
Hovgaard, J. & Grasty, R.L. (1997). Reducing statistical noise in airborne gamma-ray data through spectral
  component analysis. Proceedings of Exploration 97, 753–764.
Minty, B. & McFadden, P. (1998). Improved NASVD smoothing of airborne gamma-ray spectra. Exploration
  Geophysics 29, 516–523. doi:10.1071/EG998516
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

# IAEA (1991) / TECDOC-1363 Table 3.1, keV
STANDARD_WINDOWS: dict[str, tuple[float, float]] = {
    "TC": (400.0, 2810.0),
    "K": (1370.0, 1570.0),
    "U": (1660.0, 1860.0),
    "Th": (2410.0, 2810.0),
}
# TECDOC-1363 Table 5.1 (after IAEA 1991): increase of the stripping ratios per metre of STP height
ALTITUDE_INCREMENTS = {"alpha": 0.00049, "beta": 0.00065, "gamma": 0.00069}
MAX_SPECTRA = 500_000


class SpectrumError(ValueError):
    pass


def channel_energies(n_channels: int, gain_kev: float, offset_kev: float = 0.0) -> np.ndarray:
    """Energy (keV) at the centre of each channel."""
    if gain_kev <= 0:
        raise SpectrumError("The energy gain must be positive (keV per channel)")
    return offset_kev + gain_kev * np.arange(n_channels, dtype=float)


def window_weights(n_channels: int, gain_kev: float, offset_kev: float, window: tuple[float, float]) -> np.ndarray:
    """Fraction of each channel (spanning centre ± gain/2) inside the window [lo, hi] keV."""
    lo, hi = window
    if not hi > lo:
        raise SpectrumError(f"Window {window}: upper edge must exceed the lower edge")
    e = channel_energies(n_channels, gain_kev, offset_kev)
    left, right = e - gain_kev / 2, e + gain_kev / 2
    if hi <= left[0] or lo >= right[-1]:
        raise SpectrumError(f"Window {lo:g}–{hi:g} keV lies outside the spectrum ({left[0]:g}–{right[-1]:g} keV)")
    if lo < left[0] or hi > right[-1]:
        raise SpectrumError(f"Window {lo:g}–{hi:g} keV is not fully covered by the spectrum ({left[0]:g}–{right[-1]:g} keV)")
    return np.clip((np.minimum(right, hi) - np.maximum(left, lo)) / gain_kev, 0.0, 1.0)


def windows(spectra: np.ndarray, gain_kev: float, offset_kev: float, wins: dict[str, tuple[float, float]] | None = None) -> dict[str, np.ndarray]:
    """Window sums of each spectrum (rows)."""
    s = np.atleast_2d(np.asarray(spectra, float))
    wins = wins or STANDARD_WINDOWS
    return {k: s @ window_weights(s.shape[1], gain_kev, offset_kev, w) for k, w in wins.items()}


@dataclass
class NasvdResult:
    spectra: np.ndarray  # rebuilt counts (same shape and units as the input)
    singular_values: np.ndarray
    components: np.ndarray  # (k_store, channels) right singular vectors in the normalised space
    mean_shape: np.ndarray  # unit-sum mean spectral shape
    n_components: int
    used_channels: np.ndarray  # boolean mask of channels in the decomposition
    explained: np.ndarray = field(default_factory=lambda: np.zeros(0))  # fraction of the total sum of squares


def nasvd(counts: np.ndarray, n_components: int, *, store: int = 16) -> NasvdResult:
    """Noise-adjusted SVD (Hovgaard 1997) of spectra in COUNTS (not rates: the Poisson scaling needs counts).

    Channels whose mean count is zero are left out of the decomposition and returned unchanged (all zero).
    Negative values in the rebuilt spectra are possible (as in any truncated reconstruction) and are kept.
    """
    s = np.asarray(counts, float)
    if s.ndim != 2:
        raise SpectrumError("Spectra must be a 2-D array (spectra × channels)")
    n, m = s.shape
    if n > MAX_SPECTRA:
        raise SpectrumError(f"Too many spectra ({n}); the limit is {MAX_SPECTRA}")
    if not np.all(np.isfinite(s)):
        raise SpectrumError("Spectra contain missing or non-finite values")
    if np.any(s < 0):
        raise SpectrumError("Spectra in counts must not be negative")
    if not 1 <= n_components <= min(n, m):
        raise SpectrumError(f"Number of components must be between 1 and {min(n, m)}")
    tot = s.sum(axis=1)
    if np.any(tot <= 0):
        raise SpectrumError("Every spectrum needs at least one count")
    shape = (s / tot[:, None]).mean(axis=0)
    use = shape > 0
    w = np.sqrt(np.outer(tot, np.where(use, shape, 1.0)))  # expected Poisson standard deviation
    d = s[:, use] / w[:, use]
    u, sv, vt = np.linalg.svd(d, full_matrices=False)
    k = n_components
    rebuilt = np.zeros_like(s)
    rebuilt[:, use] = ((u[:, :k] * sv[:k]) @ vt[:k]) * w[:, use]
    comps = np.zeros((min(store, vt.shape[0]), m))
    comps[:, use] = vt[: comps.shape[0]]
    ss = sv ** 2
    return NasvdResult(rebuilt, sv, comps, shape, k, use, ss / ss.sum())


def stp_height(h, temperature_c, pressure_kpa) -> np.ndarray:
    """Effective height at standard temperature and pressure (TECDOC-1363 eq. 5.13)."""
    h, t, p = (np.asarray(v, float) for v in (h, temperature_c, pressure_kpa))
    if np.any(t <= -273.15):
        raise SpectrumError("Temperature must be above absolute zero (°C)")
    return h * (273.15 / (273.15 + t)) * (p / 101.325)


def background(cosmic_cps, aircraft: float, cosmic_coeff: float) -> np.ndarray:
    """Aircraft + cosmic background of a window (eq. 5.4): a + b · cosmic."""
    return aircraft + cosmic_coeff * np.asarray(cosmic_cps, float)


@dataclass
class Stripping:
    alpha: float  # Th into U
    beta: float  # Th into K
    gamma: float  # U into K
    a: float = 0.0  # U into Th (reverse)
    b: float = 0.0  # K into Th
    g: float = 0.0  # K into U
    d_alpha: float = ALTITUDE_INCREMENTS["alpha"]  # per metre of STP height
    d_beta: float = ALTITUDE_INCREMENTS["beta"]
    d_gamma: float = ALTITUDE_INCREMENTS["gamma"]

    def at(self, h_stp):
        h = np.asarray(h_stp, float)
        return self.alpha + self.d_alpha * h, self.beta + self.d_beta * h, self.gamma + self.d_gamma * h


def strip(k, u, th, s: Stripping, h_stp) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Compton stripping (eq. 5.11) with the ratios at the STP height; returns corrected K, U, Th rates."""
    k, u, th = (np.asarray(v, float) for v in (k, u, th))
    al, be, ga = s.at(h_stp)
    al, be, ga = np.broadcast_arrays(al, be, ga, k)[:3]
    if s.b == 0 and s.g == 0:
        den = 1 - s.a * al
        if np.any(den <= 0):
            raise SpectrumError("1 − a·α ≤ 0: the stripping ratios are inconsistent")
        th_c = (th - s.a * u) / den
        u_c = (u - al * th) / den
        return k - be * th_c - ga * u_c, u_c, th_c
    # general case: n_obs = M n_c, M rows (K, U, Th) = [[1, γ, β], [g, 1, α], [b, a, 1]]
    obs = np.stack(np.broadcast_arrays(k, u, th), axis=-1)
    mat = np.zeros(obs.shape[:-1] + (3, 3))
    mat[..., 0, 0] = mat[..., 1, 1] = mat[..., 2, 2] = 1.0
    mat[..., 0, 1], mat[..., 0, 2] = ga, be
    mat[..., 1, 0], mat[..., 1, 2] = s.g, al
    mat[..., 2, 0], mat[..., 2, 1] = s.b, s.a
    if np.any(np.abs(np.linalg.det(mat)) < 1e-9):
        raise SpectrumError("The stripping matrix is singular")
    c = np.linalg.solve(mat, obs[..., None])[..., 0]
    return c[..., 0], c[..., 1], c[..., 2]


def height_correct(rate, h_stp, nominal_m: float, mu_per_m: float) -> np.ndarray:
    """Attenuation correction to the nominal height (eq. 5.12): n · exp(−μ (H − h))."""
    return np.asarray(rate, float) * np.exp(-mu_per_m * (nominal_m - np.asarray(h_stp, float)))
