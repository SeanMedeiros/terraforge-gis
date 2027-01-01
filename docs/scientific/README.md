# Scientific reference

<!-- docs-header -->
[Documentation](../README.md) › Scientific reference

> How every scientific method in TerraForge GIS works, which conventions it uses, how it was validated and where its limits are.
<!-- /docs-header -->

Each page in this section documents one family of methods in the same order: the implementation (source files),
the conventions and their units, the method with its equations and references, the validation, and the
limitations. Use these pages to judge whether a result is fit for your purpose, and to cite the methods in reports.

## Principles

- **Nothing is guessed.** A missing CRS, an unstated dip convention, an unknown unit or an ambiguous sign
  convention stops the workflow with an explanation; it is never filled in silently. Every choice the user makes is
  recorded in the provenance of the result.
- **Raw data are never overwritten.** Imports keep the original file byte for byte with its SHA-256 checksum;
  corrections and processing write new datasets.
- **Every result is reproducible.** A processing run records its parameters, the operation version, the software
  and library versions, its inputs and outputs, and every warning. The lineage of any dataset can be inspected and
  exported as JSON.
- **Numbers are tested, not only code paths.** The tests compare results with analytic solutions, published
  reference values or independent software, with stated tolerances. Synthetic test data are always labelled as
  synthetic.
- **Limits are stated.** Every page and every processing operation lists what the method does not do.

## Methods

| Topic | What it covers | Main engines | Validation highlights |
|---|---|---|---|
| [Coordinate reference systems and measurement](crs-and-measurement.md) | CRS assignment versus transformation, map scale, geodesic distance and area | PROJ (pyproj), GeographicLib algorithms | UTM origin exact; round trips within 1e-6 m; meridian arc to 1 cm |
| [Terrain derivatives](terrain-derivatives.md) | Slope, aspect, hillshade | NumPy (Horn 1981) | Exact gradients and aspects on analytic planes; hillshade of flat ground = sin(altitude) |
| [Raster tools](raster-tools.md) | Calculator, clip, resample, contours, zonal and focal statistics, polygonise, mosaic, histogram matching, viewshed | Rasterio/GDAL, NumPy | Each tool against analytic grids; sandboxed expression engine |
| [Structural geology](structural-geology.md) | Orientation conventions, Fisher, eigen and Bingham statistics, Kamb contouring, stereonets | NumPy | Fisher recovery (mean within 0.5°); calibrated Kamb contours (random data 3σ ± 1σ) |
| [Drillholes](drillholes.md) | Tables and conventions, minimum-curvature desurvey, interval QC, downhole logs, compositing | NumPy, lasio, own DLIS reader | Desurvey against analytic arcs; accumulation balance on every composite run |
| [Grade statistics](grade-statistics.md) | Distributions, declustering, decile analysis and top-cuts, downhole variogram | NumPy, SciPy | Lognormal recovery (CV within 4 %); hand-computed deciles |
| [Variography](variography.md) | Directional variograms, variogram maps, rotation convention, fitting, saved versions | NumPy, SciPy | Recovery of known models from simulated Gaussian fields |
| [Block models by kriging](kriging.md) | OK/SK, change of support, uniform conditioning, indicator kriging, co-kriging, collocated co-kriging | NumPy, SciPy | Independent variogram-form solver to 1e-9; exactness at data; unbiasedness |
| [Cross-sections](cross-sections.md) | Section geometry, profiles, projected drillholes, apparent dips, vertical exaggeration, ties, fence diagrams | Shapely, NumPy | Profile of an analytic plane to 1e-3 m; projected-hole offsets against geometry |
| [3-D geological modelling](geomodel-3d.md) | Implicit potential-field models, constraints from project data, Monte Carlo uncertainty | GemPy | Analytic planes within 0.05 m; faulted horizon and unconformity; P(unit) against Φ(Δz/σ) |
| [Magnetics](magnetics.md) | Survey QC, gridding, wavenumber-domain operators, diurnal correction, levelling, continuation, IGRF-14 | NumPy, SciPy, PyAMG | Operators against analytic sphere fields (< 0.2 %); IGRF-14 against the IAGA/BGS program (< 0.01 nT) |
| [Gravity](gravity.md) | Drift and base ties, Earth tide, normal gravity, free-air, Bouguer and terrain corrections | NumPy | Normal gravity to TR8350.2; prism terrain against closed forms; synthetic model to 0.026 mGal |
| [Resistivity and IP](resistivity-ip.md) | Geometric factors, QC, 2.5-D inversion (smooth, blocky, DOI), time-lapse and 3-D inversion | SimPEG | Synthetic fault zone recovered on an independent finer mesh (17.6 vs 15 Ω·m) |
| [Electromagnetics](electromagnetics.md) | FDEM/TDEM apparent values, layered-earth kernel, 1-D inversion, airborne geometry and waveforms, LCI | SimPEG; own layered-earth kernel with libdlf Hankel filters | Kernel against SimPEG to 1e-6; vertical-dipole closed form to 1e-3; LCI derivatives to 1e-6 |
| [Radiometrics](radiometrics.md) | Spectra → K, eU, eTh (NASVD, backgrounds, stripping, height, sensitivities); window data registration, per-channel QC, air absorbed dose rate, ratios, ternary images | NumPy | Noise-free synthetic spectra within 1–3 %; NASVD noise reduction measured; IAEA (2003) coefficients; unit recovery on the synthetic survey |
| [Seismic](seismic.md) | SEG-Y import and georeferencing, display filters, processed copies, horizon picking and tracking, time–depth conversion | segyio, SciPy, NumPy | Band-pass removes a 3 Hz swell; AGC equalises 1/t decay; filtered SEG-Y round trip; tracked horizons against the true reflector times (RMS ≤ 1.3 ms); linear v(z) closed form against numerical integration; checkshot depths within ~1 m RMS |
| [Point clouds](pointcloud.md) | LAS/LAZ import, low-noise detection, ground classification, derived rasters | laspy, NumPy, SciPy | 60/60 outliers and 99.998 % ground on the synthetic tile; DTM RMSE 2.2 cm |

The inputs, parameters and limitations of each processing operation are listed in the
[processing operations reference](../processing-operations.md).

## Citing the methods

Each page ends with the references of the methods it implements. When a result produced by TerraForge GIS is
published, cite both the method's original reference and the version of TerraForge GIS that produced it (see
[Citing](../../README.md#citing)); the processing history of the result gives the exact version and parameters.
