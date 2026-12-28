# Seismic (2-D post-stack lines, SEG-Y)

<!-- docs-header -->
[Documentation](../README.md) › [Scientific reference](README.md)

> 2-D post-stack seismic lines from SEG-Y: import and georeferencing, non-destructive display processing and processed copies.
<!-- /docs-header -->

Implementation:
- `backend/terraforge/geophysics/seismic.py`: band-pass, AGC, spectrum, Ricker wavelet (pure functions);
- `backend/terraforge/services/seismic.py`: SEG-Y import through **segyio** (LGPL-3.0-or-later, used as an unmodified library), georeferencing, rendering;
- the `seismic.filter` operation;
- UI: `frontend/src/components/Seismic.tsx`.

Tests:
- `tests/test_seismic_dsp.py`: Ricker peak frequency, removal of a 3 Hz swell by the band-pass, AGC equalising 1/t decay;
- `tests/test_seismic_api.py`: headers, coordinate scalar, rendering, filtered SEG-Y round trip;
- E2E `test_seismic_workflow`.

## Scope

TerraForge displays and QCs **stacked/migrated 2-D lines**. It does not process prestack data. In particular, it does none of the following:
- geometry assignment;
- NMO correction;
- stacking;
- migration;
- velocity analysis;
- time–depth conversion.

3-D volumes, horizon picking and well ties are not implemented.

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

## References

- Yilmaz, Ö. (2001). *Seismic Data Analysis*, 2nd ed. SEG.
- Ricker, N. (1953). The form and laws of propagation of seismic wavelets. *Geophysics* 18(1), 10–40.
- SEG Technical Standards Committee (2017). *SEG-Y rev 2.0 Data Exchange Format*.

## Synthetic sample

`synthetic_seismic_line_utm23s.sgy` is a **synthetic** line along section A–A′:
- 409 traces × 751 samples, 2 ms;
- dipping reflectors convolved with a 30 Hz Ricker wavelet;
- a normal fault with 60 ms throw;
- 1/t amplitude decay;
- a 3 Hz swell and random noise.

CDP X/Y are stored in centimetres with scalar −100, to exercise the scalar handling.
