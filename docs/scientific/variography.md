# 3-D variography (directional variograms, maps, model fitting)

<!-- docs-header -->
[Documentation](../README.md) › [Scientific reference](README.md)

> Experimental directional variograms, variogram maps, the rotation convention, model fitting and saved model versions.
<!-- /docs-header -->

<!-- toc -->
**Contents**

- [Data](#data)
- [Conventions](#conventions)
- [Experimental directional variogram](#experimental-directional-variogram)
- [Variogram map](#variogram-map)
- [Fitting](#fitting)
- [Saved models (versions)](#saved-models-versions)
- [Validation](#validation)
- [Limitations](#limitations)
- [References](#references)
<!-- /toc -->

Drillhole panel ▸ *Variography…*. Implementation: `terraforge/geology/variography.py`. A TypeScript mirror for
instant curves lives in `frontend/src/utils/variography.ts` and is cross-checked against the backend in tests.

## Data

- **Values** are taken from any numeric interval field (samples or, preferably, composites), for one domain value or
  all values.
  - Value handling is the same as in grade statistics: below detection as DL/2, `>x` counted, text excluded.
  - An optional top-cut is applied.
  - Domains come from any categorical field (the `domain` field of a composite table, or by majority overlap with
    another table).
- **Locations** are the interval centres, at mid-depth, on the minimum-curvature desurveyed trace, in the dataset
  CRS.
- The data summary (n, holes, mean, variance) is shown and stored with the model.

## Conventions

- **Coordinates**: x = east, y = north, z = up.
- **Direction**: (azimuth clockwise from north, dip below the horizontal, positive down).
- **Ellipsoid rotation** — three angles:
  - **azimuth** α of the major axis;
  - **dip** β of the major axis (positive down);
  - **rake** θ: rotation of the other two axes about the major axis. With θ = 0 the semi-major axis is horizontal
    at α + 90°; positive θ makes its α + 90° end dip.
  - The minor axis is semi × major. All angles zero: major = north, semi = east, minor = up.
  - The axis directions are always reported (and stored) alongside the angles.
- **Anisotropic distance**: h' = √Σ (h·u_k / a_k)².

**Structures** (sill c, practical range a, r = h'):

| Type | γ |
|---|---|
| Spherical | c (1.5 r − 0.5 r³) for r ≤ 1, then c |
| Exponential | c (1 − e^{−3r}) |
| Gaussian | c (1 − e^{−3r²}) |

- The exponential and Gaussian structures reach 95 % of c at r = 1.
- The nugget applies for h > 0.
- A model has up to 3 structures sharing the rotation.

## Experimental directional variogram

γ(h_k) = Σ (z_i − z_j)² / 2N(h_k) over pairs whose separation vector h satisfies all of:
- the angle to ±d is ≤ the angular tolerance;
- the perpendicular distance to the direction line is ≤ the bandwidth (optional);
- |h| is in [kΔ − tΔ, kΔ + tΔ] (lag tolerance t ≤ 0.5).

Pairs can be restricted to *between holes* or *within holes*. The default lag is the median spacing of consecutive
intervals along the holes, i.e. the composite length. *Model axes* sets the three directions to the axes of the
current rotation.

## Variogram map

γ on a (2n+1)² grid of lag vectors in a plane: horizontal, vertical N–S, vertical E–W, or the major–semi,
major–minor and semi–minor planes of the model.
- A pair falls in the cell containing its separation, and in the mirror cell, when it lies within the plane
  tolerance.
- The model range ellipse of each structure is drawn in the same plane. Elongated low-γ zones show the direction of
  greatest continuity, which guides the choice of rotation.

## Fitting

**Method**: weighted least squares over all directional points with at least `min pairs` pairs (default 10). The
weights are N(h), or N(h)/γ(h)² (Cressie 1985, three iterations).

**What is fitted**:
- the nugget, the sill of each structure and its three ranges; each group can be fixed;
- the rotation and the structure types are the user's choice, guided by the maps and the geology, and are not fitted;
- **identifiability**: a range is fitted only if an experimental point lies within 45° of that axis. Otherwise it
  keeps its value and a warning says so.

**Warnings**:
- a parameter that ends at its upper bound (sills and nugget: 10 × max γ̂; ranges: 20 × the largest lag) means the
  variogram does not level off within the lags, so sill and range are not determined;
- a total sill outside 0.5–1.5 × the data variance.

**Reported**: the weighted RMSE, absolute and relative to max γ̂.

## Saved models (versions)

- Each save creates a new **version** under the model's name, in the `variogram_models` table (migration 0011).
  Earlier versions are never overwritten.
- A version stores:
  - the data source (dataset, table, field, domain, value handling, top-cut);
  - the model with its axis vectors;
  - the experimental variograms and their parameters;
  - the fit settings, statistics and warnings;
  - notes, the author and the software version.
- Any version can be loaded again or deleted on its own.

## Validation

`tests/test_variography.py`, `frontend/src/utils/variography.test.ts`:

- **Rotation convention**:
  - orthonormal axes;
  - zero angles give N/E/up;
  - positive rake makes the semi axis dip;
  - azimuth and dip round-trip.
- **Models**:
  - each structure reaches its sill at the range along each rotated axis and not before;
  - spherical at half range;
  - exponential and Gaussian reach 95 % at the practical range;
  - zero at h = 0, nugget above;
  - nested sills add up.
- **Exact experimental cases**: on a lattice with z = x,
  - γ = h²/2 along east and 0 along north and down;
  - pair counts (n − k)·n²;
  - the effect of angular tolerance and bandwidth on a single pair;
  - the hole restrictions.
- **Variogram map**: exact on z = x, symmetric, empty centre.
- **Simulated Gaussian fields with a known model** (Cholesky, 1331 points, 40 realisations, nugget 0.1 + spherical
  0.9 with ranges 70/35/20 m):
  - the pooled experimental variograms follow the true model within 0.1 (finite-domain bias);
  - a fit from a wrong start (nugget 0.3, ranges 40) recovers the nugget ±0.07, the sill ±0.15 and each range ±25 %.
- **Rotated model** (40/25/15°, exponential 90/40/25): exact recovery of the ranges along its axes.
- **Identifiability and warnings**:
  - with one direction, the other ranges are held and reported;
  - a linear variogram triggers the bound and sill-ratio warnings.
- **TypeScript mirror**: the same axes and γ as the backend to 1e-9 / 1e-12.
- **API and E2E**:
  - experimental variograms and map on the synthetic drillholes;
  - fit and evaluation;
  - versioned saving (v1, v2, earlier version unchanged, delete one version).

## Limitations

- Traditional (semi)variogram only: no correlograms, pairwise-relative or normal-score variograms, and no
  transformation back.
- The rotation is not fitted, and all structures share one rotation.
- The variogram map does not account for drillhole clustering; the omnidirectional points mix directions when the
  tolerance is wide.
- Sparse data (as in the synthetic project, with few holes per domain) cannot constrain 3-D anisotropy: the fit says
  so but cannot fix it.
- The saved models are used by block-model kriging ([kriging.md](kriging.md)); survey data are kriged in 2-D by the
  gridding operation ([magnetics.md](magnetics.md#ordinary-kriging)).

## References

- Isaaks, E.H., Srivastava, R.M. (1989). *An Introduction to Applied Geostatistics*, ch. 7 and 16. Oxford University Press.
- Deutsch, C.V., Journel, A.G. (1998). *GSLIB*, 2nd ed., §II.3 (gamv, vmodel, rotation matrices). Oxford University Press.
- Cressie, N. (1985). Fitting variogram models by weighted least squares. *Mathematical Geology* 17, 563–586.
- Chilès, J.-P., Delfiner, P. (2012). *Geostatistics: Modeling Spatial Uncertainty*, 2nd ed., ch. 2. Wiley.
