# Seismic (2-D post-stack lines, SEG-Y)

<!-- docs-header -->
[Documentation](../README.md) › [Scientific reference](README.md)

> 2-D post-stack seismic lines from SEG-Y: import and georeferencing, non-destructive display processing, processed copies, horizon picking and time–depth conversion.
<!-- /docs-header -->

<!-- toc -->
**Contents**

- [Scope](#scope)
- [Import](#import)
- [Display (non-destructive)](#display-non-destructive)
- [Saving a processed copy](#saving-a-processed-copy)
- [Horizon picking](#horizon-picking)
- [Time–depth conversion](#timedepth-conversion)
- [References](#references)
- [Synthetic sample](#synthetic-sample)
<!-- /toc -->

Implementation:
- `backend/terraforge/geophysics/seismic.py`: band-pass, AGC, spectrum, Ricker wavelet (pure functions);
- `backend/terraforge/geophysics/horizons.py`: event detection and seeded horizon tracking (pure functions);
- `backend/terraforge/geophysics/timedepth.py`: velocity models for time–depth conversion (pure functions);
- `backend/terraforge/services/horizons.py` and the `seismic_horizons` table: stored horizons; API under `/api/datasets/{id}/seismic/horizons` and `/api/seismic/horizons/{id}`;
- `backend/terraforge/services/seismic.py`: SEG-Y import through **segyio** (LGPL-3.0-or-later, used as an unmodified library), georeferencing, rendering;
- the `seismic.filter`, `seismic.horizon_export`, `seismic.time_to_depth` and `seismic.horizons_to_depth` operations;
- UI: `frontend/src/components/Seismic.tsx`.

Tests:
- `tests/test_seismic_dsp.py`: Ricker peak frequency, removal of a 3 Hz swell by the band-pass, AGC equalising 1/t decay;
- `tests/test_seismic_api.py`: headers, coordinate scalar, rendering, filtered SEG-Y round trip;
- `tests/test_seismic_horizons.py`: sub-sample events on a Ricker wavelet, tracking across a dipping event and a fault, the sample line against its true reflector times, API, export, project file and duplication;
- `tests/test_time_depth.py`: closed forms against numerical integration, table interpolation and extrapolation, linear fit, layer cake, both operations on the sample line with the sample checkshot;
- E2E `test_seismic_workflow`, `test_seismic_horizon_picking`.

## Scope

TerraForge displays and QCs **stacked/migrated 2-D lines**. It does not process prestack data. In particular, it does none of the following:
- geometry assignment;
- NMO correction;
- stacking;
- migration;
- velocity analysis;
- depth conversion of the traces themselves (only interpreted times are converted).

Horizons are picked on 2-D lines and converted to depth with a vertical velocity model (below). 3-D volumes and well ties (synthetic seismograms) are not implemented.

## Import

- The original SEG-Y file is preserved unchanged and is the dataset's storage. A table of trace positions (`traces.csv`) is derived from it.
- **Trace positions**: the user chooses where they come from:
  - CDP X/Y (bytes 181/185);
  - source X/Y (bytes 73/77);
  - manual georeferencing (first-trace position, grid azimuth, trace spacing).

  The coordinate scalar (bytes 71–72) is always applied per SEG-Y: a negative value divides, a positive value multiplies.
  The scalars found are shown in the Headers tab.
- **CRS**: must be stated; it is never inferred from header values.
- **Vertical domain**: two-way time (ms) or depth (sample interval read as metres), stated by the user.
- The textual header (EBCDIC or ASCII), the sample format code and the measurement system are kept in metadata.
- A LineString map layer of the trace positions is created, decimated to ≤ 500 vertices for display.

## Display (non-destructive)

Rendering parameters are applied on the fly to a copy of the traces. The stored data are never changed.

| Step | Method |
|---|---|
| Band-pass | Butterworth, order 4, second-order sections applied forward and backward (`scipy.signal.sosfiltfilt`): zero phase, effective response \|H\|². High-pass or low-pass alone if one corner is empty. Corners must lie between 0 and Nyquist. |
| AGC | Each sample is divided by the RMS amplitude in a centred window of L ms (ε = 10⁻⁶ × global RMS avoids division by zero). |
| Clip | Symmetric, at the chosen percentile of \|amplitude\| (default 99 %). |
| Colours | Grey (positive = black), blue–white–red, red–blue. |
| Decimation | Traces and samples are decimated by integer steps (ceil(n / max)) to fit the image size. Each pixel is a real sample; there is no interpolation. |

The spectrum tab shows the mean amplitude spectrum over all traces (Hann taper), in dB relative to its maximum, for the stored data and, if a
display filter is active, for the filtered data. In the depth domain the axis is wavenumber (cycles/km).

AGC destroys relative amplitudes. Do not interpret amplitudes on AGC'd displays.

## Saving a processed copy

`seismic.filter` applies band-pass and/or AGC to all traces and writes a **new** SEG-Y:
- all binary and trace headers are copied;
- samples are written as IEEE float (format 5);
- the operation and its parameters are appended to `metadata.seismic.processing`.

The source line is untouched, and the run is in the provenance history.

## Horizon picking

A **horizon** is a two-way time per trace on one event of the wavelet:
- `peak` (positive maximum), `trough` (negative minimum), or a zero crossing (`zero_pos`: − to +, `zero_neg`: + to −);
- positions are refined below the sample interval: parabolic through the three samples around an extremum, linear for a
  zero crossing. On a noise-free 30 Hz Ricker wavelet sampled at 2 ms, the peak is found within 0.2 ms.

Horizons are **interpretations**:
- stored apart from the traces, which are never changed (`seismic_horizons` table, one row per horizon and line);
- each pick records how it was made: `seed`, `manual` or `auto`, with the tracking similarity for auto picks;
- every change increases the horizon's version, and a stale edit is refused (409);
- the last tracking parameters and the software version are kept with the horizon;
- horizons travel with the project file and with **Duplicate project**.

**Picking** (*Seismic section ▸ Horizon*):
- **Seeds**: click near the event; the seed snaps to the nearest event of the horizon's type within ± search.
- **Manual**: a pick on one trace, snapped the same way. Manual picks and seeds are never moved by tracking.
- **Erase**: click the first and the last trace of a range (auto picks only, or all).
- **Track** grows the horizon from all seeds and manual picks; **Retrack** first removes the auto picks; **Clear auto**
  keeps only seeds and manual picks.

**Tracking** (best-first, amplitude and similarity; after the auto-trackers described by Dorn 1998):
1. The traces are band-passed first (default 10–60 Hz, zero-phase), as for display.
2. From every picked trace, the neighbouring traces are considered. Every event of the type within ± *search* (default
   8 ms) of the current time is a candidate.
3. The candidate whose waveform (± *correlation*, default 20 ms) best matches the current trace, by normalised
   cross-correlation, is kept as the proposal for that trace. For peaks and troughs, its amplitude must be within a factor
   *max. amplitude ratio* (default 3) of the current pick.
4. Proposals are accepted in order of similarity, highest first, over the whole line, if the similarity is at least
   *min. similarity* (default 0.5). Each accepted pick proposes its own neighbours.

Because growth is best-first, each side of a fault is filled from its own seeds before a weak link across the fault would
be considered. Tracking stops where no candidate meets the limits: at faults larger than the search window, pinch-outs
and noise. The notes list the untracked ranges.

**Export:**
- `seismic.horizon_export` writes the picks as a point layer: `TWT_MS`, trace, CDP, distance, pick kind and similarity,
  at the CDP positions. The layer is marked *interpreted* and records the horizon version;
- **CSV** downloads the same table, with a header line naming the horizon and its version.

**Validation on the synthetic line** (`synthetic_seismic_horizons_truth.csv` gives the true time of each reflector on
every trace). Defaults, band-pass 10–60 Hz; seeds 4 ms off the event; errors exclude the traces next to the fault:

| Reflector (event, signal/noise*) | Seeds | Picked traces | Max error | RMS error |
|---|---|---|---|---|
| R1 (peak, 5.9) | 2 (one each side of the fault) | 409/409 | 2.7 ms | 0.9 ms |
| R2 (trough, 4.6) | 2 | 206/409 | 5.4 ms | 1.3 ms |
| R2 | 5 (every ~100 traces) | 409/409 | 5.4 ms | 1.3 ms |
| R3 (peak, 6.8) | 2 | 409/409 | 3.0 ms | 0.8 ms |
| R4 (trough, 3.6) | 5 | 162/409 | 4.6 ms | 1.7 ms |
| R5 (peak, 5.1) | 2 | 409/409 | 5.1 ms | 1.0 ms |

- \*Signal/noise: median peak amplitude of the reflector ÷ standard deviation of the noise around it, on the band-passed
  traces (measured against the noise-free version of the line).
- The sample interval is 2 ms.
- The tracker never skipped a cycle and never followed noise across the fault.
- The one trace at the fault (235) can be taken by either side. That ambiguity is in the data.
- Without band-pass, the 3 Hz swell of this sample shifts the extrema and lowers the similarity: tracking stops after a
  few traces, with errors up to 6 ms.
- With a lower similarity limit and no amplitude check, a single seed can cross the fault and follow noise (errors of
  60 ms, the throw). Seeds on both sides and best-first growth prevent that.

**Limitations:**
- 2-D lines only: no 3-D volumes or tie of horizons between intersecting lines;
- picks are in two-way time; convert them with the operations in the next section;
- the tracker follows waveform continuity only, not geology. Where reflectors converge it can jump to a neighbouring
  event within the search window; check the picks, and narrow the window or add seeds;
- no fault interpretation: faults appear as gaps or as jumps between seeds.

## Time–depth conversion

Two operations convert interpreted **two-way times** (TWT) to depth below the **seismic reference datum** (SRD, where
TWT = 0), assuming vertical propagation (dτ/dz = 2/v(z)):

- `seismic.time_to_depth`: a point layer with a TWT field in ms (for example horizon points from `seismic.horizon_export`);
- `seismic.horizons_to_depth`: every pick of the horizons of a line in one point layer (HORIZON, TRACE, CDP, X, Y, DIST_M,
  TWT_MS, …).

Both add `DEPTH_M`, `ELEV_M` (= SRD elevation − depth) and `VAVG_MS` (average velocity 2z/t). Outputs are marked
*interpreted*; the velocity model (with every table point and its interval velocity, or the fitted parameters) is stored in
the dataset metadata and in the processing history.

**Velocity models:**

| Model | Parameters | Depth from two-way time τ |
|---|---|---|
| `constant` | v | z = v·τ/2 |
| `linear` | v0 (at the datum), k | v(z) = v0 + k·z ⇒ z = (v0/k)·(exp(k·τ/2) − 1), τ = (2/k)·ln(1 + k·z/v0) |
| `table` | checkshot/VSP pairs "TWT ms : depth m" | piecewise linear in τ (constant interval velocity 2Δz/Δτ between points); (0, 0) is added; below the last point, the last interval velocity |
| `linear_fit` | the same pairs | v0 and k fitted to the table by least squares in time (depths taken as exact), then as `linear` |
| layer cake (`horizons_to_depth`, `method = layer_cake`) | one interval velocity per horizon, top first | z_n = z_(n−1) + v_n·(τ_n − τ_(n−1))/2 on each trace |

In the toolbox the table is typed as comma-separated pairs, e.g. `0:0, 250:230, 500:480`. A table must increase in both
time and depth and give interval velocities between 100 and 10 000 m/s; otherwise the job is refused with the reason.
For the layer cake, horizons are ordered by their median time. Where a horizon lies above the one before it on a trace
(crossing picks), or the horizon above is not picked there, the depth is left empty and counted in a warning.

**Validation:**
- the linear closed form equals 2∫dz/v(z) integrated numerically (relative error < 10⁻¹²), and depth → time → depth
  round-trips;
- a table sampled every 50 m from the linear model reproduces it within 0.11 m (the chord error of a convex curve);
- layer-cake depths equal the formula above on the stored picks (to the 0.01 m rounding of the output).

**Synthetic checkshot** (`synthetic_seismic_checkshot_syn_s1.csv`, well SYN-S1 at trace 100; true v(z) = 1800 + 0.6·z m/s;
0.5 ms Gaussian noise on the times; 50–1550 m):
- `linear_fit` recovers v0 = 1800.0 m/s and k = 0.599 1/s; RMS time residual 0.57 ms (the noise);
- depths of the true reflector times with the `table` model: RMS 0.35–0.41 m for R1–R4 (≤ 1550 m); R5 reaches 1654 m,
  below the deepest checkshot, and the extrapolated last interval velocity (noisy over one 50 m interval) gives RMS 3.0 m,
  max 7.3 m (the job warns);
- horizons as picked in the demo (table model; traces next to the fault excluded), against the true depth of the true time:

| Horizon | Depth range | RMS error | Max error |
|---|---|---|---|
| R1 | 234–500 m | 0.96 m | 2.8 m |
| R2 | 434–661 m | 1.39 m | 6.5 m |
| R3 | 701–1067 m | 1.01 m | 4.2 m |
| R5 (152 of 409 picks below the table) | 1300–1654 m | 3.38 m | 9.9 m |

  The errors down to R3 are those of the picks (about 1 ms × v/2). With `linear_fit` instead, R5 drops to 1.4 m RMS,
  because the fitted curve extrapolates the velocity gradient rather than one noisy interval.

**Limitations:**
- one velocity function per operation: no lateral velocity variation, no velocity maps or grids;
- vertical rays from the datum: no ray bending, no anisotropy, no image-ray correction of time-migrated data;
- the datum elevation is a parameter: TerraForge does not read or apply datum statics from the SEG-Y headers;
- well tops are not used to calibrate the model, and there is no synthetic seismogram (well tie) yet;
- the seismic traces themselves are not converted to depth.

## References

- Yilmaz, Ö. (2001). *Seismic Data Analysis*, 2nd ed. SEG.
- Ricker, N. (1953). The form and laws of propagation of seismic wavelets. *Geophysics* 18(1), 10–40.
- SEG Technical Standards Committee (2017). *SEG-Y rev 2.0 Data Exchange Format*.
- Dorn, G.A. (1998). Modern 3-D seismic interpretation. *The Leading Edge* 17(9), 1262–1272. doi:10.1190/1.1438121
- Al-Chalabi, M. (1997). Time–depth relationships for multilayer depth conversion. *Geophysical Prospecting* 45(4), 715–720.
- Claerbout, J.F. *Basic Earth Imaging*. Stanford Exploration Project (interval velocity increasing linearly with depth). https://sepwww.stanford.edu/sep/prof/bei/

## Synthetic sample

`synthetic_seismic_line_utm23s.sgy` is a **synthetic** line along section A–A′:
- 409 traces × 751 samples, 2 ms;
- dipping reflectors convolved with a 30 Hz Ricker wavelet;
- a normal fault with 60 ms throw;
- 1/t amplitude decay;
- a 3 Hz swell and random noise.

CDP X/Y are stored in centimetres with scalar −100, to exercise the scalar handling.

`synthetic_seismic_horizons_truth.csv` gives the true two-way time of the five reflectors on every trace, from the same
geometry: R1, R3 and R5 are peaks (positive reflection coefficient), R2 and R4 troughs; the fault lies between traces 235
and 236.

`synthetic_seismic_checkshot_syn_s1.csv` is a **synthetic** checkshot survey of a vertical well SYN-S1 at trace 100 (CDP
1100): depth every 50 m from 50 to 1550 m below the seismic reference datum, the two-way time of the linear model
v(z) = 1800 + 0.6·z m/s with 0.5 ms Gaussian noise (`TWT_MS`), and the exact time (`TWT_TRUE_MS`).
