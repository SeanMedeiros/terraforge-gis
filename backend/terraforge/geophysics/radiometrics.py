"""Gamma-ray spectrometry (radiometrics) derived quantities (pure functions).

Spectra are reduced to concentrations by ``gammaspec`` (operation radiometrics.spectral); here the input are *corrected* concentrations (K in %, eU and eTh in
ppm equivalent) as delivered after the standard corrections (dead time, energy calibration, cosmic and
aircraft background, radon, Compton stripping, height attenuation, conversion to ground concentrations;
IAEA-TECDOC-1363, 2003). The status and the corrections applied are stated at registration.

Derived quantities
------------------
* Air absorbed dose rate at 1 m above ground (IAEA, 2003, eq. 1; Grasty et al. 1984)::

      D [nGy/h] = 13.078 K[%] + 5.675 eU[ppm] + 2.494 eTh[ppm]

* Ratios eU/eTh, eU/K, eTh/K. Ratios of low counts are statistically unstable; they are left blank
  where the denominator is below a stated threshold (IAEA, 2003, §5.4), never computed from noise.
* Ternary K–eTh–eU image (red = K, green = eTh, blue = eU): each channel is stretched linearly
  between its own lower and upper percentiles (stated); NoData is transparent.

References
----------
IAEA (2003). Guidelines for radioelement mapping using gamma ray spectrometry data. IAEA-TECDOC-1363, Vienna.
Grasty, R.L., Carson, J.M., Charbonneau, B.W., Holman, P.B. (1984). Natural background radiation in Canada.
  Geological Survey of Canada Bulletin 360.
Wilford, J.R., Bierwirth, P.N., Craig, M.A. (1997). Application of airborne gamma-ray spectrometry in soil/regolith
  mapping and applied geomorphology. AGSO Journal of Australian Geology & Geophysics 17(2), 201-216.
"""

from __future__ import annotations

import numpy as np

DOSE_COEFF = {"K": 13.078, "eU": 5.675, "eTh": 2.494}  # nGy/h per % K, per ppm eU, per ppm eTh


class RadiometricsError(ValueError):
    pass


def dose_rate(k, u, th) -> np.ndarray:
    k, u, th = (np.asarray(v, dtype=float) for v in (k, u, th))
    return DOSE_COEFF["K"] * k + DOSE_COEFF["eU"] * u + DOSE_COEFF["eTh"] * th


def ratio(num, den, min_den: float) -> np.ndarray:
    """num / den, NaN where den < min_den or either value is not finite."""
    num = np.asarray(num, dtype=float)
    den = np.asarray(den, dtype=float)
    ok = np.isfinite(num) & np.isfinite(den) & (den >= min_den)
    out = np.full(np.broadcast(num, den).shape, np.nan)
    out[ok] = num[ok] / den[ok]
    return out


def stretch(a: np.ndarray, p_lo: float, p_hi: float) -> tuple[np.ndarray, float, float]:
    """Linear percentile stretch to 0..255 (uint8); returns (bytes, lo, hi)."""
    a = np.asarray(a, dtype=float)
    fin = np.isfinite(a)
    if not fin.any():
        raise RadiometricsError("Grid has no valid values")
    lo, hi = np.percentile(a[fin], [p_lo, p_hi])
    if hi <= lo:
        hi = lo + 1e-12
    out = np.clip((a - lo) / (hi - lo), 0, 1) * 255
    return np.where(fin, np.round(out), 0).astype(np.uint8), float(lo), float(hi)


def ternary(k: np.ndarray, th: np.ndarray, u: np.ndarray, p_lo: float = 2.0, p_hi: float = 98.0) -> tuple[np.ndarray, dict]:
    """RGBA (4, ny, nx) uint8: R = K, G = eTh, B = eU, A = 255 where all three are finite."""
    if not (k.shape == th.shape == u.shape):
        raise RadiometricsError("K, eTh and eU grids must have the same shape")
    if not (0 <= p_lo < p_hi <= 100):
        raise RadiometricsError("Percentiles must satisfy 0 <= low < high <= 100")
    r, rlo, rhi = stretch(k, p_lo, p_hi)
    g, glo, ghi = stretch(th, p_lo, p_hi)
    b, blo, bhi = stretch(u, p_lo, p_hi)
    alpha = np.where(np.isfinite(k) & np.isfinite(th) & np.isfinite(u), 255, 0).astype(np.uint8)
    return np.stack([r, g, b, alpha]), {"red_K": [rlo, rhi], "green_eTh": [glo, ghi], "blue_eU": [blo, bhi], "percentiles": [p_lo, p_hi]}


__all__ = ["DOSE_COEFF", "RadiometricsError", "dose_rate", "ratio", "stretch", "ternary"]
