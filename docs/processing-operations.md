# Processing operations

<!-- docs-header -->
[Documentation](README.md) › Reference

> All 59 operations of the processing toolbox, with their inputs, parameters, outputs, references and limitations. Generated from the processing registry by `python scripts/docs.py operations`; a test keeps it in step with the code.
<!-- /docs-header -->

<!-- toc -->
**Contents**

- [Drillholes](#drillholes)
- [Geology / 3-D modelling](#geology--3-d-modelling)
- [Geophysics](#geophysics)
- [Geophysics / Electromagnetics](#geophysics--electromagnetics)
- [Geophysics / Gravity](#geophysics--gravity)
- [Geophysics / Levelling](#geophysics--levelling)
- [Geophysics / Magnetics](#geophysics--magnetics)
- [Geophysics / Potential fields](#geophysics--potential-fields)
- [Geophysics / Radiometrics](#geophysics--radiometrics)
- [Geophysics / Resistivity-IP](#geophysics--resistivity-ip)
- [Geophysics / Resistivity–IP](#geophysics--resistivityip)
- [Geophysics / Seismic](#geophysics--seismic)
- [Geostatistics](#geostatistics)
- [Point clouds](#point-clouds)
- [Raster / Analysis](#raster--analysis)
- [Raster / CRS](#raster--crs)
- [Raster / Terrain](#raster--terrain)
- [Vector / CRS](#vector--crs)
<!-- /toc -->

Every run is asynchronous and recorded in the processing history with its parameters, the operation and software
versions, its inputs and outputs, and any warning. Parameters are validated before a run; the same descriptions are
shown in the toolbox and returned by `GET /api/processing/operations`.

## Drillholes

### Downhole compositing

`borehole.composite` · version 1.0 · output: vector

Composites sample intervals (assays) to fixed length or per domain, length- or mass-weighted, with detection-limit handling, top-cutting, coverage threshold and an accumulation balance.

Method and validation: [drillholes](scientific/drillholes.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `boreholes` | boreholes | yes | Borehole dataset |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `table` | string | *required* | Sample (assay) interval table |
| `output_table` | string | *required* | Name of the new derived interval table |
| `fields` | list of FieldIn | *required* | Fields to composite, each with an optional top-cut |
| `method` | `length` \| `domain` | `"length"` | length: fixed-length composites; domain: one composite per domain run |
| `length` | number | `2.0` | Composite length (m), method=length |
| `residual` | `merge_short` \| `discard_short` \| `keep` \| `best_fit` | `"merge_short"` | Last piece of a run shorter than the length: merge_short (added to the previous composite when shorter than min_residual_fraction × length), discard_short, keep, or best_fit (equal composites of length R/n) |
| `min_residual_fraction` | number | `0.5` | Fraction f of the composite length used by merge_short and discard_short |
| `start` | `first_sample` \| `collar` | `"first_sample"` | Fixed-length composites start at the first sample or at the collar |
| `domain_table` | string | — | Interval table holding the domains; composites never cross a domain boundary |
| `domain_field` | string | — | Categorical field of the domain table (e.g. UNIT) |
| `domain_values` | list of string | — | Composite only these domain values (default: all) |
| `weighting` | `length` \| `length_density` | `"length"` | Weights: sample length, or length × density (mass) |
| `density_field` | string | — | Density field of the sample table (length × density weighting) |
| `default_density` | number | — | Density used for samples without one (t/m³) |
| `min_coverage` | number | `0.5` | Minimum sampled fraction of a composite for a value |
| `unsampled` | `missing` \| `zero` | `"missing"` | Unsampled core: missing (does not dilute) or zero grade |
| `bdl` | `half` \| `dl` \| `zero` \| `missing` | `"half"` | Values below detection: DL/2, DL, zero, or missing |
| `negative_is_bdl` | boolean | `true` | Read negative numbers as below detection (−DL means <DL) |
| `replace` | boolean | `false` | Replace an existing derived table of the same name |

*FieldIn* fields:

| Parameter | Type | Default | Description |
|---|---|---|---|
| `name` | string | *required* | Field of the sample table |
| `top_cut` | number | — | Cap applied to sample values before compositing |

References:

- Sinclair, A.J., Blackwell, G.H. (2002). Applied Mineral Inventory Estimation, ch. 5 (compositing). Cambridge University Press.
- Rossi, M.E., Deutsch, C.V. (2014). Mineral Resource Estimation, §2.5 (compositing) and §4 (outliers and capping). Springer.

Limitations:

- Unsampled core is missing by default; treating it as zero grade is an explicit option.
- Values above an upper detection limit ('>x') are used as x and counted: they are lower bounds.
- Top-cuts are applied to samples before compositing; choosing the cap is the user's decision (no automatic outlier analysis).
- Composites are recomputed only on request; editing the sample or domain table marks the affected holes stale.

## Geology / 3-D modelling

### 3-D geological model (implicit, GemPy)

`geomodel.compute` · version 1.0 · output: geomodel

Implicit potential-field model of a stratigraphic pile (with faults and unconformities) from mapped contacts, drillhole contacts, section interpretations and structural measurements; lithology block, surfaces and a geological map.

Method and validation: [geomodel 3d](scientific/geomodel-3d.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `dem` | raster | yes | Topography (DEM, projected CRS): model CRS, elevations of mapped data, air above ground |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `name` | string | *required* | Name of the model |
| `extent` | list of number | *required* | xmin, xmax, ymin, ymax, zmin, zmax in the DEM CRS (m) |
| `resolution` | list of integer | *required* | Number of cells along x, y and z |
| `series` | list of SeriesDef | *required* | Youngest first; fault series before the series they offset |
| `basement` | string | *required* | Unit below the oldest series |
| `colors` | mapping to string | — | Display colour of each unit (#rrggbb); default: from the unit table or generated |
| `sources` | list of object | *required* | Project data used as constraints: mapped contacts, structural data, drillholes, sections, fault traces |

*SeriesDef* fields:

| Parameter | Type | Default | Description |
|---|---|---|---|
| `name` | string | *required* | Name of the series |
| `kind` | `stratigraphic` \| `fault` | `"stratigraphic"` | stratigraphic units, or a fault series |
| `relation` | `erode` \| `onlap` | `"erode"` | erode: the series truncates older ones; onlap: it rests on them |
| `units` | list of string | *required* | Youngest first; each unit's points mark its BASE |

References:

- Lajaunie, C., Courrioux, G., Manuel, L. (1997). Foliation fields and 3D cartography in geology. Mathematical Geology 29(4), 571-584.
- de la Varga, M., Schaaf, A., Wellmann, F. (2019). GemPy 1.0: open-source stochastic geological modeling and inversion. Geoscientific Model Development 12, 1-32.
- Lewiner, T. et al. (2003). Efficient implementation of Marching Cubes' cases with topological guarantees. J. Graphics Tools 8(2), 1-15.

Limitations:

- Interface points mark the BASE of the named unit; the stratigraphic pile and series relations are as defined by the user.
- Mapped contacts and traces take their elevation from the DEM (bilinear).
- Orientations are upright unless an overturned flag is given; true-north azimuths are converted to grid azimuths (meridian convergence).
- Faults are infinite and offset every stratigraphic series below them in the pile.
- The model is a deterministic interpolation: uncertainty is not quantified, and geometry away from data is controlled by the kriging drift.
- Interpolation only: no stochastic simulation, no uncertainty volumes, no geophysical inversion.
- Intrusions, dykes and finite faults are not represented specifically.
- At most 160 cells per axis and 1,500,000 cells.

### 3-D model uncertainty (Monte Carlo, information entropy)

`geomodel.uncertainty` · version 1.0 · output: geomodel_uncertainty

Recomputes a 3-D model many times with its interface points and orientations perturbed within stated standard deviations; gives the probability of every unit per cell, the information entropy and unit volume ranges.

Method and validation: [geomodel 3d](scientific/geomodel-3d.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `model` | geomodel | yes | Computed 3-D geological model |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `name` | string | `""` | Name of the uncertainty result (default: from the model) |
| `n_realizations` | integer | `30` | Number of Monte Carlo realisations |
| `seed` | integer | — | Random seed (recorded; empty = new random seed) |
| `points` | list of PointSigmaIn | — | Position uncertainty of the contact points, per source |
| `orientations` | list of OrientationSigmaIn | — | Angular uncertainty of the orientations, per source |

*PointSigmaIn* fields:

| Parameter | Type | Default | Description |
|---|---|---|---|
| `source` | string | `"*"` | Source class (see the model's sources) or * for all others |
| `sigma_z` | number | *required* | Vertical standard deviation (m) |
| `sigma_xy` | number | `0.0` | Horizontal standard deviation (m) |

*OrientationSigmaIn* fields:

| Parameter | Type | Default | Description |
|---|---|---|---|
| `source` | string | `"*"` | Source class (see the model's sources) or * for all others |
| `sigma_deg` | number | *required* | Standard deviation of each tangent component of the pole (≈ dip SD) |

References:

- Wellmann, J.F., Regenauer-Lieb, K. (2012). Uncertainties have a meaning: information entropy as a quality measure for 3-D geological models. Tectonophysics 526-529, 207-216.
- de la Varga, M., Schaaf, A., Wellmann, F. (2019). GemPy 1.0: open-source stochastic geological modeling and inversion. Geoscientific Model Development 12, 1-32.
- Shannon, C.E. (1948). A mathematical theory of communication. Bell System Technical Journal 27, 379-423.

Limitations:

- Perturbations are independent Gaussian errors of each interface point (z, xy) and orientation; correlated errors (e.g. a systematic DEM offset) are not modelled.
- The stratigraphic pile, fault relations, model extent and topography are fixed.
- Realisations are draws from the stated input uncertainties, not a posterior conditioned on geophysics or other data.
- Cell probabilities carry a Monte Carlo error up to 0.5/sqrt(n).

## Geophysics

### Drape to level (equivalent sources)

`geophysics.drape_to_level` · version 1.0 · output: raster

Continue potential-field data measured at varying heights (draped survey) to a level surface: a layer of equivalent point sources under the observations is fitted to them and evaluated on a grid at the level height.

Method and validation: [magnetics](scientific/magnetics.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `survey` | vector | yes | Registered magnetic or gravity survey (points) with a sensor-height field |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `height_field` | string | *required* | Field with the sensor height (m, same vertical datum as the level), e.g. GPS altitude, or terrain height + clearance |
| `level_height` | number | *required* | Height of the level surface (m) |
| `cell_size` | number | *required* | Output grid cell size (m) |
| `block_size` | number | — | Observations are averaged in blocks of this size before the fit (default: the cell size) |
| `depth` | number | — | Depth of the sources below the observations (m; default 3 x block size). Deeper: smoother |
| `damping` | number | `0.001` | Relative damping of the source strengths (0 = none) |
| `channel` | string | — | Channel (default: the registered channel) |
| `exclude_flagged` | boolean | `true` | Leave out records flagged by the last QC run |
| `blank_distance` | number | — | NoData beyond this distance from the nearest observation (m); default: convex hull only |

References:

- Dampney, C.N.G. (1969). The equivalent source technique. Geophysics 34(1), 39-53.
- Cordell, L. (1992). A scattered equivalent-source method for interpolation and gridding of potential-field data in three dimensions. Geophysics 57(4), 629-636.
- Hansen, R.O., Miyazaki, Y. (1984). Continuation of potential fields between arbitrary surfaces. Geophysics 49(6), 787-795.
- Paige, C.C., Saunders, M.A. (1982). LSQR: an algorithm for sparse linear equations and sparse least squares. ACM Transactions on Mathematical Software 8(1), 43-71.

Limitations:

- The field must be harmonic above the sources: gravity anomalies, and total-field magnetic anomalies that are small compared with the main field. Not for radiometrics, EM or resistivity.
- Where the level is below the observations, this is downward continuation: noise and short wavelengths are amplified (the operation reports how much of the data is above the level).
- One source per block, at a constant depth below it: the depth and the damping trade fit against smoothness; results within about one source depth of the survey edge are less reliable.
- At most 12000 blocks: larger surveys use larger blocks automatically (reported).

### Grid survey data

`geophysics.grid` · version 1.0 · output: raster

Interpolate a registered survey channel onto a regular grid: Delaunay linear, Clough-Tocher cubic, minimum curvature with tension, or ordinary kriging (with its standard deviation); with blanking.

Method and validation: [magnetics](scientific/magnetics.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `survey` | vector | yes | Registered geophysical survey (points) |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `cell_size` | number | *required* | Grid cell size (m). Rule of thumb: 1/4 to 1/5 of the line spacing |
| `method` | `linear` \| `cubic` \| `minimum_curvature` \| `ordinary_kriging` | `"cubic"` | Delaunay linear, Clough-Tocher cubic, minimum curvature (Briggs 1974; with tension, Smith & Wessel 1990), or ordinary kriging (with a kriging standard-deviation grid) |
| `tension` | number | `0.25` | Minimum curvature only: 0 = pure minimum curvature (smoothest, may overshoot), 1 = harmonic (practically no overshoot). Smith & Wessel suggest 0.25 for potential-field data |
| `blank_distance` | number | — | NoData beyond this distance from the nearest sample (m); default: none (convex hull only) |
| `channel` | string | — | Channel to grid (default: the registered channel) |
| `exclude_flagged` | boolean | `true` | Leave out records flagged by the last QC run |
| `transform` | `none` \| `log10` | `"none"` | log10: interpolate log10(value) and back-transform (positive quantities spanning decades: resistivity, conductivity, EM decays) |
| `variogram_type` | `spherical` \| `exponential` \| `gaussian` | — | Kriging: structure type. With sill and range_major given, the model is used as entered; otherwise it is fitted to the data (all three types are tried when the type is not given) |
| `nugget` | number | `0.0` | Kriging: nugget (data units squared; log10 units with transform = log10) |
| `sill` | number | — | Kriging: sill of the structure (excluding the nugget) |
| `range_major` | number | — | Kriging: practical range along the major axis (m) |
| `range_minor` | number | — | Kriging: practical range across the major axis (m); default = range_major |
| `azimuth` | number | `0.0` | Kriging: azimuth of the major axis, degrees clockwise from north |
| `neighbours` | integer | `24` | Kriging: neighbours per node |
| `min_neighbours` | integer | `4` | Kriging: nodes with fewer neighbours are left empty |
| `search_radius` | number | — | Kriging: search radius along the major axis (m); default: none |
| `quadrant_search` | boolean | `true` | Kriging: at most a quarter of the neighbours per quadrant (line surveys) |
| `variogram_lag` | number | — | Kriging (fitted model): lag (m); default: the cell size. Kriging depends on the variogram at short distances, within a few line spacings |
| `variogram_lags` | integer | `20` | Kriging (fitted model): number of lags |

References:

- Barber, C.B., Dobkin, D.P., Huhdanpaa, H. (1996). The Quickhull algorithm for convex hulls. ACM TOMS 22(4), 469-483.
- Alfeld, P. (1984). A trivariate Clough-Tocher scheme for tetrahedral data. CAGD 1(2), 169-181.
- Briggs, I.C. (1974). Machine contouring using minimum curvature. Geophysics 39(1), 39-48.
- Smith, W.H.F., Wessel, P. (1990). Gridding with continuous curvature splines in tension. Geophysics 55(3), 293-305.
- Golub, G.H., Greif, C. (2003). On solving block-structured indefinite linear systems. SIAM J. Sci. Comput. 24(6), 2076-2092.
- Benzi, M., Golub, G.H., Liesen, J. (2005). Numerical solution of saddle point problems. Acta Numerica 14, 1-137.
- Vanek, P., Mandel, J., Brezina, M. (1996). Algebraic multigrid by smoothed aggregation for second and fourth order elliptic problems. Computing 56, 179-196.
- Journel, A.G., Huijbregts, C.J. (1978). Mining Geostatistics. Academic Press, ch. V.
- Isaaks, E.H., Srivastava, R.M. (1989). An Introduction to Applied Geostatistics. Oxford University Press, ch. 12-13.
- Deutsch, C.V., Journel, A.G. (1998). GSLIB: Geostatistical Software Library and User's Guide, 2nd ed. Oxford University Press (kt3d).

Limitations:

- No extrapolation outside the convex hull of the data (minimum curvature computes the whole rectangle and is then masked to the hull, or to the blanking distance).
- Line-direction aliasing: anomalies narrower than the line spacing are not resolved by any gridding method.
- Minimum curvature is solved directly (sparse LU, up to about 3 GB of memory) up to 250,000 grid nodes and iteratively (AMG-preconditioned MINRES, relative residual 1e-12) up to 1,000,000: several minutes and under 2 GB (360 000 nodes: 3.6 min; 1 000 000 nodes: 8 min or more). Edge conditions are the natural ones of the curvature energy, not those of GMT surface; results agree away from the grid edges.
- Above 1,000,000 nodes (up to 16,000,000) minimum curvature is solved in overlapping tiles of 200 x 200 nodes plus 48 on each side, each exactly, blended across the overlap: an approximation of the global solution, used above that size to keep memory under 1 GB. Measured against the exact solution on line surveys: 1.1 million nodes, 6e-6 of the data range at most (125 s); on denser tilings, about 1e-4 away from data gaps and up to a few % inside gaps much wider than the overlap. The largest difference between overlapping tiles inside the gridded area is reported (in the measured cases 0.7 to 12 times the true largest difference: an indicator, not a bound) and a warning is given above 0.1 % of the data range.
- Minimum curvature honours the block means of the samples in each grid square exactly; it does not smooth noise.
- Ordinary kriging uses a moving neighbourhood and a locally constant mean (no drift model); its standard deviation reflects the data configuration under the chosen variogram, not the adequacy of the variogram. A fitted variogram is omnidirectional (isotropic); anisotropy is set by hand. With transform = log10 the back-transformed estimate is 10^(kriged log10), a median-type estimate (lower than the mean), and the standard deviation grid is in log10 units.
- Kriging is limited to 16,000,000 grid nodes; the samples are averaged per grid square first.

### Level to drape (equivalent sources)

`geophysics.level_to_drape` · version 1.0 · output: raster

Continue a potential-field grid observed on a level surface to a drape surface that follows the terrain at a given clearance (e.g. to compare or merge with a draped survey): a layer of equivalent point sources under the level is fitted to the grid and evaluated at the terrain height + clearance of every node.

Method and validation: [magnetics](scientific/magnetics.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `grid` | raster | yes | Potential-field grid observed at a constant height (projected CRS) |
| `dem` | raster | yes | Terrain model (heights in m, same vertical datum as the level) |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `level_height` | number | — | Height of the grid's observation level (m; default: the level recorded by a drape-to-level run) |
| `clearance` | number | *required* | Height of the drape surface above the terrain model (m) |
| `block_size` | number | — | Grid nodes are averaged in blocks of this size before the fit (default: the grid cell size, enlarged to stay within the source limit) |
| `depth` | number | — | Depth of the sources below the level (m; default 3 x block size). It must exceed the deepest downward continuation |
| `damping` | number | `0.001` | Relative damping of the source strengths (0 = none) |

References:

- Dampney, C.N.G. (1969). The equivalent source technique. Geophysics 34(1), 39-53.
- Cordell, L. (1992). A scattered equivalent-source method for interpolation and gridding of potential-field data in three dimensions. Geophysics 57(4), 629-636.
- Hansen, R.O., Miyazaki, Y. (1984). Continuation of potential fields between arbitrary surfaces. Geophysics 49(6), 787-795.
- Paige, C.C., Saunders, M.A. (1982). LSQR: an algorithm for sparse linear equations and sparse least squares. ACM Transactions on Mathematical Software 8(1), 43-71.

Limitations:

- The field must be harmonic above the sources: gravity anomalies, and total-field magnetic anomalies that are small compared with the main field.
- Where the drape surface is below the level, this is downward continuation: short wavelengths and noise are amplified, and the sources must lie deeper than the lowest drape point (the operation refuses otherwise and reports how far it continues downward).
- The drape surface is the terrain model + clearance at each node: a real aircraft cannot follow steep terrain, so supply a smoothed terrain model to imitate a flown drape.
- One source per block of nodes, at most 12000; results within about one source depth of the grid edge are less reliable.

### Tie-line levelling

`geophysics.tie_line_levelling` · version 1.0 · output: vector

Level a line survey with its tie lines: crossing differences, robust network adjustment of one constant per line (and a drift per traverse line), statistics before and after. Writes a levelled survey layer and a layer of crossings with their misfits.

Method and validation: [magnetics](scientific/magnetics.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `survey` | vector | yes | Registered line survey with traverse and tie lines |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `channel` | string | — | Channel to level (default: the registered channel) |
| `tie_lines` | list of string | — | Tie line identifiers; default: detected from line direction |
| `direction_tolerance` | number | `30.0` | Automatic detection: lines within this many degrees of perpendicular to the traverse direction are tie lines |
| `method` | `dc` \| `dc_trend` | `"dc_trend"` | dc: one constant per line; dc_trend: also a linear drift along each traverse line |
| `min_trend_crossings` | integer | `3` | Fewest crossings for a traverse-line trend |
| `max_gap` | number | — | Crossings farther than this from the nearest sample on either line are discarded (m); default: 5 x median sample spacing |
| `robust` | boolean | `true` | Huber-weighted (robust) adjustment |

References:

- Luyendyk, A.P.J. (1997). Processing of airborne magnetic data. AGSO J. Aust. Geol. Geophys. 17(2), 31-38.
- Huang, H. (2008). Airborne geophysical data leveling based on line-to-line correlations. Geophysics 73(3), F83-F89.
- Huber, P.J. (1964). Robust estimation of a location parameter. Ann. Math. Statist. 35(1), 73-101.

Limitations:

- Levelling fixes relative levels only: the absolute level is set by the gauge (tie-line corrections sum to zero in each connected part of the network).
- With the trend model, a linear gradient along the traverse direction cannot be observed at the crossings; the tie lines keep theirs (their corrections are given no such gradient). Any error in the tie lines' own regional gradient therefore stays in the result.
- Traverse lines with fewer crossings than min_trend_crossings get a constant only; lines without crossings are not corrected (both reported).
- Heading, lag and micro-levelling are separate operations (magnetics.heading_correction, geophysics.lag_correction, geophysics.micro_level).

## Geophysics / Electromagnetics

### EM 1-D inversion (layered earth)

`em.invert_1d` · version 1.3 · output: em_model

Smooth layered-earth model under every FDEM station or TDEM sounding (SimPEG Simulation1DLayered): conductivity of a fixed stack of layers thickening with depth. FDEM: HCP and VCP coils at the stated height, in-phase and quadrature, susceptibility fixed or inverted (one uniform value per sounding). TDEM: central loop, offset loop or airborne system (polygonal loop or dipole transmitter at a height, receiver at any offset, z or x component), step-off, ramp-off or any piecewise-linear waveform.

Method and validation: [electromagnetics](scientific/electromagnetics.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `survey` | vector | yes | Registered FDEM or TDEM survey (em_response) |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `n_layers` | integer | `20` | Layers including the basal half-space |
| `first_thickness` | number | — | Thickness of the top layer (m); default FDEM 0.1 × the smallest coil separation, TDEM 2 m |
| `depth` | number | — | Depth to the top of the basal half-space (m); default FDEM 1.5 × the largest separation on the ground, 100 m in the air; TDEM 300 m |
| `rel_error` | number | `0.05` | Relative data error |
| `floor` | number | — | Absolute error floor (FDEM ppm; TDEM in the data units); default FDEM 20 ppm, TDEM 1 % of the median of the last gate |
| `susceptibility` | number | `0.0` | FDEM: uniform magnetic susceptibility (SI) held fixed (ignored when it is inverted) |
| `invert_susceptibility` | boolean | `false` | FDEM: invert one uniform magnetic susceptibility per sounding with the conductivities (needs the in-phase) |
| `use_inphase` | boolean | `true` | FDEM: invert the in-phase as well as the quadrature |
| `stride` | integer | `1` | Invert every n-th sounding |
| `max_iter` | integer | `40` | Maximum Gauss-Newton iterations per sounding (LCI: per segment) |
| `mode` | `independent` \| `lci` | `"independent"` | Invert soundings one by one, or each line together with lateral constraints (LCI) |
| `lateral` | number | `1.0` | LCI: weight of the lateral smoothness (1: a ln σ change between neighbouring soundings costs as much as between neighbouring layers) |
| `gap_factor` | number | `3.0` | LCI: a gap longer than this × the median spacing splits a line into separately constrained segments |

References:

- Constable, S.C., Parker, R.L., Constable, C.G. (1987). Occam's inversion: a practical algorithm for generating smooth models from electromagnetic sounding data. Geophysics 52(3), 289-300.
- Heagy, L.J., Cockett, R., Kang, S., Rosenkjaer, G.K., Oldenburg, D.W. (2017). A framework for simulation and inversion in electromagnetics. Computers & Geosciences 107, 1-19.
- Ward, S.H. & Hohmann, G.W. (1988). Electromagnetic theory for geophysical applications. In Nabighian (ed.), EM Methods in Applied Geophysics 1, SEG.
- Key, K. (2009). 1D inversion of multicomponent, multifrequency marine CSEM data. Geophysics 74(2), F9-F20 (Hankel filter, via libdlf).

Limitations:

- 1-D: every sounding is interpreted as horizontal layers under it; lateral changes and 3-D bodies produce artefacts.
- Smooth models: sharp interfaces are spread over several layers; depths of interfaces are approximate.
- Independent mode: no lateral constraints; LCI: lateral smoothness of ln σ only (not of susceptibility).
- FDEM susceptibility is either fixed or inverted as ONE uniform value per sounding (all layers): a susceptible layer at depth gives an apparent, smaller value, and its depth is not resolved. TDEM ignores susceptibility and induced polarisation.
- TDEM: the receiver offset is constant or per sample (in-line, vertical), the transmitter level; loop pitch/roll, receiver tilt, the system's low-pass filters, gate-window integration and the repetition of the waveform (previous half-cycles) are not modelled; coincident loops are not supported.

### FDEM apparent conductivity

`em.fdem_apparent_conductivity` · version 1.0 · output: vector

Apparent conductivity (mS/m) per channel from the quadrature response, as a new survey layer: exact homogeneous half-space (HCP coils, sensor height honoured) or McNeill's low-induction-number formula. Induction numbers are reported.

Method and validation: [electromagnetics](scientific/electromagnetics.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `survey` | vector | yes | Registered FDEM survey (em_response) |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `method` | `halfspace` \| `lin` | `"halfspace"` | halfspace: exact homogeneous half-space (HCP or VCP, any height); lin: McNeill low-induction-number formula (HCP/VCP on the ground) |

References:

- Ward, S.H. & Hohmann, G.W. (1988). Electromagnetic theory for geophysical applications. In Nabighian (ed.), EM Methods in Applied Geophysics 1, SEG.
- McNeill, J.D. (1980). Electromagnetic terrain conductivity measurement at low induction numbers. Geonics Technical Note TN-6.
- Key, K. (2009). 1D inversion of multicomponent, multifrequency marine CSEM data. Geophysics 74(2), F9-F20 (Hankel filter, via libdlf).

Limitations:

- Each sample is interpreted as a homogeneous half-space: layered ground gives an apparent, not a true, conductivity.
- Magnetic susceptibility and displacement currents are ignored (μ = μ0, quasi-static).
- Half-space solution: rising branch of Q(σ); samples above the quadrature maximum are left blank.
- LIN: valid for induction numbers B ≪ 1 and coils on the ground; it underestimates σ as B grows.
- Instrument calibration, drift and levelling are assumed done by the source.

### TDEM apparent resistivity (central loop)

`em.tdem_apparent_resistivity` · version 1.0 · output: vector

Apparent resistivity (Ω·m) for every gate of central-loop step-off dBz/dt data, as a new survey layer: late-time asymptote or the exact half-space solution on its late-time branch.

Method and validation: [electromagnetics](scientific/electromagnetics.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `survey` | vector | yes | Registered TDEM survey (em_response, central loop) |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `method` | `late_time` \| `halfspace` | `"late_time"` | late_time: asymptotic formula; halfspace: exact central-loop half-space solution on the late-time branch |

References:

- Spies, B.R. & Frischknecht, F.C. (1991). Electromagnetic sounding. In Nabighian (ed.), EM Methods in Applied Geophysics 2, SEG.
- Spies, B.R. & Eggers, D.E. (1986). The use and misuse of apparent resistivity in electromagnetic methods. Geophysics 51(7), 1462-1471.
- Ward, S.H. & Hohmann, G.W. (1988). Electromagnetic theory for geophysical applications. In Nabighian (ed.), EM Methods in Applied Geophysics 1, SEG.

Limitations:

- Apparent resistivity is a transform of the data, not a model: use a 1-D inversion for layered interpretation.
- Central-loop, step-off, ground-level geometry; the receiver is assumed at the loop centre.
- Late-time ρa is biased high at early times (θa not small); the exact solution has no late-branch root at some early gates (blank).
- Negative (sign-reversed) values are blank: they indicate IP, superparamagnetic or 3-D effects, or noise.

## Geophysics / Gravity

### Gravity reduction (free-air, Bouguer, terrain)

`gravity.reduce` · version 1.0 · output: vector

Drift correction of relative readings (if registered as such), WGS 84 normal gravity, second-order free-air, atmospheric, Bouguer slab or spherical cap, and optional prism terrain correction. Produces a new station layer with every term.

Method and validation: [gravity](scientific/gravity.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `survey` | vector | yes | Registered gravity survey (stations) |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `density` | number | `2.67` | Reduction (Bouguer and terrain) density, g/cm³ |
| `atmospheric` | boolean | `true` | Apply the atmospheric correction (Hinze et al. 2005) |
| `terrain_dem_id` | string | — | DEM dataset for the terrain correction (none: simple Bouguer only) |
| `tc_inner_radius` | number | `1000.0` | Terrain correction inner zone radius (m), DEM resolution |
| `tc_outer_radius` | number | `5000.0` | Terrain correction outer radius (m), block-averaged DEM |
| `tc_outer_cell` | number | — | Outer-zone cell size (m); default 4 DEM cells |
| `tc_near_cells` | integer | `3` | Terrain correction near zone: DEM cells on each side of the station's cell re-gridded finely around the station (0: off) |
| `tc_near_subdivision` | integer | `5` | Near zone: sub-cells per DEM cell (bilinear heights; 1: off) |
| `tc_curvature` | boolean | `true` | Lower distant terrain by the Earth-curvature drop d²/2R relative to the station's tangent plane |
| `bouguer_geometry` | `slab` \| `spherical_cap` | `"slab"` | Bouguer correction: infinite slab, or spherical cap of 166.735 km arc (slab + Bullard B, Hinze et al. 2005). With the cap, the terrain correction is measured from the sphere through the station |
| `earth_tide` | boolean | `false` | Remove the Earth tide from relative readings (Moon and Sun, astropy ephemerides). Leave off if the meter already applied a tide correction |
| `tide_date` | string | — | Survey date (YYYY-MM-DD) when the times are hours of the day |
| `tide_utc_offset_h` | number | `0.0` | Local time - UTC (h) of times without a time zone (e.g. -3 for Brasília) |
| `tide_factor` | number | `1.16` | Gravimetric factor (1.16 elastic Earth; Longman 1959 used 1.20) |
| `geoid_model` | `none` \| `egm96` | `"none"` | Geoid undulation N for orthometric heights without a geoid field: built-in EGM96 (15′ grid, NGA, public domain) |
| `geoid_dataset_id` | string | — | Geoid grid imported as a raster (N in metres, e.g. EGM2008 or a national model); takes precedence over geoid_model |
| `ocean_loading_blq` | string | — | Ocean tide loading: BLQ text with the gravity ('GRAV') coefficients of one or more sites (e.g. from the Onsala ocean-loading service); each station uses the nearest site |
| `ocean_loading_convention` | `positive_up` \| `positive_increase` | `"positive_up"` | Sign of the BLQ gravity values: positive upwards = decrease of g (Onsala, SPOTL), or positive = increase of g |
| `ocean_loading_units` | `scf` \| `nm/s2` \| `ugal` \| `mgal` | `"scf"` | Units of the BLQ gravity row; 'scf': from the record's SCF factor |
| `water_density` | number | `1.03` | Sea-water density for the marine Bouguer correction, g/cm³ |
| `tc_regional_dem_id` | string | — | Regional terrain model for the terrain correction beyond the outer radius (spherical cap only), e.g. a 30-arc-second DEM |
| `tc_regional_radius` | number | `166735.0` | Regional zone outer arc distance (m); Hinze et al. 2005 use 166.735 km |

References:

- NIMA (2000). TR8350.2: Department of Defense World Geodetic System 1984, 3rd ed.
- Hinze, W.J. et al. (2005). New standards for reducing gravity data: the North American gravity database. Geophysics 70(4), J25-J32.
- Bullard, E.C. (1936). Gravity measurements in East Africa. Phil. Trans. R. Soc. London A 235, 445-531.
- LaFehr, T.R. (1991). An exact solution for the gravity curvature (Bullard B) correction. Geophysics 56(8), 1179-1184.
- Argast, D., Bacchin, M., Tracey, R. (2009). An extension of the closed-form solution for the gravity curvature (Bullard B) correction in the marine and airborne cases. ASEG Extended Abstracts 2009, 1-6.
- Nagy, D. (1966). The gravitational attraction of a right rectangular prism. Geophysics 31(2), 362-371.

Limitations:

- Spherical cap (option): a uniform shell of the station's height out to 166.735 km on a sphere of the GRS80 mean radius; terrain beyond the terrain-correction radius (max 20 km) is not corrected, so the cap stands for it as a uniform layer.
- Terrain correction limited to the DEM extent and the outer radius (max 20 km): flat-topped vertical prisms, with the Earth-curvature drop applied to their heights (not a spherical prism geometry); beyond the outer radius the flat Bouguer slab stands.
- Near the station the DEM is interpolated bilinearly between cell centres: relief finer than the DEM cell (a cliff, a road cut) is not seen; station elevations and DEM heights must agree (misfits are reported).
- Earth tide (option) from the Moon and Sun with one gravimetric factor (no frequency-dependent Love numbers, no tidal tilt); drift is linear between base readings only, no extrapolation.
- Ocean tide loading (option) from BLQ coefficients that the user supplies (11 constituents, spline-interpolated admittance to 342 tides); each station uses the nearest BLQ site.
- With orthometric heights and no geoid undulation (field, model or grid) the anomalies are the classical (geoidal) ones; with N they use ellipsoidal heights h = H + N and the indirect effect (classical minus ellipsoidal) is reported.
- Marine: the water layer below the sea surface is replaced by rock (marine Bouguer anomaly); the layer between the geoid and the ellipsoid is not modelled. Airborne: the terrain below the aircraft is a uniform layer (slab or cap) seen from the aircraft altitude. Their prism terrain correction replaces that layer by the DEM (sea floor or terrain) and can be negative; the regional zone is for ground surveys only.

## Geophysics / Levelling

### Apply micro-levelling to line data

`geophysics.micro_level_lines` · version 1.0 · output: vector

Samples the correction grid written by Micro-levelling at every survey record (bilinear) and subtracts it: <channel>_ML = <channel> - correction. Writes a new survey layer with the correction (ML_CORR) and the micro-levelled channel; QC flags are carried over.

Method and validation: [magnetics](scientific/magnetics.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `survey` | vector | yes | Registered survey (the one that was gridded) |
| `correction` | raster | yes | Correction grid written by Micro-levelling |

References:

- Minty, B.R.S. (1991). Simple micro-levelling for aeromagnetic data. Exploration Geophysics 22(4), 591-592. https://doi.org/10.1071/EG991591

Limitations:

- The correction is the grid's estimate, interpolated between nodes: it carries the grid's resolution and the limitations of micro-levelling (elongate anomalies parallel to the lines are partly treated as noise).
- Records outside the correction grid, or over its NoData cells, get no correction and are left blank.
- Keep the tie-line levelled channel as well: for quantitative work (inversion, modelling) the micro-levelled channel is a cosmetic product.

### Lag (parallax) correction

`geophysics.lag_correction` · version 1.0 · output: vector

Move the readings along each line by the lag between sensor and positioning: the value at a point is the one recorded L metres (or k samples) later in the direction of travel. Positions are kept; writes a new survey layer with the lag-corrected channel.

Method and validation: [magnetics](scientific/magnetics.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `survey` | vector | yes | Registered line survey |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `channel` | string | — | Channel to correct (default: the registered channel) |
| `mode` | `distance` \| `samples` | `"distance"` | distance: lag in metres along the track; samples: lag in fiducials |
| `lag_m` | number | — | Lag in metres; positive when the sensor is behind the positioning antenna or the reading is late |
| `lag_samples` | integer | — | Lag in samples (same sign convention) |

References:

- Luyendyk, A.P.J. (1997). Processing of airborne magnetic data. AGSO J. Aust. Geol. Geophys. 17(2), 31-38.
- Reeves, C. (2005). Aeromagnetic Surveys: Principles, Practice & Interpretation. Geosoft.

Limitations:

- One lag for the whole survey; a lag that depends on speed is approximated by its mean when given in metres.
- Values are interpolated linearly along the track; the first or last \|L\| metres of each line are left blank.
- The direction of travel is the fiducial order: lines without an order field use the storage order.
- The lag itself is not estimated: take it from the installation geometry, the system delay, or a test line flown in both directions (the lag that best aligns the two profiles).

### Micro-levelling (decorrugation)

`geophysics.micro_level` · version 1.0 · output: raster

Removes residual line-to-line level differences (corrugations) from a gridded line survey (Minty 1991): the part of the grid that varies quickly across the lines and slowly along them is estimated by directional Butterworth filters, clipped and subtracted. Writes the levelled grid and the correction grid.

Method and validation: [magnetics](scientific/magnetics.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `grid` | raster | yes | Gridded potential-field data (projected CRS) |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `line_azimuth` | number | — | Flight-line direction, degrees clockwise from grid north (0 = N-S lines, 90 = E-W lines). Default: the survey registration |
| `line_spacing` | number | — | Traverse-line spacing (m). Default: the survey registration |
| `across_cutoff` | number | — | Cut-off wavelength across the lines (m); default 4 x line spacing. Shorter across-line variation is treated as noise |
| `along_cutoff` | number | — | Cut-off wavelength along the lines (m); default 20 x line spacing. Noise must vary more slowly than this along a line |
| `order` | integer | `6` | Butterworth filter order |
| `max_correction` | number | — | Largest correction allowed (grid units); larger estimates are clipped. Recommended |
| `pad_fraction` | number | `0.5` | Padding as a fraction of the grid size |

References:

- Minty, B.R.S. (1991). Simple micro-levelling for aeromagnetic data. Exploration Geophysics 22(4), 591-592. https://doi.org/10.1071/EG991591

Limitations:

- Wavenumber-domain operator: the grid is detrended, padded by even reflection and tapered; results within about one source depth (or one pad width) of the data edge and of NoData holes are less reliable.
- NoData cells are filled with the nearest value for the transform only and are NoData again in the output.
- Requires a north-up grid in a projected CRS (metres).
- Cannot tell line noise from real anomalies elongated parallel to the lines with across-line wavelengths shorter than the across-line cut-off: these are attenuated too. Inspect the correction grid, and limit it with max_correction.
- Level differences that vary over many line spacings (longer than the across-line cut-off) are not removed: they belong to tie-line levelling.
- Needs a grid cell no larger than about a quarter of the line spacing.

## Geophysics / Magnetics

### Diurnal correction (base station)

`magnetics.diurnal` · version 1.0 · output: vector

Remove the time variation of the geomagnetic field recorded by a base station: corrected = observed - (base(t) - datum). Writes a new survey layer with the correction and the corrected channel.

Method and validation: [magnetics](scientific/magnetics.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `survey` | vector | yes | Registered magnetic survey |
| `base` | vector | no | Base-station record (attribute table or points with time and value) |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `source` | `base_record` \| `survey_column` | `"base_record"` | base_record: a base-station layer (e.g. an attribute table) with time and value; survey_column: base values already interpolated onto the survey records |
| `survey_time_field` | string | — | Survey time field (default: the registered order field) |
| `base_time_field` | string | — | Base record: time field |
| `base_value_field` | string | — | Base record: field with the base magnetometer reading |
| `base_column` | string | — | survey_column: field of the survey holding the base reading |
| `datum` | `mean` \| `median` \| `value` | `"mean"` | Level kept: mean or median of the base over the survey period, or a given value |
| `datum_value` | number | — | Datum (nT) when datum = value |
| `max_base_gap` | number | — | No correction inside base-record gaps longer than this (in the time unit: seconds for date-times) |
| `base_despike_window` | number | — | Base record: remove spikes, judged against the median of this time window (Hampel filter; time unit of the record) |
| `base_despike_k` | number | `4.0` | Base record: spike threshold in robust standard deviations (1.4826 x MAD) |
| `base_lowpass_window` | number | — | Base record: running-mean low-pass over this time window (time unit of the record) |
| `base_time_shift` | number | `0.0` | Base record: how much later the survey sees a variation than the base records it (time unit of the record: seconds for date-times and HH:MM:SS; negative if the survey sees it first). The base is read at t - shift. Set from knowledge of the survey, not estimated |
| `base_scale` | number | `1.0` | Base record: amplitude ratio survey / base applied to the variation about the datum (1 = same amplitude) |

References:

- Luyendyk, A.P.J. (1997). Processing of airborne magnetic data. AGSO J. Aust. Geol. Geophys. 17(2), 31-38.

Limitations:

- Linear interpolation of the base record in time, after optional despiking (Hampel) and running-mean low-pass.
- A distant base station sees the variation with a phase and amplitude difference. base_time_shift and base_scale apply one constant shift and one constant ratio that the user supplies; they are not estimated, and a single constant cannot represent differences that change with the period or the source of the variation (e.g. local-time-dependent Sq versus storm-time variations that arrive almost simultaneously).
- The low-pass also smooths real short-period variations (pulsations) that the survey did record: keep its window short compared with the variations to remove.
- Survey samples outside the base record, or in a gap longer than max_base_gap, are left blank (no extrapolation).
- Both time series must share the time reference: same units for numbers, same time zone for date-times.

### Heading correction (cloverleaf)

`magnetics.heading_correction` · version 1.0 · output: vector

Subtract the heading error measured by a cloverleaf test: each line gets the offset of its direction of travel, interpolated between the test headings. Writes a new survey layer with HEADING_DEG, HEADING_CORR and the corrected channel.

Method and validation: [magnetics](scientific/magnetics.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `survey` | vector | yes | Registered magnetic line survey |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `channel` | string | — | Channel to correct (default: the registered channel) |
| `headings` | list of number | *required* | Headings of the cloverleaf test (degrees from grid north, direction of travel), e.g. 0, 90, 180, 270 |
| `offsets` | list of number | *required* | Heading error measured on each heading (nT), subtracted from the data |

References:

- Luyendyk, A.P.J. (1997). Processing of airborne magnetic data. AGSO J. Aust. Geol. Geophys. 17(2), 31-38.
- Reeves, C. (2005). Aeromagnetic Surveys: Principles, Practice & Interpretation. Geosoft.

Limitations:

- The heading of a line is the direction from its first to its last sample (grid north of the layer CRS, which differs from true north by the meridian convergence); curved lines get one heading.
- Offsets are interpolated linearly between the test headings; the error is assumed constant along a line and in time (one cloverleaf test for the survey).
- The level of the corrected data depends on the offsets given: tie-line levelling afterwards fixes the relative levels whatever their sum.

### IGRF removal (magnetic anomaly)

`magnetics.igrf_anomaly` · version 1.0 · output: vector

Compute the IGRF-14 main field at every record (position, height above the WGS84 ellipsoid, date) and subtract its total intensity: anomaly = TMI - F(IGRF). Writes a new survey layer with IGRF_F, IGRF_I, IGRF_D and the anomaly channel, registered as an anomaly with the IGRF field direction at the survey centre.

Method and validation: [magnetics](scientific/magnetics.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `survey` | vector | yes | Registered magnetic survey (total field) |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `date_source` | `constant` \| `field` | `"constant"` | constant: one date for the whole survey; field: a date or date-time per record |
| `date` | string | — | constant: decimal year (2024.62) or ISO date (2024-08-14). Default: the registered acquisition date |
| `date_field` | string | — | field: column with ISO dates/date-times or decimal years |
| `height_source` | `constant` \| `field` | `"constant"` | Sensor height above the WGS84 ellipsoid: one value, or a column (e.g. GNSS height) |
| `height_m` | number | — | constant: height above the ellipsoid (m) |
| `height_field` | string | — | field: column with the height above the ellipsoid (m) |

References:

- Beggan, C.D. et al. (2026). International geomagnetic reference field: the fourteenth generation. Earth, Planets and Space 78, 127. https://doi.org/10.1186/s40623-025-02360-0
- IAGA Division V, Working Group V-MOD (2024). IGRF-14 coefficients (CC BY 4.0). https://doi.org/10.5281/zenodo.14012302

Limitations:

- IGRF models the core field to degree 13 only; its uncertainty (of order 10 nT for recent definitive models, more for old and for predictive epochs) is a near-constant offset or very long-wavelength trend over a survey.
- Removes the main field only: apply the diurnal correction (external field) separately and first.
- Heights are above the ellipsoid; using heights above sea level instead shifts F by about 0.03 nT per metre of geoid undulation (up to about 3 nT).
- IGRF-14 is defined from 1900.0 to 2035.0 and intended for use up to 2030.0.

## Geophysics / Potential fields

### Analytic signal amplitude (3-D)

`magnetics.analytic_signal` · version 1.0 · output: raster

sqrt((dT/dx)² + (dT/dy)² + (dT/dz)²). Peaks over source edges; weakly dependent on magnetisation direction.

Method and validation: [magnetics](scientific/magnetics.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `grid` | raster | yes | Gridded potential-field data (projected CRS) |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `pad_fraction` | number | `0.5` | Padding as a fraction of the grid size (both sides together) |

References:

- Roest, W.R., Verhoef, J., Pilkington, M. (1992). Magnetic interpretation using the 3-D analytic signal. Geophysics 57(1), 116-125.
- MacLeod, I.N., Jones, K., Dai, T.F. (1993). 3-D analytic signal in the interpretation of total magnetic field data at low magnetic latitudes. Exploration Geophysics 24, 679-688.

Limitations:

- Wavenumber-domain operator: the grid is detrended, padded by even reflection and tapered; results within about one source depth (or one pad width) of the data edge and of NoData holes are less reliable.
- NoData cells are filled with the nearest value for the transform only and are NoData again in the output.
- Requires a north-up grid in a projected CRS (metres).

### Downward continuation (stabilised)

`potential.downward_continuation` · version 1.0 · output: raster

Field at a lower level: exp(+\|k\| h) with a cosine low-pass. Inherently unstable; the maximum amplification is reported.

Method and validation: [magnetics](scientific/magnetics.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `grid` | raster | yes | Gridded potential-field data (projected CRS) |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `pad_fraction` | number | `0.5` | Padding as a fraction of the grid size (both sides together) |
| `depth` | number | *required* | Continuation distance downward (m) |
| `cutoff_wavelength` | number | *required* | Low-pass cut-off wavelength (m); shorter wavelengths are removed |

References:

- Blakely, R.J. (1995). Potential Theory in Gravity and Magnetic Applications. Cambridge University Press, ch. 12.

Limitations:

- Wavenumber-domain operator: the grid is detrended, padded by even reflection and tapered; results within about one source depth (or one pad width) of the data edge and of NoData holes are less reliable.
- NoData cells are filled with the nearest value for the transform only and are NoData again in the output.
- Requires a north-up grid in a projected CRS (metres).
- Amplifies noise exponentially; continuing below the top of the sources is physically meaningless.

### Horizontal derivative / total horizontal gradient

`potential.horizontal_derivative` · version 1.0 · output: raster

dT/dx (east), dT/dy (north) or the total horizontal gradient, computed in the wavenumber domain (i·k).

Method and validation: [magnetics](scientific/magnetics.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `grid` | raster | yes | Gridded potential-field data (projected CRS) |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `pad_fraction` | number | `0.5` | Padding as a fraction of the grid size (both sides together) |
| `component` | `x` \| `y` \| `total` | `"total"` | x = east, y = north, total = sqrt(x² + y²) |

References:

- Blakely, R.J. (1995). Potential Theory in Gravity and Magnetic Applications. Cambridge University Press, ch. 12.

Limitations:

- Wavenumber-domain operator: the grid is detrended, padded by even reflection and tapered; results within about one source depth (or one pad width) of the data edge and of NoData holes are less reliable.
- NoData cells are filled with the nearest value for the transform only and are NoData again in the output.
- Requires a north-up grid in a projected CRS (metres).

### Reduction to the equator

`magnetics.reduction_to_equator` · version 1.0 · output: raster

Transforms the anomaly to horizontal field and magnetisation with the same declination. Stable alternative to RTP at low latitudes (anomalies become negative lows over sources).

Method and validation: [magnetics](scientific/magnetics.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `grid` | raster | yes | Gridded potential-field data (projected CRS) |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `pad_fraction` | number | `0.5` | Padding as a fraction of the grid size (both sides together) |
| `inclination` | number | — | Field inclination (degrees, + down). Default: registered survey value |
| `declination` | number | — | Field declination (degrees, east +). Default: registered survey value |
| `magnetisation_inclination` | number | — | Only for known remanence; default induced (= field) |
| `magnetisation_declination` | number | — | Only for known remanence; default induced (= field) |

References:

- Baranov, V. (1957). A new method for interpretation of aeromagnetic maps: pseudo-gravimetric anomalies. Geophysics 22(2), 359-383.
- Blakely, R.J. (1995). Potential Theory in Gravity and Magnetic Applications. Cambridge University Press, ch. 12.
- MacLeod, I.N., Jones, K., Dai, T.F. (1993). 3-D analytic signal in the interpretation of total magnetic field data at low magnetic latitudes. Exploration Geophysics 24, 679-688.

Limitations:

- Wavenumber-domain operator: the grid is detrended, padded by even reflection and tapered; results within about one source depth (or one pad width) of the data edge and of NoData holes are less reliable.
- NoData cells are filled with the nearest value for the transform only and are NoData again in the output.
- Requires a north-up grid in a projected CRS (metres).
- Assumes induced magnetisation unless a remanent direction is given; unknown remanence makes RTP misleading.
- Unstable at low magnetic latitudes (\|I\| < ~20°): the filter amplitude is reported and a warning is raised; no amplitude correction is applied.
- A linear regional is not preserved (only the mean); remove the regional first if needed.

### Reduction to the pole

`magnetics.reduction_to_pole` · version 1.0 · output: raster

Transforms the anomaly to what it would be with vertical field and magnetisation (Baranov 1957; Blakely eq. 12.31).

Method and validation: [magnetics](scientific/magnetics.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `grid` | raster | yes | Gridded potential-field data (projected CRS) |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `pad_fraction` | number | `0.5` | Padding as a fraction of the grid size (both sides together) |
| `inclination` | number | — | Field inclination (degrees, + down). Default: registered survey value |
| `declination` | number | — | Field declination (degrees, east +). Default: registered survey value |
| `magnetisation_inclination` | number | — | Only for known remanence; default induced (= field) |
| `magnetisation_declination` | number | — | Only for known remanence; default induced (= field) |

References:

- Baranov, V. (1957). A new method for interpretation of aeromagnetic maps: pseudo-gravimetric anomalies. Geophysics 22(2), 359-383.
- Blakely, R.J. (1995). Potential Theory in Gravity and Magnetic Applications. Cambridge University Press, ch. 12.
- MacLeod, I.N., Jones, K., Dai, T.F. (1993). 3-D analytic signal in the interpretation of total magnetic field data at low magnetic latitudes. Exploration Geophysics 24, 679-688.

Limitations:

- Wavenumber-domain operator: the grid is detrended, padded by even reflection and tapered; results within about one source depth (or one pad width) of the data edge and of NoData holes are less reliable.
- NoData cells are filled with the nearest value for the transform only and are NoData again in the output.
- Requires a north-up grid in a projected CRS (metres).
- Assumes induced magnetisation unless a remanent direction is given; unknown remanence makes RTP misleading.
- Unstable at low magnetic latitudes (\|I\| < ~20°): the filter amplitude is reported and a warning is raised; no amplitude correction is applied.
- A linear regional is not preserved (only the mean); remove the regional first if needed.

### Regional–residual separation

`potential.regional_residual` · version 1.0 · output: raster

Regional = least-squares polynomial surface or the upward-continued field; residual = data − regional.

Method and validation: [magnetics](scientific/magnetics.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `grid` | raster | yes | Gridded potential-field data (projected CRS) |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `pad_fraction` | number | `0.5` | Padding as a fraction of the grid size (both sides together) |
| `method` | `polynomial` \| `upward_continuation` | `"polynomial"` | Regional estimate |
| `order` | integer | `1` | Polynomial order (method = polynomial) |
| `height` | number | — | Continuation height for the regional (method = upward_continuation) |
| `output` | `residual` \| `regional` | `"residual"` | Grid written: the residual (data − regional) or the regional |

References:

- Blakely, R.J. (1995). Potential Theory in Gravity and Magnetic Applications. Cambridge University Press, ch. 12.
- Telford, W.M., Geldart, L.P., Sheriff, R.E. (1990). Applied Geophysics, 2nd ed., §2.7. Cambridge University Press.

Limitations:

- Wavenumber-domain operator: the grid is detrended, padded by even reflection and tapered; results within about one source depth (or one pad width) of the data edge and of NoData holes are less reliable.
- NoData cells are filled with the nearest value for the transform only and are NoData again in the output.
- Requires a north-up grid in a projected CRS (metres).
- The separation is not unique: the choice of order or height determines what is called 'regional'.

### Upward continuation

`potential.upward_continuation` · version 1.0 · output: raster

Field at a higher level: multiplies the spectrum by exp(-\|k\| h). Attenuates short wavelengths (shallow sources, noise).

Method and validation: [magnetics](scientific/magnetics.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `grid` | raster | yes | Gridded potential-field data (projected CRS) |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `pad_fraction` | number | `0.5` | Padding as a fraction of the grid size (both sides together) |
| `height` | number | *required* | Continuation height above the observation surface (m) |

References:

- Blakely, R.J. (1995). Potential Theory in Gravity and Magnetic Applications. Cambridge University Press, ch. 12.

Limitations:

- Wavenumber-domain operator: the grid is detrended, padded by even reflection and tapered; results within about one source depth (or one pad width) of the data edge and of NoData holes are less reliable.
- NoData cells are filled with the nearest value for the transform only and are NoData again in the output.
- Requires a north-up grid in a projected CRS (metres).

### Vertical derivative

`potential.vertical_derivative` · version 1.0 · output: raster

n-th vertical derivative (z positive down): spectrum multiplied by \|k\|^n. Sharpens shallow sources.

Method and validation: [magnetics](scientific/magnetics.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `grid` | raster | yes | Gridded potential-field data (projected CRS) |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `pad_fraction` | number | `0.5` | Padding as a fraction of the grid size (both sides together) |
| `order` | integer | `1` | Derivative order |

References:

- Blakely, R.J. (1995). Potential Theory in Gravity and Magnetic Applications. Cambridge University Press, ch. 12.

Limitations:

- Wavenumber-domain operator: the grid is detrended, padded by even reflection and tapered; results within about one source depth (or one pad width) of the data edge and of NoData holes are less reliable.
- NoData cells are filled with the nearest value for the transform only and are NoData again in the output.
- Requires a north-up grid in a projected CRS (metres).

## Geophysics / Radiometrics

### Gamma-ray spectra → K, eU, eTh (NASVD, background, stripping, height, sensitivities)

`radiometrics.spectral` · version 1.0 · output: vector

Reduces multichannel gamma-ray spectra to ground concentrations following IAEA-TECDOC-1363 ch. 5: live time, optional NASVD noise reduction, standard windows, aircraft + cosmic and radon backgrounds, Compton stripping at the STP height, attenuation to the nominal height and conversion with the window sensitivities. Output: a radiometric survey in %/ppm.

Method and validation: [radiometrics](scientific/radiometrics.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `spectra` | vector | yes | Point layer with one spectrum per point (fields prefix + channel number) |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `spectrum_prefix` | string | `"CH"` | Spectrum fields are this prefix followed by the channel number (e.g. CH000 … CH255) |
| `gain_kev` | number | *required* | Energy calibration: keV per channel |
| `offset_kev` | number | `0.0` | Energy calibration: energy of channel 0 (keV, channel centre) |
| `live_time_field` | string | — | Field with the live time of each spectrum (s) |
| `live_time_s` | number | — | Constant live time (s), when there is no live-time field |
| `cosmic_field` | string | *required* | Cosmic channel field (above 3 MeV) |
| `cosmic_units` | string | `"counts"` | Units of the cosmic field: counts (divided by the live time) or cps |
| `height_field` | string | *required* | Height above ground (radar altimeter, m) |
| `temperature_field` | string | — | Air temperature field (°C) |
| `temperature_c` | number | — | Constant air temperature (°C), when there is no field |
| `pressure_field` | string | — | Air pressure field (kPa) |
| `pressure_kpa` | number | — | Constant air pressure (kPa), when there is no field |
| `nasvd_components` | integer | `8` | NASVD: spectral components kept (0 = no noise reduction; IAEA: typically 8) |
| `calibration` | Calibration | *required* | Spectrometer calibration (system file) |

*Calibration* fields:

| Parameter | Type | Default | Description |
|---|---|---|---|
| `aircraft_cps` | PerWindow | *required* | Aircraft background per window (cps) |
| `cosmic_per_cps` | PerWindow | *required* | Cosmic background per window, per cps of the cosmic channel |
| `radon_cps` | PerWindow | *required* | Radon background per window (cps), as estimated for the survey |
| `stripping` | StrippingIn | *required* | Compton stripping ratios |
| `attenuation_per_m` | Attenuation | *required* | Window attenuation coefficients in air at STP |
| `sensitivity` | Radioelements | *required* | Window sensitivities at the nominal height (stripped, background-free cps per unit concentration) |
| `nominal_height_m` | number | *required* | Nominal survey height the sensitivities refer to (m) |

*PerWindow* fields:

| Parameter | Type | Default | Description |
|---|---|---|---|
| `K` | number | *required* | Potassium window (1370–1570 keV) |
| `U` | number | *required* | Uranium window (1660–1860 keV) |
| `Th` | number | *required* | Thorium window (2410–2810 keV) |
| `TC` | number | `0.0` | Total count window (400–2810 keV) |

*StrippingIn* fields:

| Parameter | Type | Default | Description |
|---|---|---|---|
| `alpha` | number | *required* | α: Th counts in the U window per Th-window count, on the ground |
| `beta` | number | *required* | β: Th counts in the K window per Th-window count, on the ground |
| `gamma` | number | *required* | γ: U counts in the K window per U-window count, on the ground |
| `a` | number | `0.0` | a: U counts in the Th window per U-window count (reverse ratio) |
| `b` | number | `0.0` | b: K counts in the Th window per K-window count (usually 0) |
| `g` | number | `0.0` | g: K counts in the U window per K-window count (usually 0) |
| `d_alpha` | number | `0.00049` | Increase of α per metre of STP height (IAEA Table 5.1: 0.00049) |
| `d_beta` | number | `0.00065` | Increase of β per metre (IAEA: 0.00065) |
| `d_gamma` | number | `0.00069` | Increase of γ per metre (IAEA: 0.00069) |

*Attenuation* fields:

| Parameter | Type | Default | Description |
|---|---|---|---|
| `K` | number | *required* | Potassium window, 1/m |
| `U` | number | *required* | Uranium window, 1/m |
| `Th` | number | *required* | Thorium window, 1/m |
| `TC` | number | — | Total count window, 1/m (optional: TC is then not height-corrected) |

*Radioelements* fields:

| Parameter | Type | Default | Description |
|---|---|---|---|
| `K` | number | *required* | Potassium, cps per % K |
| `U` | number | *required* | Uranium, cps per ppm eU |
| `Th` | number | *required* | Thorium, cps per ppm eTh |

References:

- IAEA (2003). Guidelines for radioelement mapping using gamma ray spectrometry data. IAEA-TECDOC-1363, Vienna.
- IAEA (1991). Airborne gamma ray spectrometer surveying. Technical Reports Series No. 323, Vienna.
- Hovgaard, J. (1997). A new processing technique for airborne gamma-ray spectrometer data (noise adjusted singular value decomposition). ANS Sixth Topical Meeting on Emergency Preparedness and Response, 123–127.
- Hovgaard, J. & Grasty, R.L. (1997). Reducing statistical noise in airborne gamma-ray data through spectral component analysis. Proceedings of Exploration 97, 753–764.
- Minty, B. & McFadden, P. (1998). Improved NASVD smoothing of airborne gamma-ray spectra. Exploration Geophysics 29, 516–523.

Limitations:

- All calibration constants come from the system file: nothing is estimated from the survey (no radon estimation from upward detectors or spectral ratios: radon is a constant per window).
- Energy calibration is linear and fixed for the survey (no spectrum-by-spectrum drift correction); dead time must already be in the live time.
- Height correction: one exponential per window (eq. 5.12), adequate for about 50–250 m over subdued topography; no topographic or footprint (deconvolution) correction.
- NASVD on the whole dataset at once (no clustering by spectral shape, no MNF); it can suppress real but rare spectral shapes. Too few components remove signal, too many keep noise: inspect the singular values.
- No levelling or micro-levelling of the concentrations.

### Radiometric dose rate and ratios

`radiometrics.derived` · version 1.0 · output: vector

Air absorbed dose rate (IAEA 2003) and eU/eTh, eU/K, eTh/K ratios with low-denominator masking, as a new survey layer.

Method and validation: [radiometrics](scientific/radiometrics.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `survey` | vector | yes | Registered radiometric survey (K %, eU ppm, eTh ppm) |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `min_k` | number | `0.25` | Ratios with K in the denominator are blank below this K (%) |
| `min_th` | number | `2.0` | Ratios with eTh in the denominator are blank below this eTh (ppm) |

References:

- IAEA (2003). Guidelines for radioelement mapping using gamma ray spectrometry data. IAEA-TECDOC-1363, Vienna.
- Grasty, R.L. et al. (1984). Natural background radiation in Canada. GSC Bulletin 360.

Limitations:

- Requires corrected ground concentrations (from spectra: radiometrics.spectral).
- Ratios are blank where the denominator is below the stated threshold.

### Ratio of two grids (masked)

`radiometrics.grid_ratio` · version 1.0 · output: raster

numerator / denominator on aligned grids, blank where the denominator is below a threshold (e.g. eU/eTh).

Method and validation: [radiometrics](scientific/radiometrics.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `numerator` | raster | yes | Numerator grid |
| `denominator` | raster | yes | Denominator grid |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `min_denominator` | number | *required* | Blank where the denominator grid is below this value |

References:

- IAEA (2003). Guidelines for radioelement mapping using gamma ray spectrometry data. IAEA-TECDOC-1363, Vienna.

Limitations:

- Ratios of gridded data smooth the statistics; thresholds avoid ratios of near-zero counts.

### Ternary K–eTh–eU image

`radiometrics.ternary` · version 1.0 · output: raster

RGB composite (red = K, green = eTh, blue = eU) with a per-channel percentile stretch; NoData transparent.

Method and validation: [radiometrics](scientific/radiometrics.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `k` | raster | yes | K grid (%) |
| `th` | raster | yes | eTh grid (ppm) |
| `u` | raster | yes | eU grid (ppm) |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `p_low` | number | `2.0` | Lower percentile of each channel stretch |
| `p_high` | number | `98.0` | Upper percentile of each channel stretch |

References:

- IAEA (2003). Guidelines for radioelement mapping using gamma ray spectrometry data. IAEA-TECDOC-1363, Vienna.
- Wilford, J.R., Bierwirth, P.N., Craig, M.A. (1997). AGSO Journal of Australian Geology & Geophysics 17(2), 201-216.

Limitations:

- Colours depend on the stretch: compare images only with the same percentiles; the stretch limits are recorded.

## Geophysics / Resistivity-IP

### Resistivity 3-D inversion of several lines

`resistivity.invert3d` · version 1.0 · output: ert_model3d

3-D DC resistivity inversion (SimPEG Simulation3DNodal, smooth regularisation) of 2 to 8 survey lines in the same CRS, with topography from the electrode elevations. Output: a resistivity volume.

Method and validation: [resistivity ip](scientific/resistivity-ip.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `line1` | ert | yes | Survey line 1 |
| `line2` | ert | yes | Survey line 2 |
| `line3` | ert | no | Survey line 3 |
| `line4` | ert | no | Survey line 4 |
| `line5` | ert | no | Survey line 5 |
| `line6` | ert | no | Survey line 6 |
| `line7` | ert | no | Survey line 7 |
| `line8` | ert | no | Survey line 8 |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `rel_error` | number | `0.03` | Relative data error |
| `floor` | number | — | Absolute error floor (Ω); default 0.1 % of the median \|R\| |
| `max_iter` | integer | `10` | Maximum Gauss-Newton iterations |
| `cell_size` | number | — | Horizontal cell size (m); default the electrode spacing |
| `depth` | number | — | Model depth below the lowest electrode (m) |
| `exclude_flagged` | boolean | `true` | Leave out data flagged by the last QC run of each line |

References:

- Cockett, R., Kang, S., Heagy, L.J., Pidlisecky, A., Oldenburg, D.W. (2015). SimPEG: An open source framework for simulation and gradient based parameter estimation in geophysical applications. Computers & Geosciences 85, 142-154.
- Loke, M.H., Barker, R.D. (1996). Practical techniques for 3D resistivity surveys and data inversion. Geophysical Prospecting 44(3), 499-523.
- Oldenburg, D.W., Li, Y. (2005). Inversion for applied geophysics: a tutorial. In Butler, D.K. (ed.), Near-Surface Geophysics, SEG, 89-150.

Limitations:

- Smooth (L2) regularisation only; resistivity only (no IP); no DOI index.
- Tensor mesh with uniform core cells; at most 80 000 active cells, so large areas need coarser cells.
- Topography is interpolated linearly between the electrodes (nearest electrode outside them); the ground between distant lines is assumed smooth.
- Parallel 2-D lines constrain the ground between them weakly: structure between lines comes largely from the regularisation (see the coverage).
- Direct sparse solver (SuperLU): run time grows quickly with the mesh; minutes for a few thousand data on ~20 000 cells.

### Resistivity time-lapse inversion

`resistivity.timelapse` · version 1.0 · output: ert_model

Change in resistivity between a baseline and a monitor survey of the same line (same electrodes and quadripoles): difference inversion (the monitor model regularised towards the baseline model) or two independent inversions on the same mesh.

Method and validation: [resistivity ip](scientific/resistivity-ip.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `baseline` | ert | yes | Baseline survey |
| `monitor` | ert | yes | Monitor survey (same line, later) |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `method` | `difference` \| `independent` | `"difference"` | difference (LaBrecque & Yang 2001) or independent inversions |
| `rel_error` | number | `0.03` | Relative error of the baseline (and, independent, monitor) data |
| `change_rel_error` | number | `0.01` | Relative error of the shifted monitor data: the repeatability |
| `floor` | number | — | Absolute error floor (Ω); default 0.1 % of the median \|R\| |
| `max_iter` | integer | `15` | Maximum Gauss-Newton iterations of each inversion |
| `cell_size` | number | — | Horizontal cell size (m); default half the electrode spacing |
| `depth` | number | — | Model depth below the highest electrode (m); default 1.5 × the largest median depth |
| `exclude_flagged` | boolean | `true` | Leave out data flagged by the last QC run of either survey |
| `max_electrode_shift` | number | `0.05` | Electrodes of the two surveys may differ by at most this (m) |

References:

- LaBrecque, D.J., Yang, X. (2001). Difference inversion of ERT data: a fast inversion method for 3-D in situ monitoring. Journal of Environmental and Engineering Geophysics 6(2), 83-89.
- Daily, W., Ramirez, A., LaBrecque, D., Nitao, J. (1992). Electrical resistivity tomography of vadose water movement. Water Resources Research 28(5), 1429-1442.
- Cockett, R., Kang, S., Heagy, L.J., Pidlisecky, A., Oldenburg, D.W. (2015). SimPEG: An open source framework for simulation and gradient based parameter estimation in geophysical applications. Computers & Geosciences 85, 142-154.

Limitations:

- 2.5-D, one line; both surveys must use the same electrodes and share quadripoles (only the common ones are used).
- Difference inversion assumes the baseline model is adequate and the repeat error is given correctly; too small a repeat error makes noise look like change.
- No temperature correction of resistivity, and no 4-D (space-time regularised) inversion of more than two surveys.
- Resistivity only (no IP time-lapse).

## Geophysics / Resistivity–IP

### 2-D resistivity / IP inversion (SimPEG)

`resistivity.invert` · version 1.0 · output: ert_model

Smoothness-constrained Gauss-Newton inversion of transfer resistances for ln(ρ) on a 2.5-D tensor mesh with topography; optional linear IP inversion for intrinsic chargeability in the recovered model. Reports χ², coverage and modelling error.

Method and validation: [resistivity ip](scientific/resistivity-ip.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `survey` | ert | yes | Resistivity/IP line survey |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `rel_error` | number | `0.03` | Relative data error (fraction of \|R\|) |
| `floor` | number | — | Absolute error floor (Ω); default 0.1 % of the median \|R\| |
| `max_iter` | integer | `15` | Maximum Gauss-Newton iterations |
| `cell_size` | number | — | Horizontal cell size (m); default half the electrode spacing |
| `depth` | number | — | Model depth below the highest electrode (m); default 1.5 × the largest median depth |
| `exclude_flagged` | boolean | `true` | Leave out data flagged by the last QC run |
| `invert_ip` | boolean | `true` | Also invert chargeability when IP data are present |
| `ip_rel_error` | number | `0.05` | Relative error of the apparent chargeability (fraction) |
| `ip_floor_mv_v` | number | `2.0` | IP absolute error floor (mV/V) |
| `regularisation` | `smooth` \| `blocky` | `"smooth"` | smooth (L2) or blocky (IRLS, L1 on the gradients) |
| `max_irls` | integer | `15` | Maximum IRLS (re-weighting) iterations for the blocky model |
| `doi` | boolean | `false` | Depth-of-investigation index (two more inversions with low and high reference models) |
| `doi_factor` | number | `10.0` | The two DOI reference resistivities are ρ0/f and ρ0·f |
| `doi_cutoff` | number | `0.1` | Cells with \|R\| at or above this value are below the depth of investigation |
| `doi_alpha_scale` | number | `1.0` | Smallness weight of the two DOI inversions relative to the model's (smaller: deeper, less conservative DOI) |

References:

- Cockett, R. et al. (2015). SimPEG: an open source framework for simulation and gradient based parameter estimation in geophysical applications. Computers & Geosciences 85, 142-154.
- Oldenburg, D.W., Li, Y. (1994). Inversion of induced polarization data. Geophysics 59(9), 1327-1341.
- Oldenburg, D.W., Li, Y. (1999). Estimating depth of investigation in DC resistivity and IP surveys. Geophysics 64(2), 403-416.
- Farquharson, C.G., Oldenburg, D.W. (1998). Non-linear inversion using general measures of data misfit and model structure. Geophysical Journal International 134(1), 213-227.
- Fournier, D., Oldenburg, D.W. (2019). Inversion using spatially variable mixed ℓp norms. Geophysical Journal International 218(1), 268-282.
- Edwards, L.S. (1977). A modified pseudosection for resistivity and IP. Geophysics 42(5), 1020-1036.

Limitations:

- 2-D assumption: structures are assumed infinite perpendicular to the line; 3-D bodies off the line are mapped into the section.
- Smoothness regularisation produces smooth models: boundaries are blurred and values attenuated; models are non-unique.
- Low-coverage cells (see coverage) are controlled by the reference model, not by the data.
- IP inversion is linear (DC model fixed) and assumes small chargeabilities.
- Blocky models (IRLS) favour piecewise-constant structure aligned with the mesh axes; they are not more 'true' than smooth models, only a different assumption.
- The DOI index depends on the reference factor and the smallness weight; it is a guide, not a hard limit.

## Geophysics / Seismic

### Seismic band-pass / AGC (new SEG-Y)

`seismic.filter` · version 1.0 · output: seismic

Zero-phase Butterworth band-pass (order 4, forward-backward) and RMS AGC; writes a new SEG-Y with the original headers.

Method and validation: [seismic](scientific/seismic.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `line` | seismic | yes | Post-stack 2-D seismic line |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `low` | number | — | Low cut (Hz); empty = no high-pass |
| `high` | number | — | High cut (Hz); empty = no low-pass |
| `agc_ms` | number | — | AGC window (ms); empty = no gain |

References:

- Yilmaz, Ö. (2001). Seismic Data Analysis, 2nd ed. SEG.
- SEG (2017). SEG-Y rev 2.0 Data Exchange format.

Limitations:

- AGC destroys relative amplitudes: do not use AGC'd data for amplitude analysis.
- Output samples are IEEE float32 (format 5) whatever the input format.

### Seismic horizon → points (two-way time)

`seismic.horizon_export` · version 1.0 · output: vector

Writes the picks of an interpreted horizon as a point layer: one point per picked trace at the CDP position, with TWT_MS (two-way time), trace, CDP, distance along the line, pick kind (seed, manual, auto) and tracking similarity. The layer is marked as interpreted and records the horizon version it was made from.

Method and validation: [seismic](scientific/seismic.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `line` | seismic | yes | 2-D seismic line with the horizon |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `horizon` | string | *required* | Name of the horizon on the line |

References:

- Dorn, G.A. (1998). Modern 3-D seismic interpretation. The Leading Edge 17(9), 1262–1272. doi:10.1190/1.1438121

Limitations:

- Times stay in two-way time (ms): no depth conversion.
- Points sit at the CDP positions of the line; picks are interpretations, not measurements.

### Seismic horizons → depth points

`seismic.horizons_to_depth` · version 1.0 · output: vector

Converts the horizons of a seismic line to depth below the seismic reference datum, either with one velocity function for all (constant, linear, checkshot table) or layer by layer with an interval velocity per layer (layer cake: z_n = z_(n−1) + v_n·(t_n − t_(n−1))/2 on every trace). Output: one point layer with every pick, its two-way time, depth, elevation and average velocity.

Method and validation: [seismic](scientific/seismic.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `line` | seismic | yes | 2-D seismic line with horizons |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `model` | `table` \| `linear_fit` \| `linear` \| `constant` | `"table"` | Velocity model: constant, linear (v = v0 + k·z), a time–depth table (checkshot) or linear_fit (v0, k fitted to the table) |
| `velocity_ms` | number | — | constant: velocity (m/s) |
| `v0_ms` | number | — | linear: velocity at the datum (m/s) |
| `k_per_s` | number | — | linear: velocity gradient k (m/s per m) |
| `table` | list of string | — | table / linear_fit: 'two-way time ms : depth m' pairs below the datum, increasing (e.g. 0:0, 250:230, 500:480) |
| `datum_elevation_m` | number | `0.0` | Elevation of the seismic reference datum (m); ELEV_M = datum − depth |
| `horizons` | list of string | — | Horizons to convert (empty = all on the line), in any order |
| `method` | `function` \| `layer_cake` | `"function"` | function: the velocity model for every horizon; layer_cake: one interval velocity per layer |
| `interval_velocities` | list of number | — | layer_cake: interval velocity (m/s) of the layer above each horizon, top horizon first |

References:

- Claerbout, J.F. Basic Earth Imaging. Stanford Exploration Project (velocity increasing linearly with depth).
- Al-Chalabi, M. (1997). Time–depth relationships for multilayer depth conversion. Geophysical Prospecting 45(4), 715–720.

Limitations:

- Vertical propagation from the seismic reference datum (where two-way time is zero): no ray bending, no lateral velocity change — one velocity function for the whole layer or line.
- Depths are only as good as the velocity model: tie them to wells (checkshots, VSP, well tops) before relying on them.
- Table: piecewise linear in time (constant interval velocity between points); below the last point the last interval velocity is extrapolated. linear_fit: least squares in two-way time, depths taken as exact.
- Layer cake: horizons are ordered by their median time; where a horizon lies above the one before it on a trace (crossing picks) or a horizon above is not picked, the depth is left empty there.

### Two-way time → depth (constant, linear or checkshot velocity)

`seismic.time_to_depth` · version 1.0 · output: vector

Converts a two-way-time field to depth below the seismic reference datum with a vertical velocity model: constant, linear in depth (v = v0 + k·z) or a time–depth table (checkshot/VSP). Adds DEPTH_M, ELEV_M (datum − depth) and VAVG_MS (average velocity 2z/t). Typically run on horizon points exported from a seismic line.

Method and validation: [seismic](scientific/seismic.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `layer` | vector | yes | Layer with a two-way-time field (e.g. exported horizon points) |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `model` | `table` \| `linear_fit` \| `linear` \| `constant` | `"table"` | Velocity model: constant, linear (v = v0 + k·z), a time–depth table (checkshot) or linear_fit (v0, k fitted to the table) |
| `velocity_ms` | number | — | constant: velocity (m/s) |
| `v0_ms` | number | — | linear: velocity at the datum (m/s) |
| `k_per_s` | number | — | linear: velocity gradient k (m/s per m) |
| `table` | list of string | — | table / linear_fit: 'two-way time ms : depth m' pairs below the datum, increasing (e.g. 0:0, 250:230, 500:480) |
| `datum_elevation_m` | number | `0.0` | Elevation of the seismic reference datum (m); ELEV_M = datum − depth |
| `twt_field` | string | `"TWT_MS"` | Field with the two-way time (ms below the datum) |

References:

- Claerbout, J.F. Basic Earth Imaging. Stanford Exploration Project (velocity increasing linearly with depth).
- Al-Chalabi, M. (1997). Time–depth relationships for multilayer depth conversion. Geophysical Prospecting 45(4), 715–720.

Limitations:

- Vertical propagation from the seismic reference datum (where two-way time is zero): no ray bending, no lateral velocity change — one velocity function for the whole layer or line.
- Depths are only as good as the velocity model: tie them to wells (checkshots, VSP, well tops) before relying on them.
- Table: piecewise linear in time (constant interval velocity between points); below the last point the last interval velocity is extrapolated. linear_fit: least squares in two-way time, depths taken as exact.

## Geostatistics

### Block model by co-kriging

`blockmodel.cokrige` · version 1.0 · output: block_model

Ordinary co-kriging of a primary drillhole variable with a correlated secondary one, using a saved linear model of coregionalisation: estimate, co-kriging variance and the ordinary-kriging variance with the same primary samples, so the gain from the secondary is visible per block.

Method and validation: [kriging](scientific/kriging.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `boreholes` | boreholes | yes | Borehole dataset (source of the coregionalisation data) |
| `model` | geomodel | no | 3-D geological model to restrict the blocks to units (optional) |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `name` | string | *required* | Name of the output block model |
| `coregionalisation_id` | string | *required* | Saved linear model of coregionalisation (direct and cross variograms) |
| `block_size` | list of number | *required* | Block size along x, y, z (m) |
| `extent` | list of number | — | xmin xmax ymin ymax zmin zmax; default: data extent + padding |
| `padding` | number | `0.0` | Added around the data extent when no extent is given (m) |
| `units` | list of integer | — | Geological-model unit ids the blocks must lie in (needs a model input) |
| `method` | `ock` \| `sock` | `"ock"` | Traditional (Σλ2 = 0) or standardised ordinary co-kriging |
| `search` | SearchIn | see below | Search neighbourhood: ellipsoid (default: the variogram ranges and rotation) and sample limits per block, hole and octant |
| `secondary_max_samples` | integer | `16` | Secondary samples per block (same ellipsoid) |
| `discretisation` | list of integer | `[3, 3, 2]` | Points per block along x, y, z for block averages |

*SearchIn* fields:

| Parameter | Type | Default | Description |
|---|---|---|---|
| `ranges` | list of number | — | Search ellipsoid (m); default: variogram ranges |
| `azimuth` | number | — | Rotation of the ellipsoid: azimuth (degrees); default: the variogram's |
| `dip` | number | — | Rotation of the ellipsoid: dip (degrees); default: the variogram's |
| `rake` | number | — | Rotation of the ellipsoid: rake (degrees); default: the variogram's |
| `min_samples` | integer | `4` | Blocks with fewer samples in the ellipsoid are not estimated |
| `max_samples` | integer | `24` | At most this many nearest samples per block |
| `max_per_hole` | integer | `4` | At most this many samples from one drillhole (empty: no limit) |
| `max_per_octant` | integer | — | Octant search: at most this many samples per octant |
| `min_octants` | integer | `0` | Estimate only blocks whose samples occupy at least this many octants |

References:

- Goulard, M., Voltz, M. (1992). Linear coregionalization model: tools for estimation and choice of cross-variogram matrix. Mathematical Geology 24(3), 269–286.
- Wackernagel, H. (2003). Multivariate Geostatistics, 3rd ed. Springer.
- Goovaerts, P. (1997). Geostatistics for Natural Resources Evaluation, ch. 6. Oxford University Press.
- Isaaks, E.H., Srivastava, R.M. (1989). An Introduction to Applied Geostatistics, ch. 17. Oxford University Press.

Limitations:

- Two variables; ordinary co-kriging only (no simple, collocated or indicator co-kriging).
- Standardised co-kriging shifts the secondary by the difference of the global (not declustered) means.
- The secondary samples are searched with the primary's ellipsoid; their count is not a condition for estimation.
- Regular, non-rotated block model; domain restriction by the block centre (nearest geological-model cell).
- No co-kriging cross-validation.

### Block model by collocated co-kriging

`blockmodel.cck` · version 1.0 · output: block_model

Kriging of drillhole grades helped by a secondary variable known everywhere — a raster (e.g. a geophysical grid) or a field of another block model — using only the secondary value at each block (Markov model 1: cross-covariance proportional to the primary covariance).

Method and validation: [kriging](scientific/kriging.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `boreholes` | boreholes | yes | Borehole dataset (source of the variogram data) |
| `secondary_raster` | raster | no | Secondary raster, sampled at the block centres |
| `secondary_model` | block_model | no | Secondary block model (its grid is used) |
| `model` | geomodel | no | 3-D geological model to restrict the blocks to units (optional) |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `name` | string | *required* | Name of the output block model |
| `variogram_id` | string | *required* | Saved variogram model (version) used for kriging |
| `block_size` | list of number | *required* | Block size along x, y, z (m) |
| `extent` | list of number | — | xmin xmax ymin ymax zmin zmax; default: data extent + padding |
| `padding` | number | `0.0` | Added around the data extent when no extent is given (m) |
| `units` | list of integer | — | Geological-model unit ids the blocks must lie in (needs a model input) |
| `method` | `ok` \| `sk` | `"ok"` | ok: ordinary kriging; sk: simple kriging with a known mean |
| `sk_mean` | number | — | Mean for simple kriging (default: the data mean, declustered when declustering is on) |
| `decluster` | boolean | `false` | Report the declustered mean (cell declustering) and use it for simple kriging |
| `decluster_cell` | number | — | Declustering cell size (m); empty: searched for the minimum mean |
| `search` | SearchIn | see below | Search neighbourhood: ellipsoid (default: the variogram ranges and rotation) and sample limits per block, hole and octant |
| `discretisation` | list of integer | `[3, 3, 2]` | Points per block along x, y, z for block averages |
| `cross_validation` | boolean | `false` | Leave-one-out cross-validation at the samples, reported with the model |
| `secondary_field` | string | — | Field of the secondary block model |
| `secondary_band` | integer | `1` | Band of the secondary raster |
| `rho` | number | — | Correlation of primary and secondary; default: from the collocated pairs at the samples |

*SearchIn* fields:

| Parameter | Type | Default | Description |
|---|---|---|---|
| `ranges` | list of number | — | Search ellipsoid (m); default: variogram ranges |
| `azimuth` | number | — | Rotation of the ellipsoid: azimuth (degrees); default: the variogram's |
| `dip` | number | — | Rotation of the ellipsoid: dip (degrees); default: the variogram's |
| `rake` | number | — | Rotation of the ellipsoid: rake (degrees); default: the variogram's |
| `min_samples` | integer | `4` | Blocks with fewer samples in the ellipsoid are not estimated |
| `max_samples` | integer | `24` | At most this many nearest samples per block |
| `max_per_hole` | integer | `4` | At most this many samples from one drillhole (empty: no limit) |
| `max_per_octant` | integer | — | Octant search: at most this many samples per octant |
| `min_octants` | integer | `0` | Estimate only blocks whose samples occupy at least this many octants |

References:

- Xu, W., Tran, T.T., Srivastava, R.M., Journel, A.G. (1992). Integrating seismic data in reservoir modeling: the collocated cokriging alternative. SPE 24742.
- Almeida, A.S., Journel, A.G. (1994). Joint simulation of multiple variables with a Markov-type coregionalization model. Mathematical Geology 26(5), 565–588.
- Goovaerts, P. (1997). Geostatistics for Natural Resources Evaluation, ch. 6. Oxford University Press.
- Isaaks, E.H., Srivastava, R.M. (1989). An Introduction to Applied Geostatistics, ch. 17. Oxford University Press.

Limitations:

- Markov model 1: the secondary value at the block screens the others; when the secondary is much smoother than the grades its influence is over-stated (Markov model 2 not implemented).
- One correlation for the whole domain; a raster gives every block of a column the same secondary value.
- Ordinary collocated co-kriging rescales the secondary to the primary mean (the secondary then also informs the mean).
- No cross-validation.

### Block model by indicator kriging

`blockmodel.ik` · version 1.0 · output: block_model

Multiple-indicator or median-indicator kriging of drillhole composites into a regular block model: the proportion of each block above every cut-off, the E-type estimate and the local variance, with order-relation corrections reported per block.

Method and validation: [kriging](scientific/kriging.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `boreholes` | boreholes | yes | Borehole dataset (source of the variogram data) |
| `model` | geomodel | no | 3-D geological model to restrict the blocks to units (optional) |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `name` | string | *required* | Name of the output block model |
| `variogram_ids` | list of string | *required* | One indicator variogram per threshold (MIK), or one for all (median IK) |
| `thresholds` | list of number | — | Cut-offs t_1 < … < t_K; default: the thresholds of the indicator variograms (one per threshold) |
| `block_size` | list of number | *required* | Block size along x, y, z (m) |
| `extent` | list of number | — | xmin xmax ymin ymax zmin zmax; default: data extent + padding |
| `padding` | number | `0.0` | Added around the data extent when no extent is given (m) |
| `units` | list of integer | — | Geological-model unit ids the blocks must lie in (needs a model input) |
| `method` | `ok` \| `sk` | `"ok"` | Ordinary, or simple with the global (declustered) proportions |
| `decluster` | boolean | `false` | Cell-declustering weights for the global proportions and class means |
| `decluster_cell` | number | — | Declustering cell size (m); empty: searched for the minimum mean |
| `search` | SearchIn | see below | Search neighbourhood: ellipsoid (default: the variogram ranges and rotation) and sample limits per block, hole and octant |
| `discretisation` | list of integer | `[3, 3, 2]` | Points per block along x, y, z for block averages |

*SearchIn* fields:

| Parameter | Type | Default | Description |
|---|---|---|---|
| `ranges` | list of number | — | Search ellipsoid (m); default: variogram ranges |
| `azimuth` | number | — | Rotation of the ellipsoid: azimuth (degrees); default: the variogram's |
| `dip` | number | — | Rotation of the ellipsoid: dip (degrees); default: the variogram's |
| `rake` | number | — | Rotation of the ellipsoid: rake (degrees); default: the variogram's |
| `min_samples` | integer | `4` | Blocks with fewer samples in the ellipsoid are not estimated |
| `max_samples` | integer | `24` | At most this many nearest samples per block |
| `max_per_hole` | integer | `4` | At most this many samples from one drillhole (empty: no limit) |
| `max_per_octant` | integer | — | Octant search: at most this many samples per octant |
| `min_octants` | integer | `0` | Estimate only blocks whose samples occupy at least this many octants |

References:

- Journel, A.G. (1983). Nonparametric estimation of spatial distributions. Mathematical Geology 15(3), 445–468.
- Deutsch, C.V., Journel, A.G. (1998). GSLIB: Geostatistical Software Library, 2nd ed. (ik3d, postik; order relations §V.1.6). Oxford University Press.
- Goovaerts, P. (1997). Geostatistics for Natural Resources Evaluation, ch. 7. Oxford University Press.

Limitations:

- The proportions above cut-off are those of point-support values within each block (indicator covariances averaged over the block), not of selective mining units: no change of support of the local distributions.
- Within each class the local distribution is the global distribution of the data in that class (tails included); the E-type and the grades above cut-off depend on these class means.
- Regular, non-rotated block model; domain restriction by the block centre (nearest geological-model cell).
- No indicator cross-validation; no soft (prior-probability) data.

### Block model by kriging

`blockmodel.krige` · version 1.0 · output: block_model

Ordinary or simple kriging of drillhole composites into a regular block model with a saved variogram model, anisotropic search and block discretisation; kriging variance, slope of regression, kriging efficiency and cross-validation.

Method and validation: [kriging](scientific/kriging.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `boreholes` | boreholes | yes | Borehole dataset (source of the variogram data) |
| `model` | geomodel | no | 3-D geological model to restrict the blocks to units (optional) |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `name` | string | *required* | Name of the output block model |
| `variogram_id` | string | *required* | Saved variogram model (version) used for kriging |
| `block_size` | list of number | *required* | Block size along x, y, z (m) |
| `extent` | list of number | — | xmin xmax ymin ymax zmin zmax; default: data extent + padding |
| `padding` | number | `0.0` | Added around the data extent when no extent is given (m) |
| `units` | list of integer | — | Geological-model unit ids the blocks must lie in (needs a model input) |
| `method` | `ok` \| `sk` | `"ok"` | ok: ordinary kriging; sk: simple kriging with a known mean |
| `sk_mean` | number | — | Mean for simple kriging (default: the data mean, declustered when declustering is on) |
| `decluster` | boolean | `false` | Report the declustered mean (cell declustering) and use it for simple kriging |
| `decluster_cell` | number | — | Declustering cell size (m); empty: searched for the minimum mean |
| `search` | SearchIn | see below | Search neighbourhood: ellipsoid (default: the variogram ranges and rotation) and sample limits per block, hole and octant |
| `discretisation` | list of integer | `[3, 3, 2]` | Points per block along x, y, z for block averages |
| `cross_validation` | boolean | `true` | Leave-one-out cross-validation at the samples, reported with the model |

*SearchIn* fields:

| Parameter | Type | Default | Description |
|---|---|---|---|
| `ranges` | list of number | — | Search ellipsoid (m); default: variogram ranges |
| `azimuth` | number | — | Rotation of the ellipsoid: azimuth (degrees); default: the variogram's |
| `dip` | number | — | Rotation of the ellipsoid: dip (degrees); default: the variogram's |
| `rake` | number | — | Rotation of the ellipsoid: rake (degrees); default: the variogram's |
| `min_samples` | integer | `4` | Blocks with fewer samples in the ellipsoid are not estimated |
| `max_samples` | integer | `24` | At most this many nearest samples per block |
| `max_per_hole` | integer | `4` | At most this many samples from one drillhole (empty: no limit) |
| `max_per_octant` | integer | — | Octant search: at most this many samples per octant |
| `min_octants` | integer | `0` | Estimate only blocks whose samples occupy at least this many octants |

References:

- Journel, A.G., Huijbregts, C.J. (1978). Mining Geostatistics, ch. V. Academic Press.
- Deutsch, C.V., Journel, A.G. (1998). GSLIB: Geostatistical Software Library, 2nd ed. (kt3d). Oxford University Press.
- Vann, J., Jackson, S., Bertoli, O. (2003). Quantitative kriging neighbourhood analysis. 5th Int. Mining Geology Conf., AusIMM.

Limitations:

- Regular, non-rotated block model; no sub-blocking. Domain restriction by the block centre (nearest model cell).
- Hard domain boundaries only through the data selection of the variogram (samples of one domain).
- Kriging smooths: the grade-tonnage curve of estimates is not that of the true blocks.

### Change of support of indicator distributions

`blockmodel.ik_support` · version 1.0 · output: block_model

Recoverable resources of selective mining units within each panel of an indicator-kriging model: each panel's local distribution is corrected to SMU support (affine correction, variance factor from the dispersion variances of a grade variogram).

Method and validation: [kriging](scientific/kriging.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `ik_model` | block_model | yes | Block model by indicator kriging (the panels) |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `name` | string | *required* | Name of the output block model |
| `variogram_id` | string | *required* | Variogram of the grades (not of indicators), for the dispersion variances |
| `smu_size` | list of number | *required* | Selective mining unit size along x, y, z (m) |
| `smu_discretisation` | list of integer | `[4, 4, 2]` | Points per SMU along x, y, z for the dispersion variance |
| `cutoffs` | list of number | — | SMU cut-offs; default: the model's thresholds |
| `method` | `affine` | `"affine"` | Change-of-support method (affine correction) |

References:

- Journel, A.G., Huijbregts, C.J. (1978). Mining Geostatistics. Academic Press.
- Isaaks, E.H., Srivastava, R.M. (1989). An Introduction to Applied Geostatistics, ch. 19. Oxford University Press.
- Deutsch, C.V., Journel, A.G. (1998). GSLIB: Geostatistical Software Library and User's Guide, 2nd ed. (program postik). Oxford University Press.

Limitations:

- Affine correction: the local distribution keeps its shape, only its spread shrinks; for skewed distributions and small SMUs the low-grade proportion is under-stated (indirect lognormal correction not implemented).
- One variance factor f for all panels, from a stationary grade variogram.
- Ideal selection on true SMU grades: no information effect.
- Proportions within each panel, not the location of the ore SMUs.
- Within-class distributions are those of the data: with gaps in a sparse upper tail, proportions above cut-offs inside a gap do not change with the support.

### Uniform conditioning (local change of support)

`blockmodel.uc` · version 1.0 · output: block_model

Recoverable resources of selective mining units within each kriged panel: proportion of SMUs above each cut-off, their metal and mean grade, conditional on the panel estimate (discrete Gaussian model).

Method and validation: [kriging](scientific/kriging.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `panels` | block_model | yes | Block model by ordinary kriging (the panels) |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `name` | string | *required* | Name of the output block model |
| `smu_size` | list of number | *required* | Selective mining unit size (m) |
| `smu_discretisation` | list of integer | `[4, 4, 2]` | Points per SMU along x, y, z for the dispersion variance |
| `cutoffs` | list of number | *required* | Grade cut-offs of the recoverable tonnage, grade and metal (increasing) |
| `decluster` | boolean | `true` | Cell-declustering weights for the anamorphosis |
| `decluster_cell` | number | — | Declustering cell size (m); empty: searched for the minimum mean |
| `variance` | `data` \| `sill` | `"data"` | Point variance: (declustered) data variance or the variogram's total sill |
| `panel_variance` | `experimental` \| `kriging` | `"experimental"` | Var(Z*_V): variance of the panel estimates, or Var(Z_V) − mean kriging variance |
| `hermite_terms` | integer | `100` | Number of Hermite polynomials in the Gaussian anamorphosis |

References:

- Rivoirard, J. (1994). Introduction to Disjunctive Kriging and Non-Linear Geostatistics. Oxford University Press.
- Chilès, J.-P., Delfiner, P. (2012). Geostatistics: Modeling Spatial Uncertainty, 2nd ed., ch. 6. Wiley.
- Remacre, A.Z. (1989). Uniform conditioning versus indicator kriging. In Armstrong, M. (ed.), Geostatistics, vol. 4. Kluwer.
- Neufeld, C., Deutsch, C.V. (2005). Calculating recoverable reserves with uniform conditioning. Proc. IAMG'05, vol. 2, 1065–1070.

Limitations:

- Ideal selection on true SMU grades: no information effect (future grade-control data are not modelled).
- Assumes conditionally unbiased panel estimates (slope of regression ≈ 1); large panels and a wide search help.
- One discrete Gaussian model for the whole domain: stationary anamorphosis, bi-Gaussian SMU–panel relation.
- Gives proportions within each panel, not the location of the ore SMUs (no localisation).
- Tonnages are fractions of the panel volume at constant density; no density model.

## Point clouds

### Classify ground (progressive morphological filter)

`pointcloud.classify_ground` · version 1.0 · output: pointcloud

Low-noise removal and ground/non-ground classification (Zhang et al. 2003); writes a new LAZ copy (class 2 ground, 1 other, 7 low noise).

Method and validation: [pointcloud](scientific/pointcloud.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `cloud` | pointcloud | yes | LAS/LAZ point cloud (projected CRS) |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `remove_low_noise` | boolean | `true` | Flag isolated low points (class 7) before filtering |
| `low_noise_threshold_m` | number | `1.0` | Metres below every one of the k nearest neighbours |
| `low_noise_k` | integer | `32` | Number of nearest neighbours a low point is compared with |
| `cell_m` | number | `1.0` | Cell of the minimum surface; about the point spacing |
| `max_window_m` | number | `33.0` | Larger than the largest building or non-ground object |
| `slope` | number | `0.15` | Maximum terrain slope (rise/run) used for the height thresholds |
| `dh0_m` | number | `0.3` | Initial height threshold (m): dh = dh0 + slope × window growth × cell, at most dh_max |
| `dh_max_m` | number | `3.0` | Upper bound of the height threshold (> largest natural terrain step) |
| `keep_existing_classes` | boolean | `false` | Only reclassify points of class 0/1; keep others as delivered |

References:

- Zhang, K. et al. (2003). A progressive morphological filter for removing nonground measurements from airborne LIDAR data. IEEE Transactions on Geoscience and Remote Sensing 41(4), 872-882.
- ASPRS (2019). LAS Specification 1.4 - R15.

Limitations:

- Steep terrain with slopes above the stated slope, or cliffs higher than dh_max, can be misclassified as non-ground.
- Objects larger than the largest window (bridges, very large buildings) are not removed.
- Only ground, other and low noise are produced; vegetation/building separation is not performed.
- High noise (birds, clouds above the terrain) is not detected.

### Point cloud to raster (DTM, DSM, CHM, density, intensity)

`pointcloud.rasterize` · version 1.0 · output: raster

Grids a point cloud: TIN or IDW DTM from ground points, DSM (highest point), canopy/object height (DSM − DTM), density and intensity.

Method and validation: [pointcloud](scientific/pointcloud.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `cloud` | pointcloud | yes | LAS/LAZ point cloud (projected CRS) |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `product` | `dtm` \| `dsm` \| `chm` \| `density` \| `intensity` | *required* | dtm: bare earth from ground points; dsm: highest point; chm: dsm − dtm; density: points per m²; intensity: mean intensity |
| `resolution_m` | number | `2.0` | Cell size of the output raster (m) |
| `method` | `tin` \| `idw` | `"tin"` | DTM interpolation of ground points |
| `classes` | list of integer | — | Point classes used (default: dtm/chm ground [2]; dsm/density/intensity all except noise 7, 18) |
| `max_gap_m` | number | — | NoData farther than this from any point (default: 3 × resolution) |

References:

- ASPRS (2019). LAS Specification 1.4 - R15.
- Delaunay triangulation: Barber, C.B. et al. (1996). The Quickhull algorithm for convex hulls. ACM TOMS 22(4), 469-483.

Limitations:

- No extrapolation: cells farther than max_gap from the selected points are NoData.
- DTM quality depends on the ground classification of the input.
- Heights keep the vertical datum of the file.

## Raster / Analysis

### Clip raster by polygons

`raster.clip` · version 1.0 · output: raster

Sets cells outside the polygons to NoData and optionally crops to their extent. Polygons are transformed to the raster CRS.

Method and validation: [raster tools](scientific/raster-tools.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `raster` | raster | yes | Raster to clip |
| `mask` | vector | yes | Polygon layer |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `band` | integer | — | Single band to keep (default: all bands) |
| `crop` | boolean | `true` | Crop the output to the polygons' extent |
| `all_touched` | boolean | `false` | Keep every cell touched by a polygon (default: cell centre inside) |
| `nodata` | number | — | NoData value for integer rasters that have none |

References:

- GDAL/rasterio rasterisation: a cell is inside when its centre is inside (or touched, with all_touched).

Limitations:

- The clipped window is processed in memory (up to 60 million cells per band).

### Contours

`raster.contours` · version 1.0 · output: vector

Contour lines by marching squares with linear interpolation between cell centres; NoData areas are not crossed; no smoothing.

Method and validation: [raster tools](scientific/raster-tools.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `raster` | raster | yes | Raster (e.g. DEM, anomaly grid) |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `band` | integer | `1` | Raster band used |
| `interval` | number | — | Contour interval (raster units) |
| `base` | number | `0.0` | Contours are base + k·interval |
| `levels` | string | — | Explicit levels, comma-separated (overrides the interval) |
| `index_every` | integer | `5` | Every n-th contour (counted from base) is an index contour; 0 = none |

References:

- Lorensen, W.E. & Cline, H.E. (1987). Marching cubes: a high resolution 3D surface construction algorithm. SIGGRAPH 21(4), 163-169 (2-D case).
- scikit-image measure.find_contours.

Limitations:

- Lines are as accurate as linear interpolation between cell centres; they are not smoothed.
- The band is processed in memory (up to 60,000,000 cells).

### Focal (neighbourhood) statistics

`raster.focal_stats` · version 1.0 · output: raster

Each cell gets a statistic (mean, median, min, max, range, std, sum, count, majority) of the cells in a square or circular window around it. NoData cells in the window are ignored; at the raster edges the window is partial.

Method and validation: [raster tools](scientific/raster-tools.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `raster` | raster | yes | Raster |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `band` | integer | `1` | Raster band used |
| `statistic` | `mean` \| `median` \| `min` \| `max` \| `range` \| `std` \| `sum` \| `count` \| `majority` | `"mean"` | majority is for classes (integer values); std is the population standard deviation |
| `shape` | `square` \| `circle` | `"square"` | circle: cells whose centre is within the radius |
| `radius` | integer | `1` | In cells: 1 = 3 x 3 window, 2 = 5 x 5, … |
| `min_valid` | number | `0.0` | Minimum fraction of valid (not NoData) cells in the window; 0 = at least one |
| `keep_nodata` | boolean | `true` | NoData cells stay NoData (otherwise they are filled from their neighbours) |

References:

- Tomlin, C.D. (1990). Geographic Information Systems and Cartographic Modeling. Prentice Hall (focal operations).
- SciPy ndimage: correlate, minimum_filter, maximum_filter.

Limitations:

- Output is float32 with NaN NoData.
- Radius up to 25 cells; up to 10 cells for median and majority.
- The window is counted in cells: on a geographic (degree) grid it is not a fixed distance on the ground.
- majority: ties go to the smallest value.

### Histogram matching

`raster.histogram_match` · version 1.0 · output: raster

Adjusts the values of a raster so that their distribution matches that of a reference raster (each value is mapped to the reference value at the same cumulative frequency). Order is kept; NoData is ignored.

Method and validation: [raster tools](scientific/raster-tools.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `raster` | raster | yes | Raster to adjust |
| `reference` | raster | yes | Reference raster |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `band` | integer | `1` | Band of the raster to adjust |
| `reference_band` | integer | `1` | Band of the reference raster |

References:

- Gonzalez, R.C. & Woods, R.E. (2018). Digital Image Processing, 4th ed., §3.3 (histogram specification).
- scikit-image exposure.match_histograms (same mapping; used as the test reference).

Limitations:

- The output values are reference values: their units become the reference's units. This is meant for images (e.g. before a mosaic), not for changing the physical meaning of measurements.
- The whole band is matched at once: local differences (trends, seams) are not removed.
- Both bands are processed in memory (up to 60,000,000 cells each).

### Mosaic

`raster.mosaic` · version 1.0 · output: raster

Combines up to six rasters on the grid of A over the union of their extents. Overlaps: first, last, min, max or mean. Inputs on another grid or CRS are warped onto A's grid.

Method and validation: [raster tools](scientific/raster-tools.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `A` | raster | yes | Raster A (defines the grid and CRS) |
| `B` | raster | yes | Raster B |
| `C` | raster | no | Raster C (optional) |
| `D` | raster | no | Raster D (optional) |
| `E` | raster | no | Raster E (optional) |
| `F` | raster | no | Raster F (optional) |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `rule` | `first` \| `last` \| `min` \| `max` \| `mean` | `"first"` | Where inputs overlap: first / last in the order A–F, minimum, maximum or mean |
| `resampling` | `nearest` \| `bilinear` \| `cubic` | `"nearest"` | Only for inputs on another grid or CRS than A |

References:

- Output grid: A's cell size and alignment, extended to the union of the inputs (whole cells).

Limitations:

- Output is float32 with NaN NoData.
- Values are not levelled between inputs: differences in base level remain visible at the seams.
- Up to 60,000,000 output cells per band row block.

### Polygonise (raster to polygons)

`raster.polygonise` · version 1.0 · output: vector

Connected cells with the same value become one polygon, with the value, the number of cells and the area. For classes (integer values); NoData cells give no polygon.

Method and validation: [raster tools](scientific/raster-tools.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `raster` | raster | yes | Raster of classes (integer values) |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `band` | integer | `1` | Raster band used |
| `connectivity` | `4` \| `8` | `4` | 4: cells joined by edges only; 8: also by corners |
| `field` | string | `"value"` | Name of the attribute holding the cell value |

References:

- GDAL GDALPolygonize (via rasterio.features.shapes): polygons follow cell edges exactly.

Limitations:

- Polygon edges follow the cell edges (staircase); they are not smoothed.
- Up to 200,000 polygons and 60,000,000 cells.
- Continuous rasters must be classified first (e.g. raster calculator: floor(A / 100)).

### Raster calculator

`raster.calculator` · version 1.0 · output: raster

Cell-by-cell expression of up to six rasters (A–F) on the grid of A: arithmetic, comparisons (1/0), and/or/not, functions abs, arccos, arcsin, arctan, arctan2, ceil, clip, cos, degrees, exp, floor, isnan, log, log10, maximum, minimum, radians, round, sin, sqrt, tan, where. NoData in any input gives NoData; division by zero gives NoData.

Method and validation: [raster tools](scientific/raster-tools.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `A` | raster | yes | Raster A (defines the output grid) |
| `B` | raster | no | Raster B (optional) |
| `C` | raster | no | Raster C (optional) |
| `D` | raster | no | Raster D (optional) |
| `E` | raster | no | Raster E (optional) |
| `F` | raster | no | Raster F (optional) |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `expression` | string | *required* | e.g. (A - B) / (A + B), where(A > 1000, 1, 0), sqrt(A_1**2 + A_2**2); A–F = band 1, A_2 = band 2 |
| `resampling` | `nearest` \| `bilinear` \| `cubic` | `"nearest"` | Used only to bring inputs on another grid onto A's grid |

References:

- Tomlin, C.D. (1990). Geographic Information Systems and Cartographic Modeling. Prentice Hall (map algebra).

Limitations:

- Output is float32 with NaN NoData.
- Inputs on another grid are resampled onto A's grid (stated in the warnings).
- Units are not tracked: the expression is responsible for unit consistency.

### Resample (change cell size)

`raster.resample` · version 1.0 · output: raster

Warps the raster to a new cell size in the same CRS, keeping the grid origin (top-left corner).

Method and validation: [raster tools](scientific/raster-tools.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `raster` | raster | yes | Raster to resample |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `resolution` | number | *required* | New cell size in the raster CRS units |
| `method` | `nearest` \| `bilinear` \| `cubic` \| `cubic_spline` \| `lanczos` \| `average` \| `mode` \| `min` \| `max` \| `med` | `"average"` | average/mode/min/max/med for coarsening; bilinear/cubic for smooth refinement; nearest for categories |

References:

- GDAL warp resampling kernels (gdalwarp -r).

Limitations:

- Refining (smaller cells) interpolates; it does not add information.
- Use nearest or mode for categorical rasters.

### Viewshed

`raster.viewshed` · version 1.0 · output: raster

Cells of a DEM visible from one or more observer points (exact line of sight). The output counts, for each cell, the observers that see it: 0 = analysed but hidden; NoData = beyond the radius of every observer.

Method and validation: [raster tools](scientific/raster-tools.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `dem` | raster | yes | DEM (projected CRS, metres) |
| `observers` | vector | yes | Observer points |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `observer_height` | number | `1.7` | Eye height above the ground at each observer (m) |
| `target_height` | number | `0.0` | Height above the ground of what must be seen (m); 0 = the ground |
| `max_distance` | number | `5000.0` | Radius analysed around each observer (m) |
| `curvature` | boolean | `true` | Correct for Earth curvature and atmospheric refraction |
| `refraction` | number | `0.13` | Refraction coefficient k (0.13 is the usual value for visible light) |

References:

- Franklin, W.R. & Ray, C.K. (1994). Higher isn't necessarily better: visibility algorithms and experiments. 6th Int. Symposium on Spatial Data Handling, 751-770 (R3 line of sight).
- Curvature and refraction: elevations lowered by d²(1 − k)/(2R), R = 6 371 008.8 m (as in common GIS viewshed tools).

Limitations:

- Radius up to 600 cells around each observer; up to 50 observers.
- Observers are placed at the centre of the cell that contains them; their eye is the DEM there plus the observer height.
- Vegetation and buildings are seen only if they are in the DEM (use a surface model, not a bare-earth one, for that).
- NoData cells along a line of sight do not block it.

### Zonal statistics

`raster.zonal_stats` · version 1.0 · output: vector

Statistics of a raster band inside each polygon (count, mean, std, min, max, median, sum, NoData cells), as a new polygon layer.

Method and validation: [raster tools](scientific/raster-tools.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `raster` | raster | yes | Raster with the values |
| `zones` | vector | yes | Polygon layer (zones) |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `band` | integer | `1` | Raster band used |
| `all_touched` | boolean | `false` | Use every cell touched by the polygon (default: cell centre inside) |
| `prefix` | string | `"zs_"` | Prefix of the statistics fields added to the polygons (zs_mean, zs_std, …) |

References:

- Cell selection by rasterisation (cell centre inside, or touched).

Limitations:

- Cells are not weighted by the fraction covered by the polygon.
- Polygons are transformed to the raster CRS.

## Raster / CRS

### Reproject raster

`raster.reproject` · version 1.0 · output: raster

Warp a raster into another CRS (GDAL warper with PROJ transformations).

Method and validation: [raster tools](scientific/raster-tools.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `raster` | raster | yes | Raster to reproject |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `target_crs` | string | *required* | Target CRS (e.g. EPSG:31983) |
| `resampling` | `nearest` \| `bilinear` \| `cubic` \| `average` \| `mode` | `"bilinear"` | Resampling kernel (use nearest/mode for categorical rasters) |
| `resolution` | number | — | Output pixel size in target CRS units (optional) |

References:

- GDAL/OGR contributors. GDAL/OGR Geospatial Data Abstraction software Library. https://gdal.org
- PROJ contributors (2024). PROJ coordinate transformation software library. https://proj.org

Limitations:

- Resampling alters values; use 'nearest' or 'mode' for categorical data.
- Datum transformations use the best PROJ pipeline available offline; grid-based shifts require PROJ grids installed.

## Raster / Terrain

### Aspect

`terrain.aspect` · version 1.0 · output: raster

Downslope azimuth in degrees clockwise from grid north (0-360). Flat cells are nodata.

Method and validation: [terrain derivatives](scientific/terrain-derivatives.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `dem` | raster | yes | Digital elevation model (projected CRS) |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `band` | integer | `1` | Elevation band |
| `z_factor` | number | `1.0` | Multiplier converting elevation units to horizontal CRS units (1 if both metres) |

References:

- Horn, B.K.P. (1981). Hill shading and the reflectance map. Proceedings of the IEEE, 69(1), 14-47.
- Burrough, P.A. & McDonnell, R.A. (1998). Principles of Geographical Information Systems. Oxford University Press.

Limitations:

- Requires a projected CRS with metric (or consistent) horizontal units; geographic (degree) grids are rejected.
- Elevation units are assumed equal to horizontal units multiplied by z_factor.
- Edge cells and cells adjacent to nodata are set to nodata.
- Assumes north-up grids (no rotation terms in the geotransform).

### Hillshade

`terrain.hillshade` · version 1.0 · output: raster

Analytical hillshading (Horn gradients, Burrough & McDonnell illumination). Output uint8 1-255, 0 = nodata.

Method and validation: [terrain derivatives](scientific/terrain-derivatives.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `dem` | raster | yes | Digital elevation model (projected CRS) |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `band` | integer | `1` | Elevation band |
| `z_factor` | number | `1.0` | Multiplier converting elevation units to horizontal CRS units (1 if both metres) |
| `azimuth` | number | `315.0` | Sun azimuth, degrees clockwise from north |
| `altitude` | number | `45.0` | Sun altitude above horizon, degrees |

References:

- Horn, B.K.P. (1981). Hill shading and the reflectance map. Proceedings of the IEEE, 69(1), 14-47.
- Burrough, P.A. & McDonnell, R.A. (1998). Principles of Geographical Information Systems. Oxford University Press.

Limitations:

- Requires a projected CRS with metric (or consistent) horizontal units; geographic (degree) grids are rejected.
- Elevation units are assumed equal to horizontal units multiplied by z_factor.
- Edge cells and cells adjacent to nodata are set to nodata.
- Assumes north-up grids (no rotation terms in the geotransform).

### Slope

`terrain.slope` · version 1.0 · output: raster

Slope from Horn (1981) gradients, in degrees or percent rise.

Method and validation: [terrain derivatives](scientific/terrain-derivatives.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `dem` | raster | yes | Digital elevation model (projected CRS) |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `band` | integer | `1` | Elevation band |
| `z_factor` | number | `1.0` | Multiplier converting elevation units to horizontal CRS units (1 if both metres) |
| `units` | `degrees` \| `percent` | `"degrees"` | Output units |

References:

- Horn, B.K.P. (1981). Hill shading and the reflectance map. Proceedings of the IEEE, 69(1), 14-47.
- Burrough, P.A. & McDonnell, R.A. (1998). Principles of Geographical Information Systems. Oxford University Press.

Limitations:

- Requires a projected CRS with metric (or consistent) horizontal units; geographic (degree) grids are rejected.
- Elevation units are assumed equal to horizontal units multiplied by z_factor.
- Edge cells and cells adjacent to nodata are set to nodata.
- Assumes north-up grids (no rotation terms in the geotransform).

## Vector / CRS

### Reproject vector layer

`vector.reproject` · version 1.0 · output: vector

Transform all feature coordinates into another CRS (PROJ). Attributes are preserved.

Method and validation: [crs and measurement](scientific/crs-and-measurement.md)

| Input | Kind | Required | Description |
|---|---|---|---|
| `layer` | vector | yes | Vector layer |

| Parameter | Type | Default | Description |
|---|---|---|---|
| `target_crs` | string | *required* | Target CRS (e.g. EPSG:31983) |

References:

- PROJ contributors (2024). PROJ coordinate transformation software library. https://proj.org

Limitations:

- Straight segments are transformed vertex by vertex (no densification).
