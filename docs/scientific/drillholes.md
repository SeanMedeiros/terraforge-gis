# Drillholes: conventions, desurveying, validation

<!-- docs-header -->
[Documentation](../README.md) › [Scientific reference](README.md)

> Drillhole tables and conventions, minimum-curvature desurvey, interval validation, downhole logs, editing after import and compositing.
<!-- /docs-header -->

<!-- toc -->
**Contents**

- [Input tables](#input-tables)
- [Conventions (explicit, recorded, never guessed)](#conventions-explicit-recorded-never-guessed)
- [Minimum-curvature desurvey](#minimum-curvature-desurvey)
- [Interval validation](#interval-validation)
- [Derived map layers](#derived-map-layers)
- [Downhole logs (LAS 1.2 / 2.0 / 3.0, DLIS)](#downhole-logs-las-12--20--30-dlis)
- [Editing after import](#editing-after-import)
- [Compositing (borehole.composite)](#compositing-boreholecomposite)
- [Limitations](#limitations)
- [Sample data](#sample-data)
<!-- /toc -->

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

## Downhole logs (LAS 1.2 / 2.0 / 3.0, DLIS)

Wireline or slimline logs (gamma ray, resistivity, density, susceptibility …) are attached to holes of a drillhole
dataset. Each curve is stored as measured depth from the collar (m) plus values, grouped in a named **log set**
(one logging campaign). LAS 1.2/2.0 is read with lasio (MIT); LAS 3.0 and DLIS by TerraForge's own readers
(see [data-formats.md](../data-formats.md)). A LAS 3.0 file can hold several data sections and a DLIS file several
frames: each is a **data set** with its own row in the import, its own hole and its own depth offset. A curve can
come from only one data set per hole and log set.

| Rule | Behaviour |
|---|---|
| Depth index | Must be measured depth (`DEPT`, `DEPTH`, `MD` …; in DLIS, a frame with `INDEX-TYPE = BOREHOLE-DEPTH`). TVD/elevation-indexed files are refused: they cannot be placed along a deviated hole without knowing how they were computed. Time-indexed DLIS frames and LAS 3.0 sections without a depth index (e.g. tops) are listed as not importable. |
| Depth unit | Taken from the index channel (`M`, `F`, `FT` …; DLIS also `cm`, `mm`, `in`, `0.1 in`). A file without a recognisable unit must have one chosen explicitly; a stated unit is never reinterpreted (refused). |
| Depth reference | LAS depths are measured from the logging datum. Stored MD = log depth − **depth offset**. The offset is a required input per file: 0 when the datum is the collar, otherwise the datum height above the collar, e.g. a rig floor. `DREF`/`EDF`/`EKB`/`EGL` header values are shown as hints and a contradiction is flagged, but they are never applied automatically. |
| Missing data | Only the header `NULL` value (plus values the user lists) and ±inf. Sentinels such as -999 are not assumed. |
| Order | Logs recorded upward are sorted; repeated depths are dropped (first kept); samples above the collar are dropped; samples below total depth are kept and reported. Every such action is a warning. |
| Hole matching | `WELL`/`UWI` matched to hole ids exactly, then after removing separators and case (`SYN DH 04` → `SYN-DH-04`). Only a suggestion: the user confirms each file. |
| Provenance | Originals stored unchanged with their SHA-256. The import is a processing run (`import.las_logs`) whose parameters record format, data set, hole, depth unit and offset per data set. |

**Validation**:
- **Contact alignment.** On the synthetic logs, curve contacts (mid-value crossings of GR or density) coincide with the
  logged lithology contacts within 0.10 m, the sample step:

  | Hole | Condition | Contacts checked | Largest misfit |
  |---|---|---|---|
  | SYN-DH-01 | metres | 3 | 0.06 m |
  | SYN-DH-04 | depths in feet, logged upward | 5 | 0.10 m |
  | SYN-DH-06 | rig-floor datum with offset 0.80 m | 4 | 0.10 m |

  The same DH-06 file imported with offset 0 is wrong by 0.74–0.78 m, which the test detects.
- **LAS 3.0 and DLIS.** The generator writes the same kind of synthetic logs for SYN-DH-02 as LAS 3.0 (comma
  delimited; a log section with a two-element array and a text channel, a core section, a tops section) and for
  SYN-DH-05 as DLIS (depth as float32 in tenths of an inch from a rig floor 1.20 m above the collar; a time-indexed
  frame; a 32-element image channel). After import every sample lies at the depth at which it was generated
  (within 10⁻⁴ m, the float32 resolution), and the curve contacts fall within 0.04–0.08 m (DH-02, 4 contacts) and
  0.04–0.17 m (DH-05, 4 contacts; the 0.17 m case is a contact blurred by the 5 % noise) of the lithology contacts.
  The DLIS file imported with offset 0 is wrong by more than 1 m, which the test detects.
- **DLIS reader.** On files written by dliswriter (two logical files; int8–uint32, float32/64 channels; a
  three-element array channel; a TIF-wrapped copy) the frames, channels, units, representation codes and every
  value equal dlisio's. The IBM, VAX and FSHORT conversions are checked against worked bit patterns.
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

### Bulk edits

*Bulk edit…* in the drillhole panel applies one rule to many holes (`borehole.bulk_edit`; code
`terraforge/services/bhbulk.py`).
- **Target**: the intervals of one table (not a derived one — edit its source and run the operation again), or the
  collars; all holes or a list.
- **Condition** (optional): a field and =, ≠, <, ≤, >, ≥, one of, empty, not empty. Numeric comparisons only
  match numeric values.
- **Actions**:
  - *Replace* one value by another (exact match, e.g. a mistyped lithology code) or *set* a value.
  - *Multiply* or *add* to a numeric field. Values that are not numbers are left alone and counted. *Multiply* can
    also change the unit recorded for an interval field (ppb → ppm with factor 0.001).
  - *Clear* a property; *delete* the matching intervals.
- **Preview first.** The preview lists, per hole, the rows that would change, with an example, and the hole's
  current revision. Applying needs those revisions back. If any hole changed after the preview, nothing is applied
  (409).
- **One transaction, one run.** Every changed hole gets a new revision, with the reason prefixed "Bulk edit:", and
  is desurveyed, validated and redrawn as after a single edit.
- **Validated**:
  - a code replaced in every hole changes exactly the matching rows, in one run;
  - scaling with a filter changes only the rows that match, and records the new unit;
  - a collar offset raises the trace by the offset;
  - an edit made after the preview blocks the whole bulk edit.

### Reverting to an earlier revision

*Edit history…* in the drillhole panel (or *Revert to an earlier revision…* in a hole's History tab) lists every
edit, deleted holes included. *Undo from here* brings a hole back to its state before that edit (`POST
…/holes/{hole_id}/revert`).
- **How the state is rebuilt.** The state at revision r starts from the current one and undoes, newest first,
  every later edit with its recorded "before":
  - an update restores the parts it changed;
  - a deletion restores the whole hole;
  - a creation removes it.
- **The history is kept.** The result is saved as a *new* edit (an update, a re-creation or a deletion) whose
  reason starts with "Reverted to revision r". Only the parts that differ are written.
- **Limits**: derived tables are not restored (they are marked stale, to be recomputed). Log curves deleted with
  a hole cannot be restored; their number is reported.
- **Validated**:
  - after two edits, reverting to 0 gives back exactly the imported collar, surveys and intervals;
  - a deleted hole reverted comes back identical, with its map features;
  - a hole created in the app, reverted to 0, is deleted;
  - an outdated base revision is refused.

## Compositing (`borehole.composite`)

Composites regularise sample support before statistics, variography or estimation. They are written as a new
**derived interval table** of the same dataset, plus a derived map layer. The sample table is never changed.

**Composite boundaries**:
- **Fixed length L**: composites run from the top of each *run*. A run is a maximal stretch of one domain (adjacent
  intervals of the same value are merged) or, without domains, the sampled extent of the hole (or from the collar,
  on request).
- **Clipping**: runs are clipped to the sampled extent of the hole, so no empty composites are made above the first
  or below the last sample.
- **Domains**: a composite never crosses a domain boundary. The domain can be any categorical field of any interval
  table (e.g. `lithology.UNIT`), and compositing can be restricted to chosen values.
- **One per domain**: one composite per run.

**Residual** (the last piece of a run shorter than L):
- *add to previous* when shorter than f·L (default f = 0.5);
- *discard* when shorter than f·L;
- *keep*;
- *best fit*: n = max(1, round(R/L)) equal composites of length R/n.

**Value of a composite**: g_c = Σ g_i w_i / Σ w_i over the sampled parts of the overlapping samples, with
w_i = l_i (length) or l_i ρ_i (length × density, i.e. mass, density per sample with a stated default). Samples
are split at composite boundaries.

**Missing data and detection limits**:
- **Unsampled core** is *missing* by default and does not dilute. *Zero grade* is an explicit alternative, with a
  warning.
- **Coverage**: a composite carries a value only when the sampled fraction of its length reaches the threshold
  (default 0.5). The fraction is stored as `<field>_cov`.
- **Below detection** (`<DL`, or a negative number if chosen): replaced by DL/2 (default), DL or 0, or treated as
  missing.
- **Above an upper limit** (`>x`): used as x and counted, since these values are lower bounds.
- **Text values** that are not numbers are counted and treated as missing. A decimal comma is accepted.

**Top-cut**: an optional cap per field is applied to the samples before compositing. The number of capped samples
and the accumulation removed are reported.

**Accumulation balance**: for each field, Σ grade × weight of the samples inside the runs is compared with the same
sum over the composites. The two are equal unless something was discarded (short residuals, low coverage); the
difference is reported in the panel and the dataset metadata.

**Quality control**:
- holes with overlapping samples are not composited and are listed;
- a composite length shorter than the median sample length gives a warning, because samples would be split.

**Provenance**:
- the table records the run, operation version, source and domain tables and all parameters;
- the table is read-only in the editor;
- editing its source or domain table, adding a hole or changing a collar adds the hole to `stale_holes` until the
  operation is run again;
- *Run again…* replaces the table and its layer in place (same layer id and style).

**Validation** (`tests/test_compositing.py`):
- **Hand-computed cases**: splitting, DL/2, missing versus zero for unsampled core, the coverage threshold, capping,
  and the mass weighting 3.2 versus the length weighting 3.0.
- **Residual rules** and the crossing of domain boundaries.
- **Random series**: 40 random sample series × 3 residual rules. The composites tile the sampled extent and the
  accumulation is conserved to 1e-10.
- **Synthetic drillholes**: 4 m composites inside `lithology.UNIT`, compared with an independent pandas
  implementation, with the overlap case reported. The tests also cover the read-only table, the stale flag, and
  replacement in place.

References:
- Sinclair, A.J., Blackwell, G.H. (2002). *Applied Mineral Inventory Estimation*, ch. 5. Cambridge University Press.
- Rossi, M.E., Deutsch, C.V. (2014). *Mineral Resource Estimation*, §2.5 and §4. Springer.

## Limitations

- Magnetic declination is not applied to survey azimuths; the azimuth reference is only recorded.
- **Compositing**:
  - the top-cut value is the user's choice (no automatic outlier or decile analysis);
  - composites are not recomputed automatically after edits (holes are flagged stale);
  - categorical fields other than the domain are not carried into composites.
- **Logs**:
  - only measured-depth logs can be imported;
  - logs are not resampled on import (they are stored at their own sampling);
  - LAS 3.0: wrapped files, and the `~Parameter`/`_Parameter` sections' use as zones, are not supported;
    text and date/time channels are skipped;
  - DLIS: only RP66 version 1 (version 2 files are refused); channels with more than 16 values per sample
    (images, waveforms) are skipped; encrypted records are skipped; DLIS export is not offered (logs are exported
    as LAS 2.0 plus the original file).
- **Editing**: bulk edits and reverting a hole are available (see *Editing after import*); a revert does not
  restore downhole logs.

## Sample data

`sample-data/synthetic_dh_*.csv` contains 8 SYNTHETIC holes. The collar elevation is sampled from the synthetic DEM, and dips use the negative-downward convention. Deliberate QC issues:
- SYN-DH-03 has a duplicate assay sample, producing two overlapping pairs;
- SYN-DH-05 has a lithology gap from 40 to 45 m.
