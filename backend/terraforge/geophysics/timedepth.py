"""Vertical time–depth conversion of two-way times (pure functions).

Depth ``z`` is measured downwards from the seismic reference datum (SRD), where two-way time is zero; vertical
propagation is assumed (normal-incidence, no ray bending), which is the usual basis of depth conversion of interpreted
horizons from time-migrated data.

Models (all from dτ/dz = 2/v(z), τ = two-way time):

* **constant** velocity v:        z = v τ / 2
* **linear** instantaneous velocity v(z) = v0 + k z (k > 0):
      v(τ) = v0 · exp(k τ / 2),   z = (v0 / k) · (exp(k τ / 2) − 1),   τ = (2 / k) · ln(1 + k z / v0)
  (Claerbout, *Basic Earth Imaging*, §"velocity increasing linearly with depth"); k → 0 gives the constant case.
* **table** (checkshot / VSP): pairs (τ, z), increasing in both; piecewise linear in τ, i.e. a constant interval
  velocity 2Δz/Δτ between neighbouring points; (0, 0) is added when the table does not start at the datum; beyond the
  last point the last interval velocity is used.
* **linear fit**: v0 and k of the linear model fitted to a table by least squares in time (the checkshot times are
  the measurement; the depths are taken as exact).
* **layer cake**: each horizon has the interval velocity of the layer above it;
      z_n = z_{n−1} + v_n (τ_n − τ_{n−1}) / 2   per trace (Al-Chalabi 1997 discusses the time–depth functions of
  multilayer conversion). Where a horizon is above the one before it on a trace (crossing picks), the depth is
  undefined there.

References
----------
Claerbout, J.F. Basic Earth Imaging. Stanford Exploration Project. https://sepwww.stanford.edu/sep/prof/bei/
Al-Chalabi, M. (1997). Time–depth relationships for multilayer depth conversion. Geophysical Prospecting 45(4), 715–720.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


class TimeDepthError(ValueError):
    pass


@dataclass
class Constant:
    v: float  # m/s

    def __post_init__(self):
        if not 100 <= self.v <= 10000:
            raise TimeDepthError("Velocity must be between 100 and 10 000 m/s")

    def depth(self, twt_s):
        return self.v * np.asarray(twt_s, float) / 2

    def time(self, z):
        return 2 * np.asarray(z, float) / self.v


@dataclass
class Linear:
    v0: float  # m/s at the datum
    k: float  # 1/s (m/s per m)

    def __post_init__(self):
        if not 100 <= self.v0 <= 10000:
            raise TimeDepthError("v0 must be between 100 and 10 000 m/s")
        if not 0 <= self.k <= 10:
            raise TimeDepthError("k must be between 0 and 10 1/s")

    def depth(self, twt_s):
        t = np.asarray(twt_s, float)
        if self.k < 1e-9:
            return self.v0 * t / 2
        return self.v0 / self.k * np.expm1(self.k * t / 2)

    def time(self, z):
        z = np.asarray(z, float)
        if self.k < 1e-9:
            return 2 * z / self.v0
        return 2 / self.k * np.log1p(self.k * z / self.v0)


@dataclass
class Table:
    twt_s: np.ndarray
    z: np.ndarray

    def __post_init__(self):
        t, z = np.asarray(self.twt_s, float), np.asarray(self.z, float)
        if t.size != z.size or t.size < 1:
            raise TimeDepthError("The table needs pairs of two-way time and depth")
        if not (np.all(np.isfinite(t)) and np.all(np.isfinite(z))):
            raise TimeDepthError("The table contains missing values")
        if t[0] < 0 or z[0] < 0:
            raise TimeDepthError("Times and depths are measured from the datum: no negative values")
        if t[0] > 0 or z[0] > 0:
            if t[0] == 0 or z[0] == 0:
                raise TimeDepthError("A point at zero time must be at zero depth (and the reverse)")
            t, z = np.r_[0.0, t], np.r_[0.0, z]
        if np.any(np.diff(t) <= 0) or np.any(np.diff(z) <= 0):
            raise TimeDepthError("Times and depths must both increase down the table")
        vint = 2 * np.diff(z) / np.diff(t)
        if np.any(vint < 100) or np.any(vint > 10000):
            raise TimeDepthError(f"Interval velocities must be between 100 and 10 000 m/s (table gives {vint.min():.0f}–{vint.max():.0f})")
        self.twt_s, self.z, self.vint = t, z, vint

    def depth(self, twt_s):
        t = np.asarray(twt_s, float)
        z = np.interp(t, self.twt_s, self.z)
        below = t > self.twt_s[-1]
        return np.where(below, self.z[-1] + self.vint[-1] * (t - self.twt_s[-1]) / 2, z)

    def time(self, z):
        z = np.asarray(z, float)
        t = np.interp(z, self.z, self.twt_s)
        below = z > self.z[-1]
        return np.where(below, self.twt_s[-1] + 2 * (z - self.z[-1]) / self.vint[-1], t)


def parse_table(pairs: list[str]) -> Table:
    """Parse ["twt_ms:depth_m", ...] (also "twt_ms depth_m" or "twt_ms;depth_m")."""
    t, z = [], []
    for i, p in enumerate(pairs):
        parts = str(p).replace(";", ":").replace(" ", ":").split(":")
        parts = [x for x in parts if x]
        if len(parts) != 2:
            raise TimeDepthError(f"Table entry {i + 1} ('{p}') is not 'two-way time ms : depth m'")
        try:
            t.append(float(parts[0]) / 1000.0)
            z.append(float(parts[1]))
        except ValueError as exc:
            raise TimeDepthError(f"Table entry {i + 1} ('{p}') is not numeric") from exc
    return Table(np.array(t), np.array(z))


def fit_linear(table: Table) -> tuple[Linear, float]:
    """Least-squares v0, k of v(z) = v0 + k·z to a time–depth table (residuals in two-way time). Returns the model and
    the RMS time residual (s). Needs at least three points below the datum."""
    from scipy.optimize import least_squares

    t, z = table.twt_s[1:], table.z[1:]  # the datum point (0, 0) fits any model
    if t.size < 3:
        raise TimeDepthError("A linear fit needs at least three table points below the datum")
    v_start = float(2 * z[-1] / t[-1])

    def resid(p):
        v0, k = p
        return (2 / k * np.log1p(k * z / v0) if k > 1e-9 else 2 * z / v0) - t

    r = least_squares(resid, x0=[v_start * 0.8, 0.3], bounds=([100, 1e-6], [10000, 10]))
    v0, k = (float(x) for x in r.x)
    return Linear(v0, k), float(np.sqrt(np.mean(r.fun ** 2)))


def layer_cake(times_s: list[np.ndarray], vint: list[float]) -> tuple[list[np.ndarray], int]:
    """Depths of horizons (ordered top to bottom) from the interval velocity of the layer above each one.

    ``times_s[n]`` holds the two-way time of horizon n on every trace (NaN where not picked). A horizon without a pick on
    a trace has no depth there, nor do the horizons below it on that trace. Returns the depths and the number of trace
    positions where a horizon lies above the one before it (depth left undefined).
    """
    if len(times_s) != len(vint) or not times_s:
        raise TimeDepthError("One interval velocity per horizon is needed")
    for v in vint:
        if not 100 <= v <= 10000:
            raise TimeDepthError("Interval velocities must be between 100 and 10 000 m/s")
    prev_t = np.zeros_like(np.asarray(times_s[0], float))
    prev_z = np.zeros_like(prev_t)
    out, crossed = [], 0
    for t, v in zip(times_s, vint):
        t = np.asarray(t, float)
        bad = t < prev_t
        crossed += int(np.sum(bad & np.isfinite(t) & np.isfinite(prev_t)))
        z = prev_z + v * (t - prev_t) / 2
        z = np.where(bad, np.nan, z)
        out.append(z)
        prev_t, prev_z = np.where(np.isfinite(z), t, np.nan), z
    return out, crossed
