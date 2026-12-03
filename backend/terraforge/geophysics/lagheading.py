"""Lag (parallax) and heading corrections of line survey data.

Lag: the sensor reading stored with a position was not measured at that position, because the sensor is towed
behind (or mounted ahead of) the positioning antenna, and because the instrument and recording system delay the
reading. With a lag L > 0 (sensor behind the antenna, or a reading recorded late), the reading stored at along-track
distance s was measured at s - L; the value belonging to the point at s is therefore the one stored at s + L:

    v_corrected(s) = v_recorded(s + L)

evaluated by linear interpolation along the line track, in the direction of travel (the order of the fiducials).
Values are moved, positions are not. Where s + L falls outside the recorded line, the corrected value is blank
(no extrapolation). A lag can also be given as a whole number of samples, for a lag known in fiducials.

Heading: a magnetometer installation adds an error that depends on the direction of travel (the aircraft's own
field, sensor orientation). It is measured with a cloverleaf test, flying over the same point on several headings,
which gives the offset to subtract for each heading. The offset for any heading is interpolated linearly and
circularly between the measured headings; each line gets the offset of its direction of travel.

References: Luyendyk (1997); Reeves (2005), Aeromagnetic Surveys: Principles, Practice and Interpretation, Geosoft.
"""

from __future__ import annotations

import numpy as np


class LagHeadingError(ValueError):
    pass


def lag_shift_distance(s: np.ndarray, v: np.ndarray, lag: float) -> np.ndarray:
    """Values at along-track distances `s` (non-decreasing, direction of travel) shifted by `lag` metres:
    out[i] = v interpolated at s[i] + lag. NaN where s[i] + lag is outside [s[0], s[-1]] or next to a NaN value."""
    s = np.asarray(s, float)
    v = np.asarray(v, float)
    n = len(s)
    out = np.full(n, np.nan)
    if n == 0:
        return out
    if n == 1:
        if lag == 0:
            out[0] = v[0]
        return out
    t = s + lag
    inside = (t >= s[0]) & (t <= s[-1])
    j = np.clip(np.searchsorted(s, t, side="right") - 1, 0, n - 2)
    # repeated positions (stationary samples): step to the last of a run so that the segment has length
    ds = s[j + 1] - s[j]
    w = np.where(ds > 0, (t - s[j]) / np.where(ds > 0, ds, 1.0), 0.0)
    w = np.clip(w, 0.0, 1.0)
    val = np.where(w == 0.0, v[j], np.where(w == 1.0, v[j + 1], v[j] * (1 - w) + v[j + 1] * w))
    out[inside] = val[inside]
    return out


def lag_shift_samples(v: np.ndarray, k: int) -> np.ndarray:
    """out[i] = v[i + k] along one line (in the direction of travel); NaN past the line's ends."""
    v = np.asarray(v, float)
    n = len(v)
    out = np.full(n, np.nan)
    if k == 0:
        return v.copy()
    if abs(k) >= n:
        return out
    if k > 0:
        out[: n - k] = v[k:]
    else:
        out[-k:] = v[: n + k]
    return out


def travel_azimuth(x: np.ndarray, y: np.ndarray) -> float:
    """Direction of travel of a line, degrees clockwise from grid north in [0, 360): from its first to its last
    sample (in fiducial order)."""
    dx = float(x[-1] - x[0])
    dy = float(y[-1] - y[0])
    if dx == 0 and dy == 0:
        raise LagHeadingError("A line starts and ends at the same point: its direction of travel is undefined")
    return float(np.degrees(np.arctan2(dx, dy)) % 360.0)


def heading_offset(azimuth: float | np.ndarray, headings: list[float], offsets: list[float]) -> np.ndarray:
    """Offset for `azimuth` (degrees) interpolated linearly around the circle between the measured (heading, offset)
    pairs. One pair gives a constant."""
    if len(headings) != len(offsets) or not headings:
        raise LagHeadingError("Give as many offsets as headings (at least one)")
    h = np.mod(np.asarray(headings, float), 360.0)
    o = np.asarray(offsets, float)
    if len(np.unique(h)) != len(h):
        raise LagHeadingError("Each heading may be given only once")
    order = np.argsort(h)
    h, o = h[order], o[order]
    a = np.mod(np.asarray(azimuth, float), 360.0)
    if len(h) == 1:
        return np.full(np.shape(a), o[0])
    hh = np.r_[h[-1] - 360.0, h, h[0] + 360.0]
    oo = np.r_[o[-1], o, o[0]]
    return np.interp(a, hh, oo)
