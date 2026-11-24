# Drillholes: conventions, desurveying, validation

Implementation:
- `backend/terraforge/geology/drillholes.py` (mathematics)
- `backend/terraforge/services/boreholes.py` (import)
- `backend/terraforge/api/boreholes.py`
- `frontend/src/components/Boreholes.tsx`

Tests:
- `backend/tests/test_desurvey.py` (analytic references)
- `backend/tests/test_boreholes_api.py`

## Input tables

| Table | Required columns | Optional |
|---|---|---|
| Collar | hole id, X (easting), Y (northing), Z (elevation) | total depth, collar azimuth, collar dip, any other attributes (kept) |
| Survey | hole id, depth, azimuth, dip | — |
| Interval tables (any number, e.g. lithology, assay, alteration) | hole id, from, to | any attributes; a unit per numeric column; a "must cover the whole hole" flag |

- Column roles are suggested from common names, then confirmed by you.
- Original files are preserved and checksummed.
- All mapping choices are recorded in the `import.boreholes` provenance run.

## Conventions (explicit, recorded, never guessed)

- **Dip convention of the files** must be chosen (the import is refused otherwise):
  - `negative_down`: −60 means 60° below horizontal. Common in exploration databases.
  - `positive_down`
  - `inclination_from_vertical`: 0° = vertically down.

  The wizard describes the sign pattern of the preview values to help you choose, but does not choose.
- **Stored canonical form**: depth in metres (feet converted with 0.3048 m); dip = degrees below horizontal, positive downward, in [−90, 90] (negative values are upward holes); azimuth clockwise from the stated reference north.
- **CRS**: collars must be in a projected CRS with metric units. Geographic CRSs are refused, because desurvey distances are in metres.
- **Exports** (ZIP) write the canonical tables, the desurveyed traces, `crs.wkt`, and a README stating the conventions.

## Minimum-curvature desurvey

Between consecutive survey stations the trajectory is modelled as a circular arc tangent to both station directions (Taylor & Mason 1972; Sawaryn & Thorogood 2005):

- dogleg β = arccos(t₁·t₂)
- ratio factor RF = (2/β)·tan(β/2), with RF → 1 as β → 0
- ΔP = ΔMD/2 · (t₁ + t₂) · RF

The tangent is t = (cos δ sin α, cos δ cos α, −sin δ), with x east, y north, z up.

**Positions inside a segment lie on the same arc.** The tangent is found by spherical linear interpolation, and the arc formula is applied with the partial dogleg. Interval segments and their midpoints are therefore exact for the model, rather than a linear interpolation between stations.

### Rules (each one reported per hole)

| Situation | Treatment |
|---|---|
| No survey | Collar azimuth/dip (straight hole); if absent, **vertical**. Reported as a warning. |
| First survey below 0 m | The collar orientation is taken from the first survey. |
| Last survey above total depth | Straight extrapolation along the last tangent. |
| Dogleg severity > 5°/30 m (configurable) | Warning. |
| Dogleg > 179° between stations | Error: hole not desurveyed. |
| Duplicate survey depths, values out of range | Error: hole not desurveyed. |

### Validation of the method (tests)

| Test | Result |
|---|---|
| Vertical hole and straight inclined hole | Closed form, exact. |
| **Planar build-up arc** (60° over 300 m) with 2, 3 and 4 stations | Positions **and** interpolated positions equal the analytic arc to 1e-8 m. |
| **3D arc** (azimuth and dip both change, tangent rotating in a tilted plane) | Exact to 1e-7 m; dogleg severity equals 30/R in degrees. |
| Azimuth wrap-around 359° → 1° | No spurious easting drift. |
| Synthetic dataset, end of hole vs an independent balanced-tangential computation | < 0.2 m. |
| Trace path length | Equals total depth (relative 1e-4). |
| Declaring the wrong dip convention | Holes go upward, which the test detects (the reason the convention is mandatory). |

## Interval validation

Per table and hole:

| Level | Checks |
|---|---|
| Error | orphan hole id (no collar), missing from/to, from ≥ to or negative, overlaps |
| Warning | interval beyond total depth; gaps, when the table must cover the whole hole (including 0 m → first interval and last interval → total depth) |
| Info | gaps in sampling tables (unsampled intervals are normal) |

Collar checks: duplicate ids (first kept, error); missing coordinates (hole skipped, error); missing total depth (taken from the deepest survey or interval, warning).

## Derived map layers

The `borehole.desurvey` run records the method, the sample step and the dogleg threshold. It produces:

- **collars**: 3D points, with total depth, survey count and end-of-hole XYZ;
- **traces**: 3D lines sampled every 5 m plus the stations;
- **one layer per interval table**: 3D line segments along the arc, with all attributes and the XYZ of each midpoint.

These are ordinary vector datasets: styling, filtering, attribute table, identify (with a link to the strip log), export and layouts all work on them.

## Limitations

- Drillhole data are read-only after import: re-import to correct. Editing and versioning of drillhole tables are not implemented.
- Magnetic declination is not applied to survey azimuths; the azimuth reference is only recorded.
- No downhole geophysics (LAS) tracks yet. No composite or interval regularisation.
- Cross-sections with projected drillholes are the next step (Phase 4, part 2).

## Sample data

`sample-data/synthetic_dh_*.csv` contains 8 SYNTHETIC holes. The collar elevation is sampled from the synthetic DEM, and dips use the negative-downward convention. Deliberate QC issues:
- SYN-DH-03 has a duplicate assay sample, producing two overlapping pairs;
- SYN-DH-05 has a lithology gap from 40 to 45 m.
