"""Post-stack 2-D seismic: trace processing for display and QC (pure functions).

All operations are non-destructive on the stored data; they return new arrays.

* Zero-phase Butterworth band-pass: second-order sections applied forward and backward
  (``scipy.signal.sosfiltfilt``), so the effective amplitude response is |H|² and there is no phase shift.
* AGC: each sample is divided by the RMS amplitude in a centred window of length L (ms); a small
  epsilon (1e-6 of the global RMS) avoids division by zero in dead zones.
* Average amplitude spectrum: mean |FFT| over traces (Hann taper), for bandwidth QC.
* Ricker wavelet (for synthetics): (1 − 2π²f²t²) exp(−π²f²t²), peak frequency f.

References
----------
Yilmaz, Ö. (2001). Seismic Data Analysis, 2nd ed. SEG, §1.4 (filtering), §2.2 (gain).
Ricker, N. (1953). The form and laws of propagation of seismic wavelets. Geophysics 18(1), 10-40.
SEG Technical Standards Committee (2017). SEG-Y rev 2.0 Data Exchange format.
"""

from __future__ import annotations

import numpy as np
from scipy import signal
from scipy.ndimage import uniform_filter1d


class SeismicError(ValueError):
    pass


def ricker(f: float, dt: float, length: float | None = None) -> tuple[np.ndarray, np.ndarray]:
    length = length or 6.0 / f
    t = np.arange(-length / 2, length / 2 + dt / 2, dt)
    a = (np.pi * f * t) ** 2
    return t, (1 - 2 * a) * np.exp(-a)


def bandpass(data: np.ndarray, dt: float, low: float | None, high: float | None, order: int = 4) -> np.ndarray:
    """Zero-phase Butterworth filter along the last axis (time). ``dt`` in seconds; corners in Hz."""
    nyq = 0.5 / dt
    if low is None and high is None:
        return np.asarray(data, dtype=float)
    if low is not None and not (0 < low < nyq):
        raise SeismicError(f"Low cut must be between 0 and Nyquist ({nyq:g} Hz)")
    if high is not None and not (0 < high < nyq):
        raise SeismicError(f"High cut must be between 0 and Nyquist ({nyq:g} Hz)")
    if low is not None and high is not None and low >= high:
        raise SeismicError("Low cut must be below high cut")
    if low is not None and high is not None:
        sos = signal.butter(order, [low, high], btype="bandpass", fs=1 / dt, output="sos")
    elif low is not None:
        sos = signal.butter(order, low, btype="highpass", fs=1 / dt, output="sos")
    else:
        sos = signal.butter(order, high, btype="lowpass", fs=1 / dt, output="sos")
    return signal.sosfiltfilt(sos, np.asarray(data, dtype=float), axis=-1)


def agc(data: np.ndarray, dt: float, window: float) -> np.ndarray:
    """Automatic gain control with a centred RMS window of ``window`` seconds."""
    n = max(1, int(round(window / dt)))
    d = np.asarray(data, dtype=float)
    rms = np.sqrt(uniform_filter1d(d * d, size=n, axis=-1, mode="nearest"))
    eps = 1e-6 * (np.sqrt(np.mean(d * d)) or 1.0)
    return d / (rms + eps)


def amplitude_spectrum(data: np.ndarray, dt: float) -> tuple[np.ndarray, np.ndarray]:
    d = np.atleast_2d(np.asarray(data, dtype=float))
    w = np.hanning(d.shape[-1])
    spec = np.abs(np.fft.rfft(d * w, axis=-1)).mean(axis=0)
    return np.fft.rfftfreq(d.shape[-1], dt), spec


def clip_limits(data: np.ndarray, pct: float) -> float:
    a = np.abs(np.asarray(data, dtype=float))
    a = a[np.isfinite(a)]
    return float(np.percentile(a, pct)) if a.size else 1.0


__all__ = ["SeismicError", "ricker", "bandpass", "agc", "amplitude_spectrum", "clip_limits"]
