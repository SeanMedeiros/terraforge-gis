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

## Downhole logs (LAS 1.2 / 2.0)

Wireline or slimline logs (gamma ray, resistivity, density, susceptibility …) are attached to holes of a drillhole
dataset. Each curve is stored as measured depth from the collar (m) plus values, grouped in a named **log set**
(one logging campaign). Reading uses lasio (MIT).

| Rule | Behaviour |
|---|---|
| Depth index | Must be measured depth (`DEPT`, `DEPTH`, `MD` …). TVD/elevation-indexed files are refused: they cannot be placed along a deviated hole without knowing how they were computed. |
| Depth unit | Taken from the index curve (`M`, `F`, `FT` …). A file without a recognisable unit must have one chosen explicitly; a stated unit is never reinterpreted (refused). |
| Depth reference | LAS depths are measured from the logging datum. Stored MD = log depth − **depth offset**. The offset is a required input per file: 0 when the datum is the collar, otherwise the datum height above the collar, e.g. a rig floor. `DREF`/`EDF`/`EKB`/`EGL` header values are shown as hints and a contradiction is flagged, but they are never applied automatically. |
| Missing data | Only the header `NULL` value (plus values the user lists) and ±inf. Sentinels such as -999 are not assumed. |
| Order | Logs recorded upward are sorted; repeated depths are dropped (first kept); samples above the collar are dropped; samples below total depth are kept and reported. Every such action is a warning. |
| Hole matching | `WELL`/`UWI` matched to hole ids exactly, then after removing separators and case (`SYN DH 04` → `SYN-DH-04`). Only a suggestion: the user confirms each file. |
| Provenance | Originals stored unchanged with their SHA-256. The import is a processing run (`import.las_logs`) whose parameters record hole, depth unit and offset per file. |

**Validation**:
- **Contact alignment.** On the synthetic logs, curve contacts (mid-value crossings of GR or density) coincide with the
  logged lithology contacts within 0.10 m, the sample step:

  | Hole | Condition | Contacts checked | Largest misfit |
  |---|---|---|---|
  | SYN-DH-01 | metres | 3 | 0.06 m |
  | SYN-DH-04 | depths in feet, logged upward | 5 | 0.10 m |
  | SYN-DH-06 | rig-floor datum with offset 0.80 m | 4 | 0.10 m |

  The same DH-06 file imported with offset 0 is wrong by 0.74–0.78 m, which the test detects.
- **Null interval.** SYN-DH-03's RES null interval is read as exactly 60.0–62.5 m.

**Display and export**:
- The strip log shows each curve as a track (logarithmic automatically when the values span more than two decades;
  switchable).
- A cross-section can show one curve beside every projected hole. The curve is block-averaged to 1 m, every point
  is placed along the desurveyed trace at its MD, and one scale is shared by all holes (1st–99th percentile;
  logarithmic beyond two decades). The scale is stated in the legend.
- The drillhole ZIP export contains, per log set:
  - `<hole>.csv` and a canonical LAS 2.0 file (MD from collar in metres);
  - the original files.

## Editing after import

Collars, surveys and interval tables can be corrected, holes added and holes deleted (*Edit hole…* in the strip log,
*Add hole…* in the panel; `PATCH/POST/DELETE /api/datasets/{id}/boreholes/holes…`).

- **Units**: values are entered in the dataset's canonical units (m, dip positive downward, the recorded azimuth
  reference), which the editor states.
- **Every save requires a reason.** It is stored in `bh_edits` with the complete before/after state of the changed
  parts, the account and the revision, and recorded as a `borehole.edit` processing run.
- **After a save**:
  - the hole is desurveyed again (minimum curvature) and its validation issues are recomputed (QC findings are
    allowed and reported as at import);
  - its features in the collar, trace and interval layers are replaced in place, so layer ids and styles survive.
- **Refused**: invalid from/to, duplicate survey stations and values outside physical ranges. An edit based on an
  outdated revision is also refused (optimistic concurrency).
- **Originals**: the source files are not modified and still verify. The dataset status becomes `corrected`, and
  the export includes `edits.json`.
- **Validated**: filling SYN-DH-05's 40–45 m gap removes its gap warning. Removing SYN-DH-03's duplicate assay
  removes both overlap errors. Raising a collar by 2.35 m raises the whole trace by exactly 2.35 m.

## Limitations

- Magnetic declination is not applied to survey azimuths; the azimuth reference is only recorded.
- No composite or interval regularisation.
- **LAS**:
  - LAS 3.0 and DLIS are not supported;
  - only measured-depth logs can be imported;
  - logs are not resampled on import (they are stored at their own sampling).
- **Editing** works hole by hole: no bulk find-and-replace, and no reversion to an earlier revision other than
  editing back. The history holds the values needed to do so.

## Sample data

`sample-data/synthetic_dh_*.csv` contains 8 SYNTHETIC holes. The collar elevation is sampled from the synthetic DEM, and dips use the negative-downward convention. Deliberate QC issues:
- SYN-DH-03 has a duplicate assay sample, producing two overlapping pairs;
- SYN-DH-05 has a lithology gap from 40 to 45 m.
