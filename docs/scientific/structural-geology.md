# Structural geology: conventions, conversions, statistics, stereonets

Implementation:
- `backend/terraforge/geology/orientation.py` (mathematics)
- `backend/terraforge/api/geology.py` (API)
- `frontend/src/components/StructuralPanel.tsx`, `frontend/src/utils/stereo.ts`

Tests:
- `backend/tests/test_orientation.py` (37 reference cases)
- `backend/tests/test_geology_api.py`
- `frontend/src/utils/stereo.test.ts`

## Conventions (explicit, never inferred)

| Quantity | Definition |
|---|---|
| Azimuth | degrees clockwise from the reference north of the measurement, [0, 360). The reference (true, magnetic or grid north) is a separate attribute (`azimuth_reference`). |
| Plane | stored as **dip direction / dip**; dip in [0, 90] |
| Strike | accepted only as **right-hand rule** (dip direction = strike + 90°) or in **quadrant notation with the dip quadrant** |
| Line | **trend / plunge**; plunge positive downwards, [0, 90] |
| Pole of a plane | lower hemisphere: trend = dd + 180°, plunge = 90° − dip |
| Rake (pitch) | angle in the plane from the RHR strike direction towards the dip direction, [0, 180] |
| Vectors | North-East-Down frame; axial data reduced to the lower hemisphere |

### Accepted plane notations (orientation converter / `parse_plane`)

| Example | Meaning |
|---|---|
| `N30E 45SE`, `N30E/45SE` | quadrant strike + dip with quadrant → dd 120 / 45 |
| `030/45SE`, `210/45SE` | strike azimuth (either end) + dip quadrant → dd 120 / 45 |
| `dd:120/45` | dip direction / dip |
| `rhr:030/45` | right-hand-rule strike / dip |
| `030/45` | **rejected as ambiguous** |
| `N30E 45NE` | **rejected**: dip quadrant inconsistent with strike |

- The dip quadrant must select one strike normal. A diagonal quadrant is a 90° sector; a cardinal letter is a half circle.
- Azimuths referenced to magnetic north are not corrected unless you request it explicitly.
  - When you do, the per-record `magnetic_declination` (east positive) is added.
  - Otherwise the stereonet reports how many magnetic azimuths were plotted uncorrected.

## Derived quantities

- **Line from rake.** v = cos r · s + sin r · d, where s is the strike direction and d the dip vector. Reference: plunge = asin(sin r · sin δ); tan(trend − strike) = tan r · cos δ.
- **Plane intersection.** The cross product of the plane normals (e.g. a β-axis from two limbs).
- **Apparent dip.** tan α = tan δ · cos(β − dd), signed.

## Statistics

- **Fisher (1953)** for axial data, after aligning the vectors with the principal eigenvector:
  - mean vector;
  - R and R̄ = R/N;
  - κ ≈ (N − 1)/(N − R);
  - α95: cos α95 = 1 − (N − R)/R · [(1/0.05)^(1/(N−1)) − 1].
  - For poles, the mean pole is reported together with its plane.
  - The Fisher model assumes a unimodal, rotationally symmetric distribution. Inspect the stereonet before interpreting κ and α95.
- **Orientation tensor and Woodcock (1977).** T = (1/N) Σ vvᵀ with eigenvalues S1 ≥ S2 ≥ S3 (summing to 1).
  - K = ln(S1/S2)/ln(S2/S3): K > 1 means a cluster, K < 1 a girdle. A perfect girdle gives K = 0; a perfect cluster gives K = ∞.
  - C = ln(S1/S3) measures fabric strength.
- **Best-fit girdle and π-axis.** For poles to planes, the eigenvector e3 is the pole of the best-fit great circle, i.e. the cylindrical fold-axis estimate. It is only meaningful for girdle fabrics, so the UI dims it when K > 1.
- **Rose diagrams.**
  - Strike and trend are treated as axial: data are folded into [0, 180) and the bins mirrored. Dip directions are plotted as directions over 360°.
  - Petal radius ∝ √count, so petal area is proportional to frequency.

## Projections (lower hemisphere)

| Net | Radius of a line with plunge p (primitive radius R) |
|---|---|
| Equal-area (Lambert / Schmidt) | r = R·√2·sin((90° − p)/2) |
| Equal-angle (stereographic / Wulff) | r = R·tan((90° − p)/2) |

A test checks the equal-area property statistically: 200 000 uniformly distributed directions put 25 % ± 0.5 % of points inside half the primitive radius.

## Validation summary

- Every conversion has reference values, and ambiguous or invalid notations are rejected.
- The rake case uses the closed-form expressions above (to 1e-10). Plane intersection uses a symmetric reference case.
- The great-circle points lie in their plane (to 1e-9).
- The vMF recovery test samples 4000 vectors with κ = 50 using Wood's (1994) sampler. The recovered mean is within 0.5°, κ within 6 %, and α95 within 10 % of 140/√(κN).
- A perfect girdle recovers its axis as e3 (to 1e-6°) with K < 0.2.
- API stereonet statistics equal an independent computation from the source file.
- The synthetic lineations were built with a rake of 75° in their foliation planes. Their mean lies within 6° of the mean foliation plane, with a recovered rake of 75 ± 10°.

## Limitations

- Density contouring (Kamb, 1 % area) is not yet implemented.
- Bingham statistics and confidence regions for the eigenvectors are not yet implemented.
- Facing and younging is stored, but overturned bedding has no dedicated symbol yet.

## References

- Allmendinger, R.W., Cardozo, N., Fisher, D.M. (2012). *Structural Geology Algorithms: Vectors and Tensors*. CUP.
- Fisher, R.A. (1953). Dispersion on a sphere. *Proc. R. Soc. A* 217, 295–305.
- Fisher, N.I., Lewis, T., Embleton, B.J.J. (1987). *Statistical Analysis of Spherical Data*. CUP.
- Ragan, D.M. (2009). *Structural Geology: An Introduction to Geometrical Techniques*, 4th ed. CUP.
- Wood, A.T.A. (1994). Simulation of the von Mises Fisher distribution. *Comm. Stat. Sim. Comp.* 23, 157–164.
- Woodcock, N.H. (1977). Specification of fabric shapes using an eigenvalue method. *GSA Bull.* 88, 1231–1236.
