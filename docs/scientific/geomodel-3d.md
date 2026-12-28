# 3-D implicit geological modelling

<!-- docs-header -->
[Documentation](../README.md) › [Scientific reference](README.md)

> 3-D implicit geological modelling with GemPy: conventions, constraints taken from project data, outputs, validation and Monte Carlo uncertainty.
<!-- /docs-header -->

<!-- toc -->
**Contents**

- [Engine](#engine)
- [Conventions](#conventions)
- [Constraints collected from project data](#constraints-collected-from-project-data)
- [Outputs](#outputs)
- [Validation](#validation)
- [Uncertainty (Monte Carlo, information entropy)](#uncertainty-monte-carlo-information-entropy)
- [Limitations](#limitations)
- [References](#references)
<!-- /toc -->

Implementation:
- `backend/terraforge/geology/model3d.py`: GemPy adapter, surface extraction, exporters (no database);
- `backend/terraforge/services/geomodel.py`: model specification and collection of constraints from project data;
- the `geomodel.compute` operation;
- `api/geomodel.py`: defaults, preview, scene, block, downloads;
- UI: `frontend/src/components/GeoModel.tsx` (builder, panel, three.js viewer).

Tests:
- `tests/test_model3d.py`: analytic cases;
- `tests/test_geomodel_api.py`: demo data, including consistency with the input map;
- E2E `test_geomodel_workflow`.

## Engine

**GemPy 2026.0.3** (EUPL-1.2), NumPy backend, dense regular grid. Each structural series is a scalar potential field interpolated by universal co-kriging (Lajaunie et al. 1997):
- interface points of one surface share a value of the field;
- orientations constrain its gradient.

Series relations:

| Relation | Effect |
|---|---|
| Erode | Truncates every older series. |
| Onlap | Is truncated by the older surface it rests on. |
| Fault | Offsets every stratigraphic series below it in the pile (infinite faults). |

The model is a **deterministic interpolation**: the geometry away from data is controlled by the kriging drift and
covariance. It is an interpretation and is labelled `interpreted`. Its sensitivity to the input uncertainties can be
quantified by Monte Carlo (see *Uncertainty* below).

**Weight cache.** gempy_engine saves the interpolation weights of each computation as pickle files in
`<temporary directory>/gempy_cache`, a folder shared by all users of the computer. On Linux and macOS with several
users the folder belongs to whoever created it first, and everyone else's computations failed (permission denied, up to
0.42.0); the files were also readable by all. Since 0.42.1 TerraForge points that cache to a private folder of its data
directory (`<data dir>/cache/gempy`, permissions 0700) and pins GemPy's in-memory cache mode, so the files are never read
back from disk (a pickle placed there by someone else would otherwise run their code).

## Conventions

| Item | Convention |
|---|---|
| Pile | Series youngest first; units youngest first within a series. Faults are separate series placed above the series they offset. |
| Interface points | Points of unit *U* mark the **base** of *U*. The volume above takes the name *U*; the basement is below the oldest surface. |
| Orientations | Planes as dip direction/dip (or right-hand-rule strike/dip). True-north azimuths are converted to grid azimuths with the local meridian convergence (computed numerically, as for cross-sections). Gradient = upward normal n = (sin δ sin θ, sin δ cos θ, cos δ); reversed for records flagged overturned. |
| Lithology ids | 0 = air (cell centre above the DEM), then units in pile order, then basement. |
| CRS | The model is built in the DEM's projected CRS; other sources are transformed into it. |

## Constraints collected from project data

| Source | Rule |
|---|---|
| Mapped unit polygons | Shared boundaries between polygons of two units in the pile are sampled at the chosen spacing. Each point goes on the base of the **younger** unit, at the DEM elevation. Units not in the pile are ignored and listed. |
| Contact lines / points | Explicit unit (field or fixed). Elevation from the DEM or a z field. |
| Structural measurements | Filtered by attribute (e.g. foliation, bedding) and assigned explicitly to one surface. The unit is never guessed. |
| Drillholes | Desurveyed (minimum curvature). A change of mapped unit down the hole gives a point on the base of the younger unit. A logging gap puts the contact mid-gap, with a warning. Contacts with the older unit above are counted as possibly overturned. |
| Section interpretation | Interpreted contact, horizon or fault lines whose property names a model surface, converted to x, y, z. |
| Fault traces | Points along the trace at the DEM elevation. The orientation comes from the dip and dip direction (fixed or per feature). |

**Preview.** Before computing, *Check constraints* runs exactly the same collection and the engine's pre-checks. It refuses:
- a series without orientations;
- a surface with fewer than 2 points;
- a fault placed below the series it should offset;
- too many cells.

It warns about:
- fewer than 5 points on a surface;
- interface points collinear in map view;
- fewer than 3 orientations in a series.

Every constraint keeps its source label. `inputs.json` lists the exact points and orientations used.

## Outputs

- **Model dataset** (`kind = geomodel`):
  - lithology block (`model.npz`), with the scalar fields;
  - surfaces (`surfaces.json`, Wavefront `surfaces.obj` in model coordinates);
  - VTK `model.vti` (cell data `lithology`, opens in ParaView);
  - `inputs.json`;
  - metadata: specification, constraint counts, warnings, assumptions, engine versions.
- **Modelled geological map** (vector): unit of the highest solid cell in every column, polygonised at the model cell size.
- **Provenance**: the job's input list includes every source dataset.

### Surfaces

Surfaces are extracted by marching cubes (Lewiner et al. 2003) on each series' scalar field, at the field value of the interface. The extraction works as follows:
- it runs separately inside every fault block;
- it is confined to a neighbourhood of the contact in the computed block;
- triangles are kept only where their centroid cell holds that unit or an older one.

As a result, surfaces stop at unconformities, faults and the topography, and no triangle bridges a fault.

## Validation

| Case | Result |
|---|---|
| Two dipping planes (slope 0.2) | Surfaces within 0.05 m of the true planes on a 1 km model. Area within 1 % of the analytic area (no holes). Every block cell clear of the planes carries the correct unit. |
| 63° interface | Within 0.5 m; area within 1 %. |
| Flat topography over the planes | Cells above the ground are air. The geological map shows the correct unit on each side of the outcrop. |
| Faulted horizon (100 m throw on a vertical fault) | Horizon at −200 m and −300 m on each side (±1 cell). No surface triangle spans the throw. Fault surface within 1 m of x = 500. |
| Erosional unconformity | The cover occupies everything above it. The older dipping surface is truncated at the unconformity and stays within 1 m of its plane below. |
| Demo data | Built from the mapped contacts and 41 foliation/bedding measurements, the modelled geological map agrees with the input map at 97 % of 1 440 random points (granite excluded; 312 m cells). |
| Drillhole contact | A constructed vertical hole with Pmv over Pms at 50 m gives one point on the base of Pmv at collar − 50 m. |

## Uncertainty (Monte Carlo, information entropy)

Operation `geomodel.uncertainty` (Wellmann & Regenauer-Lieb 2012; de la Varga et al. 2019). It recomputes a stored
model n times from its exact constraints (`inputs.json`), each time with independent Gaussian perturbations of the
data. Because the constraints come from `inputs.json`, the uncertainty refers to precisely the data the model was
built from.

**Perturbations**:

| Data | Perturbation |
|---|---|
| Interface points | z += N(0, σ_z), x and y += N(0, σ_xy). σ is set **per source class**: all drillholes, all sections, and each other source by name (e.g. *Geological units* for mapped contacts). Precise drillhole contacts and contacts traced on a map can therefore be given different uncertainties. |
| Orientations | The pole is tilted by an isotropic Gaussian in its tangent plane, each component N(0, σ). The dip then has standard deviation ≈ σ, and the angle between the true and perturbed pole follows a Rayleigh distribution (RMS = σ√2). |
| Kept fixed | Topography, extent, stratigraphic pile and fault relations. |

**Results per cell**:
- the probability P(unit) = frequency over the realisations;
- the most probable unit;
- the **Shannon entropy** H = −Σ p log2 p, in bits: 0 when all realisations agree, at most log2(K) for K units.

**Results per model**:
- mean entropy, the fraction of cells with any disagreement, the fraction whose most probable unit is below 90 %,
  and agreement of the most probable unit with the reference model;
- unit volumes: reference, mean ± SD and the 5–95 % range;
- a GeoTIFF of the entropy of the highest solid cell of each column, i.e. where the modelled geological map is
  uncertain.

The recomputed reference is compared with the stored model; constraints are stored rounded to 1 mm, and agreement
below 99.5 % of cells is reported as a warning. The seed is recorded, so a run can be reproduced exactly. Cell
probabilities carry a Monte Carlo error of at most 0.5/√n (±0.09 for n = 30).

**Validation** (`tests/test_uncertainty.py`):
- **Exact reference.** Implicit interpolation honours every interface point. In the column through a point, the
  modelled contact is therefore z_true + ε with ε ~ N(0, σ), and P(unit above) at height Δz must equal Φ(Δz/σ).
  For 120 realisations and σ = 20 m, every cell within ±44 m of the contact agrees with Φ(Δz/σ) within 3.5 standard
  errors.
- **Entropy**: equals the binary entropy of P for a two-unit model; it is zero far from the contact inside the data
  area. Near the model corners (extrapolation) it is not zero, as expected.
- **Volumes**: the mean volume is unbiased (within 3 %), and the reference lies inside the 5–95 % range.
- **Determinism**: zero standard deviations give zero entropy everywhere, and identical seeds give identical results.
- **Perturbation statistics** (20 000 draws): σ applies per source class only; dip SD ≈ σ (±8 %); pole RMS angle =
  σ√2 (±5 %).
- **Through the API**: probabilities sum to 1, air is excluded, the reference matches the stored model in > 99.5 %
  of cells, and the lineage records the run.

## Limitations

- **Uncertainty**:
  - independent errors only: correlated or systematic errors (e.g. a DEM offset shifting every mapped contact) are
    not modelled;
  - the pile, faults and topography are fixed;
  - the realisations are not conditioned on geophysics or other data (no Bayesian inference).
- Intrusions, dykes and finite faults are not represented as such. In the demo, the granite is left out of the pile and the model says so.
- Contact elevations from the DEM inherit its accuracy.
- The orientations' polarity assumes upright beds unless flagged.
- Resolution is limited to 160 cells per axis and 1.5 million cells. The geological map is as coarse as the model cells.
- Fault–fault relations other than "older faults are offset by younger ones" are not exposed yet.

## References

- Lajaunie, C., Courrioux, G., Manuel, L. (1997). Foliation fields and 3D cartography in geology: principles of a method based on potential interpolation. *Mathematical Geology* 29(4), 571–584.
- de la Varga, M., Schaaf, A., Wellmann, F. (2019). GemPy 1.0: open-source stochastic geological modeling and inversion. *Geoscientific Model Development* 12, 1–32.
- Wellmann, J.F., Regenauer-Lieb, K. (2012). Uncertainties have a meaning: information entropy as a quality measure for 3-D geological models. *Tectonophysics* 526–529, 207–216.
- Shannon, C.E. (1948). A mathematical theory of communication. *Bell System Technical Journal* 27, 379–423.
- Lewiner, T., Lopes, H., Vieira, A.W., Tavares, G. (2003). Efficient implementation of Marching Cubes' cases with topological guarantees. *Journal of Graphics Tools* 8(2), 1–15.
