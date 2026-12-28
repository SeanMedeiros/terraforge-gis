# Structural geology: conventions, conversions, statistics, stereonets

<!-- docs-header -->
[Documentation](../README.md) › [Scientific reference](README.md)

> Orientation conventions and conversions, orientation statistics (Fisher, eigen, Bingham), density contouring and stereonet projections.
<!-- /docs-header -->

<!-- toc -->
**Contents**

- [Conventions (explicit, never inferred)](#conventions-explicit-never-inferred)
- [Derived quantities](#derived-quantities)
- [Statistics](#statistics)
- [Density contouring (Kamb)](#density-contouring-kamb)
- [Bingham statistics and eigenvector confidence regions](#bingham-statistics-and-eigenvector-confidence-regions)
- [Projections (lower hemisphere)](#projections-lower-hemisphere)
- [Validation summary](#validation-summary)
- [Limitations](#limitations)
- [References](#references)
<!-- /toc -->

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

## Density contouring (Kamb)

Densities are computed on a 101 × 101 grid over the projected net and contoured by marching squares. Grid nodes
just outside the primitive circle map to upper-hemisphere directions, which for axial data are the antipodes, so
contours stay continuous across the rim. Distances are axial: |cos ψ| between node and datum.

**Methods**:
- **Kamb (1959), counting cone.** Count the axes within half-apex angle θ of each node. For n axes the cone covers
  the fraction A = 1 − cos θ of the sphere, and the count under uniformity is binomial (n, A). Kamb chose A so that
  the expected count is 3 standard deviations: nA = 3·√(nA(1 − A)), hence A = 9/(n + 9). The density is the count
  divided by σ = √(nA(1 − A)).
- **Exponential Kamb (Vollmer 1995).** The cone is replaced by the smooth weight exp(f(|cos ψ| − 1)) with
  f = 2(1 + n/9). Under uniformity its mean is n/f and its standard deviation √(n(f/2 − 1))/f, so the density is
  scaled the same way. This gives smoother contours without the cone's step edges.

**Units**:
- **σ (default)**: randomly oriented data average **3σ with a standard deviation of 1σ** at every node, so
  (value − 3) is a per-node z-score. Default contours are at 2σ intervals (2, 4, 6 …).
- **MUD** (multiples of uniform density) = σ value / 3, with 1 = uniform; default contours at 1, 2, 3 …

The significance multiplier (3) can be changed, and custom levels can be given.

**Caveats**:
- Values are per node. They are not corrected for the many nodes tested, so isolated 5σ highs in small datasets can
  arise by chance.
- With fewer than 25 measurements, the API warns that contours are not statistically meaningful.

**Validation** (`tests/test_kamb.py`):
- **Calibration**: 600 random datasets of 250 axes give a mean of 3.0 ± 0.12 and a standard deviation of
  1.0 ± 0.08, at three nodes, for both methods; 4.0 ± 0.15 with the multiplier 4.
- **Exact count**: for n = 100 the counting half-angle is acos(100/109) = 23.43°; 10 axes inside the cone (one
  stored as its antipode) give exactly 10/σ.
- **Fisher sample** (n = 2000, κ = 50): the count in the cone at the true mean matches the Fisher prediction
  n·(e^κ − e^{κ cos θ})/(e^κ − e^{−κ}) within 4√E. The density maximum lies within 2.5° of the true mean for both
  methods.
- **Contours**: densities recomputed at the contour vertices equal the level within 5 % (grid interpolation only).
- **Rim continuity**: antipodal points on the rim have identical densities.

## Bingham statistics and eigenvector confidence regions

The Bingham distribution, with density proportional to exp(k1 x1² + k2 x2²) in the frame of its axes (k1 ≤ k2 ≤
k3 = 0), describes axial data from clusters to girdles (Bingham 1974).

- **Fit:** the axes are the eigenvectors of the orientation tensor; the concentrations are the maximum-likelihood
  solution of E[x1²] = τ1, E[x2²] = τ2 (τ = normalised eigenvalues, ascending). The normalising constant and the
  moments are computed with the angular integral in closed form (modified Bessel functions I0, I1) and Gauss–Legendre
  quadrature over the colatitude; the convex negative log-likelihood is minimised.
- **Confidence regions:** for eigenvector i, the angular standard deviation toward eigenvector j is
  √(1 / (2n (k_i − k_j)(τ_i − τ_j))); the 95 % region is the ellipse with these semi-axes times √χ²₂(0.95) = 2.448
  (Bingham 1974; Fisher, Lewis & Embleton 1987, §6.3). For the principal axis this is the formula PmagPy's
  `dobingham` uses. A region wider than 90° is reported as undefined: the axes spanning a perfect girdle, or the
  minor axes of a symmetric cluster, are not determined.
- **On the stereonet** only the region of the axis that defines the fabric is drawn (Woodcock K > 1: the cluster's
  principal axis; K < 1: the girdle pole, i.e. the π-axis of folded layers). The table lists all three.
- **Validation:**
  - the concentrations equal the Mardia & Zemroch (1977) table (as reproduced in PmagPy) at 8 nodes, to the 3
    decimals of the table;
  - in a Monte Carlo test (400 samples of 60 orientations drawn by rejection from Bingham distributions of known
    axes), the 95 % region contains the true axis 94.75 % (cluster, principal axis) and 95.0 % (girdle pole) of the
    time;
  - concentrations are recovered within 10 % from 2000 orientations; the ellipse boundary is at the stated
    semi-angles.
- **Limitation:** large-sample theory: with few orientations (n < 20) the regions are approximate.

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

- Schmidt 1 %-area counting is not offered: its fixed area ignores sample size, which Kamb's method accounts for.
- Overturned bedding has its own map symbol (from the facing attribute); "overturned more than 180°" and "top known from local features" variants of the FGDC standard are not distinguished.

## References

- Allmendinger, R.W., Cardozo, N., Fisher, D.M. (2012). *Structural Geology Algorithms: Vectors and Tensors*. CUP.
- Bingham, C. (1974). An antipodally symmetric distribution on the sphere. *Annals of Statistics* 2(6), 1201–1225.
- Fisher, N.I., Lewis, T., Embleton, B.J.J. (1987). *Statistical Analysis of Spherical Data*. CUP.
- Fisher, R.A. (1953). Dispersion on a sphere. *Proc. R. Soc. A* 217, 295–305.
- Mardia, K.V. & Zemroch, P.J. (1977). Table of maximum likelihood estimates for the Bingham distribution.
  *J. Statist. Comput. Simul.* 6, 29–34.
- Fisher, N.I., Lewis, T., Embleton, B.J.J. (1987). *Statistical Analysis of Spherical Data*. CUP.
- Kamb, W.B. (1959). Ice petrofabric observations from Blue Glacier, Washington, in relation to theory and experiment. *J. Geophys. Res.* 64, 1891–1909.
- Ragan, D.M. (2009). *Structural Geology: An Introduction to Geometrical Techniques*, 4th ed. CUP.
- Wood, A.T.A. (1994). Simulation of the von Mises Fisher distribution. *Comm. Stat. Sim. Comp.* 23, 157–164.
- Vollmer, F.W. (1995). C program for automatic contouring of spherical orientation data using a modified Kamb method. *Computers & Geosciences* 21, 31–49.
- Woodcock, N.H. (1977). Specification of fabric shapes using an eigenvalue method. *GSA Bull.* 88, 1231–1236.
