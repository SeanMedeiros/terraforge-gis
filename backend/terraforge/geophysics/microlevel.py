"""Micro-levelling of gridded line-survey data by directional decorrugation (pure functions).

After tie-line levelling, small line-to-line level differences remain and show as corrugations: stripes parallel to
the lines, short across the lines and long along them. Following Minty (1991), the corrugation is estimated from the
grid itself by two directional Butterworth filters applied together in the wavenumber domain:

    E(k) = Z(k) * HP(k_across; lambda_across) * LP(k_along; lambda_along)

- HP: high-pass across the lines, cut-off wavelength lambda_across (default 4 x line spacing): keeps what changes
  quickly from line to line;
- LP: low-pass along the lines, cut-off wavelength lambda_along: keeps what changes slowly along each line;
- Butterworth order n: |H| = r^2n / (1 + r^2n) and 1 / (1 + r^2n), r = k / k_c, k_c = 2 pi / lambda.

E is the estimated line noise. It is clipped to +/- max_correction (when given) so that real anomalies elongated along
the lines are not removed wholesale, and subtracted: Z_levelled = Z - clip(E).

The line direction is an azimuth (degrees clockwise from grid north); k_along = kx sin(az) + ky cos(az) and
k_across = kx cos(az) - ky sin(az). Padding, tapering and plane removal are those of potential_field.prepare; the
plane carries no corrugation and is not part of E.

Limitations: geology striking parallel to the lines with across-line wavelengths shorter than lambda_across is
indistinguishable from line noise and is attenuated (clipping limits the damage; inspect the error grid). The filter
needs a grid cell no larger than about a quarter of the line spacing to represent the corrugation at all.

References: Minty, B.R.S. (1991). Simple micro-levelling for aeromagnetic data. Exploration Geophysics 22(4),
591-592. https://doi.org/10.1071/EG991591 (the method cannot tell levelling errors from real elongate anomalies
parallel to the lines and should be used selectively).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from . import potential_field as pf


@dataclass
class MicroLevelResult:
    levelled: np.ndarray
    error: np.ndarray  # correction subtracted (after clipping)
    raw_error: np.ndarray  # estimate before clipping
    n_clipped: int


def butterworth_lp(k: np.ndarray, kc: float, order: int) -> np.ndarray:
    r = np.abs(k) / kc
    return 1.0 / (1.0 + r ** (2 * order))


def butterworth_hp(k: np.ndarray, kc: float, order: int) -> np.ndarray:
    r2n = (np.abs(k) / kc) ** (2 * order)
    return r2n / (1.0 + r2n)


def directional_wavenumbers(p: pf.Prepared, azimuth_deg: float) -> tuple[np.ndarray, np.ndarray]:
    a = np.radians(azimuth_deg)
    k_along = p.kx * np.sin(a) + p.ky * np.cos(a)
    k_across = p.kx * np.cos(a) - p.ky * np.sin(a)
    return k_along, k_across


def micro_level(z: np.ndarray, dx: float, dy: float, azimuth_deg: float, line_spacing: float,
                across_cutoff: float | None = None, along_cutoff: float | None = None, order: int = 6,
                max_correction: float | None = None, pad_fraction: float = 0.5) -> MicroLevelResult:
    """Directional decorrugation (Minty 1991). Cut-offs are wavelengths in metres; defaults 4 x and 20 x the line
    spacing. Returns the levelled grid, the correction applied and the unclipped estimate (NaN where z is NaN)."""
    if not line_spacing > 0:
        raise pf.PotentialFieldError("Line spacing must be > 0")
    lam_x = across_cutoff or 4.0 * line_spacing
    lam_a = along_cutoff or 20.0 * line_spacing
    if lam_x <= 0 or lam_a <= 0:
        raise pf.PotentialFieldError("Cut-off wavelengths must be > 0")
    if not 1 <= order <= 12:
        raise pf.PotentialFieldError("Butterworth order must be between 1 and 12")
    p = pf.prepare(z, dx, dy, pad_fraction=pad_fraction, detrend=True)
    k_along, k_across = directional_wavenumbers(p, azimuth_deg)
    filt = butterworth_hp(k_across, 2 * np.pi / lam_x, order) * butterworth_lp(k_along, 2 * np.pi / lam_a, order)
    raw = pf._back(p, filt, keep_trend=False)
    err = raw if max_correction is None else np.clip(raw, -max_correction, max_correction)
    n_clipped = 0 if max_correction is None else int(np.sum(np.abs(raw[np.isfinite(raw)]) > max_correction))
    return MicroLevelResult(z - err, err, raw, n_clipped)
