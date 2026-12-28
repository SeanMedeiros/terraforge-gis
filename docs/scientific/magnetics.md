# Magnetics: survey QC, gridding and potential-field operators

<!-- docs-header -->
[Documentation](../README.md) › [Scientific reference](README.md)

> Magnetic survey QC, gridding, wavenumber-domain operators, diurnal correction and levelling, heading and lag corrections, continuation between surfaces and IGRF-14.
<!-- /docs-header -->

<!-- toc -->
**Contents**

- [Data model and status](#data-model-and-status)
- [Line QC](#line-qc)
- [Gridding](#gridding)
- [Wavenumber-domain operators](#wavenumber-domain-operators)
- [Diurnal correction and tie-line levelling](#diurnal-correction-and-tie-line-levelling)
- [Heading and lag corrections](#heading-and-lag-corrections)
- [Drape-to-level continuation (equivalent sources)](#drape-to-level-continuation-equivalent-sources)
- [Level-to-drape continuation (equivalent sources)](#level-to-drape-continuation-equivalent-sources)
- [IGRF-14: main field and IGRF removal](#igrf-14-main-field-and-igrf-removal)
- [Limitations](#limitations)
- [References](#references)
<!-- /toc -->

Implementation:
- `backend/terraforge/geophysics/survey.py` (QC, gridding);
- `backend/terraforge/geophysics/mincurv.py` (minimum curvature);
- `backend/terraforge/geophysics/potential_field.py` (operators and analytic references);
- `backend/terraforge/processing/geophysics.py` (processing operations);
- `backend/terraforge/services/geophysics.py` (survey registration, QC runs, profiles).

Tests:
- `tests/test_potential_field.py`;
- `tests/test_geophysics_survey.py`;
- `tests/test_geophysics_api.py`.

Magnetics is the first, and so far only, implemented geophysical method. Gravity, resistivity/IP, EM, radiometrics
and seismic appear in the menu as **disabled, planned** items.

## Data model and status

A survey is a **point layer** (stations or line samples) in a **projected CRS** (metres). It is registered with
explicit metadata, stored in `datasets.metadata.geophysics`:

- method;
- measured channel, and whether it is a total field (TMI) or an anomaly;
- units;
- line field and fiducial/time field (along-line order);
- platform, sensor height, line spacing and direction, instrument, acquisition date;
- corrections already applied by the source (diurnal, levelling, IGRF removal);
- the geomagnetic field direction (I, D, F) **with its source**.

The field direction can be typed in (with its source) or **computed with IGRF-14** at the survey centre, date and
height (see [IGRF-14](#igrf-14-main-field-and-igrf-removal) below). Operators that need it (RTP, RTE) refuse to run
without it.

The dataset status (`raw | corrected | processed | interpreted`) is set at registration. Every grid produced is
`processed` and records the chain of operations. Raw values are never modified: QC produces flags only.

## Line QC

Each line is processed in fiducial order.

| Check | Rule |
|---|---|
| Missing | NaN or a declared dummy value (default −99999, −9999, ±1e30) |
| Range | Outside [min, max]. For a total field, 20 000–70 000 nT is applied by default and reported |
| Spike | Normalised fourth difference `d4 = (x[i−2] − 4x[i−1] + 6x[i] − 4x[i+1] + x[i+2]) / 16`, computed per continuous segment (never across gaps). A sample is a spike when its robust z-score `|d4 − median| / (1.4826·MAD) > k` (default 8), `|d4|` exceeds an optional absolute floor, **and** the five d4 values centred on it correlate (\|r\| ≥ 0.9) with the 1, −4, 6, −4, 1 signature of a single-sample spike |
| Coordinates | Non-finite positions; exactly repeated positions |
| Gaps | Along-line spacing > `gap_factor` × median spacing (default 3) |

The fourth difference removes any cubic trend along the line, so geology varying over several samples is ignored. The
signature test separates a one-sample glitch from a sharp but properly sampled anomaly.

On the synthetic survey (18 332 samples, a 0.08 nT noise floor and a strong dyke anomaly), the QC flags **exactly**
the three planted spikes, the dummy value and the 400 m gap, with no false positives. The API and E2E tests check
this.

The profile viewer shows the channel and its fourth difference along each line, with QC flags marked.

## Gridding

| Method | Description |
|---|---|
| `linear` | Piecewise-linear interpolation on the Delaunay triangulation (Qhull) |
| `cubic` | Clough–Tocher C¹ piecewise cubic on the same triangulation |
| `minimum_curvature` | Minimum curvature (Briggs 1974) with tension (Smith & Wessel 1990); see below |
| `ordinary_kriging` | Ordinary kriging with a moving neighbourhood, plus a kriging standard-deviation grid; see below |

- Grid nodes are cell centres, aligned to multiples of the cell size.
- Exactly repeated positions are averaged.
- There is no extrapolation outside the convex hull.
- An optional blanking distance sets NoData beyond a given distance from the nearest sample.
- QC-flagged records are excluded by default. This requires a QC run, and the number excluded and the QC run id are
  recorded.

Validation: lines 50 m apart sampled every 10 m over an analytic sphere anomaly of 78 nT amplitude, gridded at
25 m. The 99th percentile of the error is 0.28 % of the amplitude for `linear` and 0.02 % for `cubic`.

### Minimum curvature with tension

Code: `backend/terraforge/geophysics/mincurv.py`.

**Formulation.** The grid u minimises

    E(u) = (1 − T) Σ (u_xx² + 2 u_xy² + u_yy²) + T Σ (u_x² + u_y²)

with finite differences in grid units, subject to honouring the data.
- T = 0 is the minimum-curvature surface of Briggs (1974).
- 0 < T < 1 is the continuous-curvature spline in tension of Smith & Wessel (1990), who suggest T ≈ 0.25 for
  potential-field data and T ≈ 0.75 for topography.
- T = 1 is harmonic interpolation.

In the interior of the grid the stationarity condition is the finite-difference form of
(1 − T) ∇⁴u − T ∇²u = 0, as in those papers. At the grid edges the natural ("free plate") conditions of the energy
apply. These differ from the edge conditions of Briggs and of GMT `surface`, so results agree away from the edges.

**Data.**
- The samples falling in one interpolation square (the square between four nodes) are averaged, position and value.
  This is the usual "block mean" step.
- Each mean is an exact constraint on the bilinear interpolation of the four surrounding nodes. Samples in the outer
  half cell use the nearest square's interpolant, extrapolated; their positions are not moved.
- Averaging per square, rather than per cell centred on a node, is deliberate. With per-node cells, a flight line
  running halfway between two node rows put two nearly coincident means with different values in one square. The
  exact constraints then forced spurious steep gradients, with overshoots of several percent of the range.

**Solver.** Up to 250 000 nodes (for example 500 × 500), the equality-constrained least-squares problem is solved
directly, by sparse LU of the KKT system. The result depends on no iteration count or convergence threshold, and the
misfit at the constraints (about 10⁻¹² of the range) is recorded in the grid metadata.

From 250 000 to 1 000 000 nodes (1000 × 1000), the same KKT system is solved iteratively:
- MINRES on the augmented-Lagrangian form [[A + ρBᵀB, Bᵀ], [B, 0]] [u; λ] = [ρBᵀd; d], which has the same solution
  because Bu = d (ρ = 1000; A and B have entries of order one);
- preconditioned by the inverse of blockdiag(A + ρBᵀB, I/ρ), the first block applied approximately by one V-cycle of
  smoothed-aggregation algebraic multigrid (pyamg, MIT licence), with the planes 1, x, y, the null space of the
  energy, as near-null-space candidates and symmetric Gauss–Seidel smoothing (Golub & Greif 2003; Benzi, Golub &
  Liesen 2005; Vaněk, Mandel & Brezina 1996);
- stopped at a relative residual of 10⁻¹²; the run fails rather than returning a grid if MINRES does not converge or
  the misfit at the constraints exceeds 10⁻⁶ of the data range. The solver, iteration count and misfit are recorded in
  the grid metadata.

Agreement with the direct solution (tests, synthetic line surveys with a data gap): below 10⁻⁶ of the range on a
150 × 110 grid at tension 0, 0.25 and 1; 1.1 × 10⁻⁶ of the range on a 600 × 600 grid.

Measured cost (2 CPU cores, line surveys of 4-cell line spacing):

| Nodes | Direct: time, peak memory | Iterative: time, peak memory |
|---|---|---|
| 160 000 | 10–20 s, 1.1–1.5 GB | 45 s, 0.5 GB |
| 360 000 | 94 s, 4.6 GB | 3.6 min (1 395 iterations), 0.7 GB |
| 490 000 | 53 s, 3.6 GB (no gap); out of memory on 7 GB with the gap | 6 min (1 691 iterations), 0.8 GB |
| 1 000 000 | — | 8 min (1 024 iterations, no gap), 1.6 GB |

The direct solver's memory depends on the data layout, hence the lower switch-over point. The iterative solver's
time grows faster than the number of nodes (about n^1.6) and with data gaps, and its memory grows linearly (about
1.4 KB per node: 1.5 GB at 1.1 million nodes).

**Above 1 000 000 nodes: overlapping tiles** (up to 16 000 000 nodes, e.g. 4000 × 4000). To keep memory under 1 GB,
the grid is cut into tiles of 200 × 200 nodes, each extended by 48 nodes on every side that borders another tile:
- the block means are computed once for the whole grid; each tile is solved **exactly** (sparse LU) with the block means
  whose interpolation square lies inside its window;
- tiles are blended with weights that are 0 over the outer half of the overlap (the part of a tile solution least
  like the global one), then rise linearly to 1, reaching ½ at the core boundary, so the weights of neighbouring tiles
  add up to 1;
- a tile with too few data is solved again with twice, then four times the overlap; if it still has too few it is
  left empty and counted in a warning.

This is an **approximation** of the global solution, and it is reported as such. Per node, the largest difference
between the tiles that cover it is computed as a self-check; its maximum inside the gridded area is recorded in the
grid metadata (`tiling.max_tile_spread`), with a warning above 0.1 % of the data range.

Accuracy against the exact solution (synthetic line surveys, lines every 4 cells, tension 0.25):

| Case | Largest difference (fraction of the data range) | Tile spread | Time, memory |
|---|---|---|---|
| 1100 × 1000 nodes, 40 × 40-node gap, default tiles | 6 × 10⁻⁶ (99th percentile 10⁻⁸) | 4 × 10⁻⁶ | 125 s, 0.8 GB (exact iterative: 63 s, 1.5 GB) |
| 420 × 360 nodes, tiles 100 + 2 × 48, 100 × 80-node gap | 1.2 × 10⁻⁴ outside the gap, 2.5 × 10⁻³ in it | 1.3 × 10⁻² | — |
| same, overlap 32 | 1.1 × 10⁻³ outside the gap, 2.6 × 10⁻² in it | 1.3 × 10⁻¹ | — |

Differences concentrate in data gaps wider than the overlap, which are usually blanked. In the measured cases the tile
spread was 0.7 to 12 times the true largest difference: it shows where and roughly how much the tiles approximate,
but it is not a bound. Tile cost: about 4–5 s per tile (2 CPU cores), about 2 min per million nodes as measured
above; 16 million nodes (400 tiles) are estimated at 30–35 min from that per-tile time (not measured).

**Masking.** Minimum curvature fills the whole rectangle. The result is then masked like the Delaunay methods: to the
convex hull of the samples and, if given, to the blanking distance.

**Outliers.** The method honours every block mean exactly and propagates oscillations from a bad value over a wide area.
- Grid only after QC, with flagged records excluded (the default once QC has run).
- Validation warns, with the number of flagged records, when they would be included.

**Validation** (`backend/tests/test_mincurv.py`, synthetic data):
- **Affine data** are reproduced exactly at every node (error < 10⁻⁹). The plane has zero curvature energy, so it is
  the unique minimiser.
- **Thin-plate spline:** with T = 0 and data far from the edges, the grid converges to the thin-plate spline computed
  independently by SciPy (same energy on the infinite plane). The RMS difference falls from 0.33 % to 0.08 % of the
  data range when the cell size is halved: second order.
- **Line survey** (lines 200 m apart, 10 m sampling, 3 m position noise) over two Gaussian anomalies:
  - minimum curvature (T = 0): RMS error 0.036 % and maximum error 0.42 % of the range;
  - Clough–Tocher on the same data: 0.09 % and 1.1 %;
  - no overshoot beyond the data range.
- **Tension:** T = 1 exceeds the data range by less than 0.1 % of it.
- **Through the API, analytic dipole** (lines 200 m apart, source 500 m deep):
  - minimum curvature (T = 0.25): maximum error 3.1 % and RMS 0.13 % of the amplitude;
  - Clough–Tocher on the same data: 3.0 % and 0.11 %;
  - with lines this far apart, across-line sampling limits every method.

- **Tiles above the exact-solver limit** (`test_mincurv.py`, limit lowered for the test): planes reproduced exactly
  (T = 0); against the exact solution with a 30 × 25-node gap, below 2 × 10⁻³ of the range outside the gap and
  10⁻² inside it, with the tile spread within a factor 30 of the true difference; a tile inside a large gap is solved
  with a wider window instead of being left empty. Through the API: the tiling and the spread are recorded and the
  grid agrees with the exact one to 10⁻³ of the amplitude.

### Ordinary kriging

Code: `backend/terraforge/geophysics/krige2d.py`.

**System.** For each node x₀ and its neighbours x₁…xₙ (unknown, locally constant mean):

    [C 1; 1ᵀ 0] [λ; μ] = [c₀; 1],   estimate Σλᵢzᵢ,   variance σ² = C(0) − λᵀc₀ − μ

(Journel & Huijbregts 1978, ch. V; Isaaks & Srivastava 1989, ch. 12). C(h) = C(0) − γ(h), with the variogram models of
the drillhole variography module (spherical, exponential, Gaussian; nugget; anisotropy by the azimuth of the major
axis and the ranges along and across it). Nodes are solved in batches with LAPACK; nodes with fewer neighbours than
requested get decoupled dummy rows with weight 0, so each batch has one system size.

**Output.** Two grids: the estimate and the **kriging standard deviation** σ (same units; log10 units with the
log10 transform). Both are masked to the convex hull and the blanking distance. The model, its source (entered or
fitted), the fit and the neighbourhood are recorded in the grid metadata.

**Data and neighbourhood.**
- Samples are averaged per grid square first (as for minimum curvature). This bounds the number of samples on dense
  lines and avoids coincident samples, which would make the system singular without a nugget.
- The `neighbours` nearest samples (default 24) by anisotropic distance, optionally within a search radius.
- **Quadrant search** (default on): at most a quarter of the neighbours per quadrant of the anisotropy axes, so that a
  node next to a line also takes samples from the next line. When a quadrant is short of samples, the candidate pool
  grows (×4, up to 4096) for that node only.

**Variogram.** Entered by hand (type, nugget, sill, ranges, azimuth) or fitted: the panel's *Fit variogram* shows the
omnidirectional experimental variogram (block means, at most 20 000 in a reproducible random subset) with the
spherical, exponential and Gaussian fits (weighted least squares, weights = pairs), and *Use* copies a fit into the
form. Without a model the operation fits one itself and keeps the type with the smallest weighted residual. The lag
defaults to the **cell size**: kriging uses neighbours within a few line spacings, so the variogram must be right at
short distances. On the dipole survey below, a lag spread over the whole survey (1/60 of its side) put 80 % of the sill
in the nugget and roughly tripled the error at the anomaly (17 % against 5 % of the amplitude).

**Numerical safeguards.**
- A node whose weights add up, in absolute value, to more than 10 is numerically unstable: it is left empty and
  counted in a warning. On the dipole survey a Gaussian model without nugget gave a median sum of 8 400 and errors of
  4 600 nT; stable models give 1.1–1.9.
- A fitted Gaussian model gets a nugget of at least 10⁻⁴ of the sill (with a note): that removed the instability
  (largest sum 2.8) on the same survey. A Gaussian model entered without nugget triggers a validation warning.

**Validation** (`backend/tests/test_krige2d.py`, synthetic data):
- equals an independent formulation (generalised-least-squares mean plus simple kriging of the residuals, with the
  variance term of the estimated mean) to 10⁻⁹, isotropic and anisotropic, nested structures;
- equals the node-by-node kriging of `terraforge.geology.kriging` with the same neighbours to 10⁻⁹;
- nodes with fewer neighbours within the search radius equal kriging with only those neighbours;
- exact at the data without nugget (variance 0);
- **calibration** on 12 Gaussian random fields simulated with the model (Cholesky): standardised errors at withheld
  points have mean within ±0.1, mean square within 0.85–1.15, and 92–98 % fall within ±1.96 σ;
- the fit recovers a simulated spherical model (range within 20 %, sill within 25 %, mean of 4 fields);
- through the API, analytic dipole (lines 200 m apart, source 500 m deep): maximum error below 6 % and RMS below
  0.4 % of the amplitude (measured 5.1 % and 0.25 %; minimum curvature 3.1 % and 0.13 %); σ smaller 25 m from a line
  than 75 m from it.

**Limitations.**
- No drift model: the mean is constant within each neighbourhood. Regional trends are handled only locally.
- σ measures the data configuration under the chosen variogram, not whether the variogram is right.
- A fitted variogram is omnidirectional (isotropic); anisotropy is entered by hand.
- With the log10 transform the back-transformed estimate is 10^(kriged log10), a median-type estimate (lower than
  the mean), and σ is in log10 units.
- On line surveys with lines far apart, a stationary model does not sharpen anomalies between lines as minimum
  curvature does (dipole above: 5.1 % against 3.1 % maximum error).

## Wavenumber-domain operators

Conventions:
- x = east, y = north, **z positive down** for derivatives; continuation heights positive up;
- I positive below the horizontal; D clockwise from north;
- the unit vector in (east, north, down) is (cos I sin D, cos I cos D, sin I).

Grid preparation:
1. Fill NaN cells with the nearest valid value. This is for the transform only; the cells are NaN again in the output.
2. Remove a least-squares plane. For phase transformations (RTP/RTE) only the mean is removed.
3. Pad by even reflection (default 25 % on each side, at least 16 cells), to an FFT-friendly size.
4. Apply a cosine taper over the pad.

| Operation | Filter | Output units |
|---|---|---|
| `potential.upward_continuation` | exp(−\|k\| h) | input |
| `potential.downward_continuation` | exp(+\|k\| h) × cosine low-pass (1 → 0 between 1.5 λc and λc); the maximum gain is reported | input |
| `potential.vertical_derivative` | \|k\|ⁿ, n = 1–3 | input/mⁿ |
| `potential.horizontal_derivative` | i kx, i ky, or total horizontal gradient | input/m |
| `magnetics.analytic_signal` | √(Tx² + Ty² + Tz²) | input/m |
| `magnetics.reduction_to_pole` | Θ′f Θ′m / (Θf Θm), with Θ = n + i(l kx + m ky)/\|k\| (Blakely 1995, eq. 12.31); target (90°, 0°) | input |
| `magnetics.reduction_to_equator` | same, target (0°, D) | input |
| `potential.regional_residual` | polynomial surface (order 0–3) or upward-continued field; outputs the residual or the regional | input |

A known remanent magnetisation direction can be given to RTP/RTE; the default is induced magnetisation.

RTP reports its maximum filter amplitude. It warns when |I| < 20°, because the filter becomes unstable for wavenumbers
perpendicular to the declination. No amplitude-corrected RTP is applied.

### Validation against analytic fields

The reference is a uniformly magnetised sphere, which outside the body is exactly a point dipole:
B = μ₀/4π · (3(m·r̂)r̂ − m)/r³, ΔT = B·F̂. The sphere has a 300 m radius, k = 0.05, F = 23 000 nT and sits 600 m
deep, with I = −35° and D = −22°. The grid is 256 × 256 at 50 m. Comparisons use the central half of the grid
(normalised RMS error):

| Operator | Reference | Error | Test tolerance |
|---|---|---|---|
| Upward continuation 200 m | analytic field at +200 m | 0.07 % | 1 % |
| Downward continuation 200 m (λc = 200 m) | analytic field at 0 m from data at +200 m | 0.03 % (max gain 100×) | 3 % |
| 1st vertical derivative | analytic central difference | 0.05 % | 2 % |
| 2nd vertical derivative | analytic second difference | — | 5 % |
| dT/dx, dT/dy | analytic central differences (north-positive despite south-going rows) | — | 2 % |
| Analytic signal | from analytic derivatives | — | 2 % |
| RTP (induced) | analytic field with I = 90° | 0.18 % | 2 % |
| RTE | analytic field with I = 0°, same D | — | 2 % |
| RTP with known remanence (20°/150°) | analytic vertical field | — | 2 % |

Further checks:
- RTP at I = 5° reports a filter amplitude above 100.
- An exact plane T = 2E + 3N gives horizontal derivatives of exactly 2 and 3.
- A NoData hole stays NoData.
- A linear regional is preserved by upward continuation (< 0.5 nT).

End to end through the API: analytic lines → cubic grid (≤ 1 % of the amplitude) → RTP (< 3 % RMS) and upward
continuation (< 1 %) against analytic grids.

## Diurnal correction and tie-line levelling

Code:
- `backend/terraforge/geophysics/levelling.py` (pure functions);
- `backend/terraforge/processing/levelling.py` (the operations `magnetics.diurnal` and `geophysics.tie_line_levelling`).

Both operations write a **new survey layer**; the input is never changed. The new layer:
- holds every original field, the correction and the corrected channel (`<channel>_DC`, `<channel>_LEV`);
- is registered with the corrected channel and status `corrected`;
- lists the corrections applied so far (`corrections` in the metadata);
- carries over the QC flags of the input, for every channel. Records flagged as dummies, spikes or out of range stay
  flagged, and are left blank in the corrected channel.

### Diurnal correction (`magnetics.diurnal`)

    corrected(t) = observed(t) − k · (base(t − Δt) − datum)

with Δt = `base_time_shift` (default 0) and k = `base_scale` (default 1).

- **Base values** come from one of two places:
  - a base-station record: a layer with a time field and a value field, usually a CSV imported as an **attribute
    table**, without coordinates;
  - a survey column already holding the base value interpolated onto the records, as many contractors deliver it.
- **Interpolation:** the base record is interpolated linearly in time. Survey records outside the record, or inside a
  gap longer than `max_base_gap`, are **left blank**; nothing is extrapolated.
- **Base-record filtering** (optional, base-station record only), applied before the interpolation:
  - *despiking* (Hampel filter): a reading is removed when it differs from the median of the readings within
    ±`base_despike_window`/2 by more than `base_despike_k` (default 4) robust standard deviations (1.4826 × median
    absolute deviation); the correction then interpolates across it;
  - *low-pass*: running mean of the remaining readings within ±`base_lowpass_window`/2 (irregular sampling allowed;
    one-sided windows at the ends of the record).
  - The number and times of the spikes removed and the largest change made to a reading are recorded.
  - Validation (synthetic 1 Hz record over 4 h, 0.3 nT noise, 25–40 spikes of 20–60 nT): every spike found and no
    other reading; noise reduced by √31 with a 31 s window while a 900 s variation is kept within 0.3 nT; a survey
    corrected with the raw record is off by more than 15 nT at the spikes, with the filtered record by less than 0.5 nT.
  - The low-pass also smooths short-period variations that the survey did record: keep the window short compared with
    the variations to remove.
- **Distant base station** (base-station record only): the survey may see a variation later or earlier than the base,
  and with a different amplitude.
  - `base_time_shift` Δt is how much later the survey sees a variation than the base records it, in the time unit of
    the record (seconds for date-times and HH:MM:SS); negative when the survey sees it first. The base is read at
    t − Δt, after any filtering; survey records falling outside the shifted record are left blank.
  - `base_scale` k is the amplitude ratio survey / base, applied to the variation about the datum.
  - Both are **supplied by the user** (e.g. from a second base station in the survey area, or from the survey
    contract) and recorded in the correction metadata; validation warns that they were not estimated from the data.
  - One constant shift and one ratio cannot represent differences that depend on the period or the source of the
    variation: daily (Sq) variations follow local time, so their phase shifts with longitude (about 4 min per degree),
    while storm-time variations arrive almost simultaneously everywhere. Apply a shift only when one kind dominates.
  - Validation (synthetic: survey sees a two-period variation 420 s later at 0.8 × the amplitude): without the shift
    the corrected field is off by more than 5 nT; with Δt = 420 s and k = 0.8 the error is below 10⁻³ nT.
- **Datum:** the mean or median of the base record over the survey period, or a given value (for example a regional
  base level). The correction removes the time variation without moving the survey level arbitrarily. The datum, the
  diurnal range, the base span and the counts are recorded.
- **Times:** numbers (same unit on both sides), ISO 8601 date-times, or HH:MM:SS. Both series must use the same kind;
  otherwise the operation stops instead of guessing an offset or a time zone. The registered order field may also hold
  date-times or HH:MM:SS.

### Tie-line levelling (`geophysics.tie_line_levelling`)

1. **Lines.** Records are grouped by the line field and ordered by the order field. QC-flagged records are left out.
   Tie lines are those within `direction_tolerance` of perpendicular to the traverse direction (the registered one, or
   that of the longest line), unless listed explicitly.
2. **Crossings.**
   - Every traverse line is intersected with every tie line, segment by segment, and the channel is interpolated
     linearly along both lines at the crossing.
   - A crossing is discarded if either line has no sample within `max_gap` of it (default 5 × the median sample
     spacing).
   - A wandering track can cross another line several times within a few metres; those crossings are merged into one.
3. **Adjustment.** A single robust least-squares solution (Huber weights, threshold 1.5 × the robust spread,
   iteratively reweighted) estimates:
   - one constant per line, tie lines included;
   - with `method = dc_trend`, one slope in along-line distance per traverse line that has at least
     `min_trend_crossings` crossings.

   Estimating constants and slopes together matters. Fitted one after the other, the constants absorb part of the
   traverse-line drift into the tie lines; in tests this left 0.8 nT of error where the joint fit recovers the field
   exactly.
4. **Gauge** (what levelling cannot know):
   - Adding the same constant to every line changes no crossing difference. So in each connected part of the network
     the tie-line corrections sum to zero.
   - With slopes, a linear gradient along the traverse direction is also invisible. Added to the tie lines (as
     constants depending on their position) and to the traverse lines (as slopes), it changes no crossing difference,
     **whatever the flight directions**. So the tie-line corrections are also given no gradient along the traverse
     direction.
   - The levelled survey therefore keeps the **level and the along-line regional gradient of the tie lines**. Any
     error in that gradient (for example tie lines with offsets that grow across the survey) stays in the result and
     cannot be detected from the crossings.
5. **Outputs:**
   - the levelled survey, with `level_corr` and `<channel>_LEV`;
   - a point layer of the crossings with the misfits before and after;
   - in the metadata: statistics (RMS, max, 95th percentile) before and after, the corrections per line (constant,
     slope in units/km), lines without crossings (left uncorrected) and traverse lines that got a constant only
     (too few crossings).

### Validation

`backend/tests/test_levelling.py` uses synthetic surveys:
- 26 traverse lines, 6 tie lines extending past the outer traverse lines, alternating flight directions;
- smooth flight-path deviations of up to 12 m;
- per-line offsets of about 8 nT (traverse) and 2 nT (ties), traverse-line drifts of about 2 nT/km, and a two-period
  diurnal of 15 + 5 nT.

Results:
- **Diurnal:** removed exactly up to the datum (residual 1.6 × 10⁻⁵ nT). Records outside the base record or in its
  gaps are blank.
- **Crossing geometry:** an analytic crossing gives the position and values exactly.
- **Constant model:** offsets are recovered to < 0.001 nT, up to the common level.
- **Constant and drift, joint:**
  - the field is recovered to < 0.005 nT, up to a constant and a gradient along the lines;
  - that gradient equals the gradient of the tie lines' true offsets (to 2 × 10⁻⁶ nT/m), as the gauge predicts;
  - a constant per line alone leaves several nT.
- **Robustness:** a 500 nT error at one crossing leaves the robust solution within 0.01 nT; ordinary least squares
  is pulled off.
- **Short lines:** a traverse line with a single crossing is reported as "constant only".
- **Through the API** (and in the browser test, on `sample-data/synthetic_mag_levelling_utm23s.csv`): the chain QC →
  diurnal (base record imported as an attribute table) → levelling → minimum-curvature grid. In the browser test the
  crossing RMS falls from 7.97 nT to 0.021 nT, and the result matches the known field to the noise (0.02 nT) after
  removing a constant and the tie lines' gradient.

**Not implemented:**
- levelling by line-to-line correlation (without tie lines);
- estimating the base–survey time shift or amplitude ratio from the data (they are user-supplied constants).

Heading and lag corrections and the drape to a level surface are separate operations (below).

### Micro-levelling (`geophysics.micro_level`)

Residual line-to-line level differences that survive tie-line levelling show in the grid as corrugations: stripes
parallel to the lines, short across them and long along them. The operation estimates them from the grid itself
(Minty 1991), with two directional Butterworth filters applied together in the wavenumber domain:

E(k) = Z(k) · HP(k_across; λ_across) · LP(k_along; λ_along), with HP = r²ⁿ/(1 + r²ⁿ), LP = 1/(1 + r²ⁿ), r = k/k_c,
k_c = 2π/λ.

- **λ_across** (default 4 × line spacing): what varies faster than this from line to line is a candidate for noise.
- **λ_along** (default 20 × line spacing): the noise must vary more slowly than this along a line.
- **Order n** (default 6) controls how sharp the cut-offs are.
- **max_correction** clips the estimate (recommended): a real anomaly elongated along the lines is then not removed
  wholesale.
- The line direction and spacing default to the survey registration carried by the grid
  (`line_direction_deg`, `line_spacing_m`).
- Padding, tapering and plane removal are those of the other wavenumber operators; the plane carries no corrugation.

Outputs: the micro-levelled grid and the **correction grid** (what was subtracted), both with the parameters and
statistics (RMS and largest correction, cells clipped) in the processing chain. The grid cell must be at most half
the line spacing (refused otherwise) and should be at most a quarter (warning).

**Validation** (`backend/tests/test_microlevel.py`, synthetic):
- per-line offsets and slow drifts, gridded as interpolation between lines would, are reduced by more than 75 % in
  the corrugation band (across-line wavelengths below 4 line spacings) for lines at 0°, 30°, 90° and 135°, in the
  interior of the grid. Within about 15 % of the edges the padding of the FFT degrades the result for oblique lines;
- the row-to-row differences of a micro-levelled grid with E-W lines fall back to within 2 % of those of the geology
  alone;
- applying it with the wrong line direction does at least 3 times less;
- on a smooth field without noise the correction is below 0.2 % of the field's range;
- through the API, a line survey of an analytic dipole with random line levels (0–3 nT offsets and drifts),
  gridded by Clough–Tocher, loses more than 70 % of its corrugation-band error.

**Limitations.** The method cannot tell line noise from geology with the same signature (Minty 1991):
- an anomaly elongated parallel to the lines, narrower than λ_across, is taken for noise (a test shows a 20 nT
  ridge about 150 m wide parallel to 200 m lines loses about 45 % of its peak without max_correction);
- compact anomalies from sources shallower than about two line spacings leak into the correction (for a dipole 400 m
  deep under 200 m lines, about 0.3 % of its range on average and 4 % at most). Inspect the correction grid: geology
  in it means the filter is too aggressive;
- level differences over many line spacings are not removed: they belong to tie-line levelling.

**Back onto the line data** (`geophysics.micro_level_lines`). The correction grid is interpolated bilinearly at every
survey record and subtracted: `<channel>_ML = <channel> − ML_CORR`. A new survey layer keeps both columns, the QC flags
(flagged records left blank) and a record of the correction grid and statistics. Records outside the grid or next to
its NoData cells are left blank, never extrapolated. Only a correction grid written by Micro-levelling is accepted, and
units must match. In the API test above, the spread of line-to-line differences of the per-line mean error drops from
3.8 to 1.4 nT (−63 %); the rest varies over more than 4 line spacings and is, by design, left alone. Keep the
tie-line-levelled channel for quantitative work (inversion, modelling): micro-levelling also alters true field
variations (Minty 1991), so its output is best used for imaging.

## Heading and lag corrections

Code: `backend/terraforge/geophysics/lagheading.py` (pure functions) and `backend/terraforge/processing/lagheading.py`.
Both write a new survey layer (input unchanged, QC flags carried over, flagged records blank). They belong before
tie-line levelling: heading error and lag both make lines flown in opposite directions disagree, which levelling would
otherwise absorb into line constants (heading) or cannot fix (lag).

### Heading correction (`magnetics.heading_correction`)
The heading error of an installation is measured with a **cloverleaf test**: the aircraft crosses the same point on
several headings (usually N, E, S, W), and the differences from their mean give the offset of each heading (Reeves
2005; Luyendyk 1997). The operation takes those headings and offsets, gives each line the offset of its **direction of
travel** (azimuth from its first to its last sample, in fiducial order), interpolated linearly and circularly between
the test headings, and subtracts it: `<channel>_HC = <channel> − HEADING_CORR`. `HEADING_DEG` and `HEADING_CORR` are
written per record and the heading and offset of every line are recorded.
- Headings are grid azimuths of the layer CRS (they differ from true north by the meridian convergence, usually under
  a few degrees; the heading error varies slowly with heading).
- One heading per line: curved lines and turns are not resolved. The error is assumed constant in time.

### Lag correction (`geophysics.lag_correction`)
The reading stored with a position was measured elsewhere: the sensor is towed behind (or mounted ahead of) the
positioning antenna, and the system delays the reading. With lag *L* > 0 (sensor behind, or reading late), the value
belonging to the point at along-track distance *s* is the one recorded at *s* + *L*:
`<channel>_LAG(s) = <channel>(s + L)`, interpolated linearly along the track in the direction of travel. Values move,
positions do not. The last *L* metres of each line (the first, for a negative lag) are left blank. The lag can also be
given as a whole number of samples (fiducials).
- **Validation (synthetic):** a 30 m lag on lines flown east and west over a Gaussian body makes opposite lines
  disagree by more than 15 nT; after correction they agree to 10⁻⁹ nT and match the true field. With a 25 m lag on
  10 m sampling, the remaining error (0.044 nT) equals the linear-interpolation bound h²/8·|f″| for that anomaly.
  Combined with a +4/−2 nT heading error, the API test recovers the true field to 0.05 nT.
- The lag is not estimated: take it from the installation geometry and the system delay, or from a test line flown in
  both directions (the lag that best aligns the two profiles). A speed-dependent time lag is approximated by one
  distance.

## Drape-to-level continuation (equivalent sources)

Code: `backend/terraforge/geophysics/eqsource.py`, operation `geophysics.drape_to_level` (magnetic and gravity
surveys). The wavenumber-domain operators assume a flat observation surface; a survey flown at constant clearance
over rugged terrain (draped) is first brought to a level surface.

- **Method:** the observations are averaged in blocks (default: the output cell size); one point source (kernel 1/r)
  is placed under each block at a constant depth (default 3 × block size), and the source strengths are fitted to
  the observations minus their mean by damped least squares (LSQR; relative damping, default 10⁻³ of the RMS column
  norm). The layer is then evaluated on a grid at the level height and masked to the data (convex hull, optional
  blanking distance). This is Dampney's (1969) equivalent-source technique with Cordell's (1992) sources under the
  observations; Hansen & Miyazaki (1984) discuss continuation between arbitrary surfaces.
- **Validity:** the field must be harmonic above the sources: gravity anomalies, and total-field anomalies small
  compared with the main field (the TMI anomaly is then a directional derivative of a potential).
- **Inputs:** a sensor-height field in the same vertical datum as the level (GPS altitude, or terrain height plus
  clearance). The level must lie above the sources; the share of observations above the level (downward
  continuation there) is reported. At most 12 000 sources (dense kernel in single precision, 576 MB): larger surveys
  use larger blocks automatically.
- **Validation (synthetic):** induced dipoles under terrain with 344 m relief, observations 80 m above it (heights
  58–402 m), 4000 blocks of 50 m, sources 150 m deep: continued to a level at 450 m, the grid matches the analytic
  field to 1 % of its range (in the operation test too), while the draped values differ from it by more than the
  range itself. Flat data continued from 100 to 300 m match the analytic field to 1 %.
- **Limits:** results within about one source depth of the survey edge are less reliable; depth and damping trade fit
  against smoothness (the fit RMS is reported and a warning is given above 2 % of the data range).

## Level-to-drape continuation (equivalent sources)

Operation `geophysics.level_to_drape` (magnetic and gravity grids): the reverse direction. A grid observed on a level
surface is continued to a drape surface, the terrain model + a clearance at every node. Typical uses: comparing or
merging a level survey with a draped one, or predicting what a draped survey would measure.

- **Method:** the grid nodes are averaged in blocks (default: the grid cell, enlarged to stay within 12 000 sources);
  one 1/r point source sits under each block at a constant depth below the level (default 3 × block size), fitted as
  for drape-to-level. The layer is evaluated at each node's drape height. The terrain model is resampled bilinearly to
  the grid nodes, and reprojected if its CRS differs. Nodes outside the terrain model are left blank.
- **Level height:** given, or taken from the grid's metadata when the grid comes from a drape-to-level run.
- **Downward continuation:** where the drape is below the level, the field is continued downward, which amplifies
  short wavelengths and noise. The sources must stay below the lowest drape point by at least a quarter of their
  depth; otherwise the operation stops and states the depth needed. The share of nodes below the level and the
  largest downward distance are reported and recorded.
- **The drape surface is the terrain + clearance exactly.** An aircraft cannot follow steep terrain: to imitate a
  flown drape, supply a smoothed terrain model.
- **Validation (synthetic):** the same induced dipoles; level grids of 50 m cells, 2000 blocks of 100 m; drape
  160 m above terrain with 344 m relief (heights 138–482 m).
  - From a level at 450 m (97 % of the nodes below it, down by up to 312 m; sources 420 m deep): maximum error 0.9 %
    of the field's range, RMS 0.09 %. The level grid itself differs from the draped field by 39 % of the range.
  - From a level at 120 m (all upward; sources 300 m deep): maximum error 0.6 %, RMS 0.09 %.
  - The operation test (GeoTIFF grid and a 25 m terrain model on an offset grid, both imported) gives a maximum error
    below 1.5 %, and the operation refuses sources too shallow for the lowest drape point.

## IGRF-14: main field and IGRF removal

`terraforge/geophysics/igrf.py` synthesises the International Geomagnetic Reference Field, 14th generation, from the
IAGA coefficient file shipped unmodified in `terraforge/geophysics/data/igrf14coeffs.txt` (CC BY 4.0; source, MD5 and
citation in `data/README.md` and `THIRD_PARTY_NOTICES.md`).

**Model.** V = a Σₙ Σₘ (a/r)ⁿ⁺¹ [gₙᵐ(t) cos mφ + hₙᵐ(t) sin mφ] Pₙᵐ(cos θ), with a = 6371.2 km (the model's reference
radius, not the mean Earth radius), Schmidt semi-normalised Legendre functions, B = −∇V, degree 13 from 2000.0
(degree 10 before 1995.0).

**Time.** Linear interpolation between the 5-year models from 1900.0 to 2025.0; after 2025.0, the 2025.0 model plus
the predictive secular variation × (t − 2025.0). Defined from 1900.0 to 2035.0; dates after 2030.0 are computed with a
warning (the model is intended for use up to 2030.0). Models 1945.0–2020.0 are definitive (DGRF); results report
whether the model used was definitive.

**Coordinates.** Geodetic latitude/longitude and height **above the WGS84 ellipsoid**, converted to geocentric
spherical coordinates exactly as in the IAGA reference program (a² = 40680631.6 km², b² = 40408296.0 km²); X (north),
Y (east), Z (down) are rotated back to the geodetic frame. D = atan2(Y, X), I = atan2(Z, H).

**Validation** (`backend/tests/test_igrf.py`):
- against the IAGA/BGS reference Fortran program `igrf14.f` (subroutine `IGRF14SYN`, compiled with gfortran and called
  by a small driver printing full precision) at 81 points spread over 1900–2030, all latitudes including both poles,
  geodetic and geocentric input, heights −1 to 600 km: X, Y, Z, F within 0.006 nT, secular variation within
  0.0005 nT/yr. The residual comes from single-precision constants in the Fortran program (6371.2, 0.017453292 and
  the ellipsoid constants are REAL literals there); it is far below the model's accuracy;
- against the reference program's interactive output (D, I to the arc-minute; H, X, Y, Z, F and their rates to the nT);
- the secular variation equals the numerical time derivative of the main field; the field is continuous at the model
  epochs and at the poles; H, F, D, I are consistent with X, Y, Z;
- through the API: a synthetic survey built as IGRF + a known anomaly returns the anomaly to the 0.001 nT output
  rounding, with per-record date-times and ellipsoidal heights.

### Computing the field direction (survey registration)

In the registration form, *Geomagnetic field direction known* ▸ **Compute with IGRF-14**: date (decimal year or ISO
date; prefilled from the acquisition date when it is a single date), latitude/longitude (prefilled with the centre
of the layer extent) and height above the ellipsoid (never prefilled). I, D and F are filled in and attributed to
"IGRF-14 (computed by TerraForge)" with the date and position used; typing over a computed value removes that
attribution. `POST /api/geomag/igrf` returns the elements and their secular variation at one point.

### IGRF removal (`magnetics.igrf_anomaly`)

anomaly = TMI − F_IGRF(position, height, date) at every record.

- **Date**: one date for the survey (default: the registered acquisition date when it is a single date) or a column of
  ISO dates/date-times or decimal years. A time of day alone carries no date and is refused.
- **Height** above the ellipsoid: a constant (required: no default) or a column, e.g. GNSS heights.
- Positions are transformed from the layer CRS to WGS84 latitude/longitude.
- Output: a new survey layer with `IGRF_F`, `IGRF_I`, `IGRF_D` and `<channel>_IGRF`, registered as an **anomaly** with
  the IGRF field direction at the survey centre (mean position, height and date) for RTP/RTE. QC flags are carried
  over and flagged records are left blank. The record in `corrections` keeps the dates, heights, date range, whether
  the model is definitive, and the ranges of F, I and D over the survey.
- Only surveys registered as a total field are accepted. A warning is raised if the registration says the source
  already removed the IGRF.

Accuracy: the IGRF describes the core field only, to degree 13. Its uncertainty (of order 10 nT for recent definitive
models, more for older and predictive epochs) is a near-constant offset or very long-wavelength trend over a survey,
not a source of local anomalies. Entering heights above sea level instead of above the ellipsoid shifts F by about
0.03 nT per metre of geoid undulation (up to about 3 nT).

## Limitations

- The operators assume data on a **flat, horizontal observation surface**. Draped surveys, such as the synthetic one
  at 100 m above a smoothed DEM, violate this slightly: bring them to a level first (drape-to-level, above). Level-to-drape continuation takes
  a level grid back to a drape surface.
- Edge effects remain within about one source depth of the data edges and of NoData holes. Padding and tapering
  reduce them but do not remove them.
- Diurnal, heading and lag corrections, tie-line levelling, micro-levelling and IGRF removal are implemented (see
  above). Drape-to-level and level-to-drape continuation and base-record filtering are implemented. Record in the survey registration what the
  source already applied.
- RTP assumes induced magnetisation unless a remanent direction is known. It is unstable at low magnetic latitudes.
- Regional–residual separation is not unique.

## References

- Minty, B.R.S. (1991). Simple micro-levelling for aeromagnetic data. *Exploration Geophysics* 22(4), 591–592.
  https://doi.org/10.1071/EG991591

- Beggan, C.D. et al. (2026). International geomagnetic reference field: the fourteenth generation. *Earth, Planets
  and Space* 78, 127. https://doi.org/10.1186/s40623-025-02360-0
- IAGA Division V, Working Group V-MOD (2024). IGRF-14 coefficients [data set], Zenodo.
  https://doi.org/10.5281/zenodo.14012302 (CC BY 4.0)
- Winch, D.E. et al. (2005). Geomagnetism and Schmidt quasi-normalization. *Geophysical Journal International*
  160(2), 487–504.

- Luyendyk, A.P.J. (1997). Processing of airborne magnetic data. *AGSO Journal of Australian Geology & Geophysics* 17(2), 31–38.
- Huang, H. (2008). Airborne geophysical data leveling based on line-to-line correlations. *Geophysics* 73(3), F83–F89.
- Huber, P.J. (1964). Robust estimation of a location parameter. *Annals of Mathematical Statistics* 35(1), 73–101.

- Briggs, I.C. (1974). Machine contouring using minimum curvature. *Geophysics* 39(1), 39–48.
- Smith, W.H.F., Wessel, P. (1990). Gridding with continuous curvature splines in tension. *Geophysics* 55(3), 293–305.
- Journel, A.G., Huijbregts, C.J. (1978). *Mining Geostatistics*. Academic Press.
- Isaaks, E.H., Srivastava, R.M. (1989). *An Introduction to Applied Geostatistics*. Oxford University Press.
- Deutsch, C.V., Journel, A.G. (1998). *GSLIB: Geostatistical Software Library and User's Guide*, 2nd ed. Oxford
  University Press.

- Blakely, R.J. (1995). *Potential Theory in Gravity and Magnetic Applications*. Cambridge University Press, ch. 12.
- Baranov, V. (1957). A new method for interpretation of aeromagnetic maps: pseudo-gravimetric anomalies.
  *Geophysics* 22(2), 359–383.
- Roest, W.R., Verhoef, J., Pilkington, M. (1992). Magnetic interpretation using the 3-D analytic signal.
  *Geophysics* 57(1), 116–125.
- MacLeod, I.N., Jones, K., Dai, T.F. (1993). 3-D analytic signal in the interpretation of total magnetic field data
  at low magnetic latitudes. *Exploration Geophysics* 24, 679–688.
- Reeves, C. (2005). *Aeromagnetic Surveys: Principles, Practice & Interpretation*. Geosoft.
- Barber, C.B., Dobkin, D.P., Huhdanpaa, H. (1996). The Quickhull algorithm for convex hulls. *ACM TOMS* 22(4).
