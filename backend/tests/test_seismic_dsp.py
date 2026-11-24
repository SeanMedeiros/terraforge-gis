"""Seismic trace processing against analytic signals."""

import numpy as np
import pytest

from terraforge.geophysics import seismic as sm

DT = 0.002


def sine(f, n=2000):
    t = np.arange(n) * DT
    return np.sin(2 * np.pi * f * t)


def test_bandpass_amplitude_and_zero_phase():
    x = np.vstack([sine(5), sine(30), sine(120)])
    y = sm.bandpass(x, DT, 10, 60)
    mid = slice(500, 1500)  # away from the edges
    amp = np.sqrt(2 * np.mean(y[:, mid] ** 2, axis=1))
    assert amp[1] == pytest.approx(1.0, abs=0.02)  # passband kept
    assert amp[0] < 0.02 and amp[2] < 0.01  # stopbands removed (|H|^2 of a 4th-order Butterworth)
    # zero phase: a Ricker wavelet keeps its peak position
    t, w = sm.ricker(30, DT)
    tr = np.zeros(1001)
    tr[500 - len(w) // 2: 500 - len(w) // 2 + len(w)] = w
    f = sm.bandpass(tr, DT, 10, 80)
    assert int(np.argmax(f)) == int(np.argmax(tr))
    with pytest.raises(sm.SeismicError):
        sm.bandpass(x, DT, 300, None)  # above Nyquist (250 Hz)
    with pytest.raises(sm.SeismicError):
        sm.bandpass(x, DT, 60, 10)


def test_agc_equalises_a_decaying_signal():
    t = np.arange(3000) * DT
    x = np.exp(-t / 1.0) * sine(25, 3000)
    y = sm.agc(x, DT, 0.25)
    early = np.sqrt(np.mean(y[200:600] ** 2))
    late = np.sqrt(np.mean(y[2200:2600] ** 2))
    assert early == pytest.approx(1.0, abs=0.1) and late == pytest.approx(1.0, abs=0.1)


def test_ricker_peak_frequency_in_spectrum():
    t, w = sm.ricker(30, DT)
    tr = np.zeros(2048)
    tr[1000: 1000 + len(w)] = w
    f, s = sm.amplitude_spectrum(tr, DT)
    assert f[np.argmax(s)] == pytest.approx(30, abs=1.0)
    assert sm.clip_limits(np.array([-3.0, 1.0, 2.0]), 100) == 3.0
