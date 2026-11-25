# 3-D implicit geological modelling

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

The model is a **deterministic interpolation**:
- no stochastic simulation;
- uncertainty is not quantified;
- the geometry away from data is controlled by the kriging drift and covariance. It is an interpretation and is labelled `interpreted`.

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

## Limitations

- No uncertainty quantification or stochastic realisations.
- Intrusions, dykes and finite faults are not represented as such. In the demo, the granite is left out of the pile and the model says so.
- Contact elevations from the DEM inherit its accuracy.
- The orientations' polarity assumes upright beds unless flagged.
- Resolution is limited to 160 cells per axis and 1.5 million cells. The geological map is as coarse as the model cells.
- Fault–fault relations other than "older faults are offset by younger ones" are not exposed yet.

## References

- Lajaunie, C., Courrioux, G., Manuel, L. (1997). Foliation fields and 3D cartography in geology: principles of a method based on potential interpolation. *Mathematical Geology* 29(4), 571–584.
- de la Varga, M., Schaaf, A., Wellmann, F. (2019). GemPy 1.0: open-source stochastic geological modeling and inversion. *Geoscientific Model Development* 12, 1–32.
- Lewiner, T., Lopes, H., Vieira, A.W., Tavares, G. (2003). Efficient implementation of Marching Cubes' cases with topological guarantees. *Journal of Graphics Tools* 8(2), 1–15.
