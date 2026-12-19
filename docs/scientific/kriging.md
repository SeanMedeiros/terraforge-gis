# Block models by kriging

Drillhole panel ▸ *Block model…*: operation `blockmodel.krige`. Engine: `terraforge/geology/kriging.py`.

## Inputs

- **A saved variogram model (one version).** The data are taken from the variogram's source: table (usually
  composites), field, domain value, value handling and top-cut. The estimate therefore uses exactly the data the
  variography was done on.
- **Optionally, a 3-D geological model and a list of its units.** Only blocks whose centre lies in a model cell of
  those units are estimated (nearest model cell). This is how a lithological domain is enforced on the blocks.
- **The block grid:** a regular, non-rotated grid with block size dx × dy × dz. Its extent is the data extent plus
  padding, or given explicitly. At most 2 million blocks in total and 400 000 to estimate.

## Method

**Covariance**: C(h) = C(0) − γ(h), with C(0) = total sill. The nugget enters only at zero separation (GSLIB
convention). Anisotropy and rotation follow the variography convention (`docs/scientific/variography.md`).

**Block discretisation**: nd_x × nd_y × nd_z points at the centres of equal sub-cells (default 3 × 3 × 2).
- Point-to-block covariance: the mean over the discretisation points.
- Block variance C̄(V,V): the mean over all pairs, including k = l. This biases coarse discretisations upwards;
  for example, +3 % for 4 × 4 × 2 in the test case, falling below 1 % at 12 × 12 × 6.

**Systems**:
- Ordinary kriging (OK): [C 1; 1ᵀ 0][λ; μ] = [c̄; 1], with σ²_OK = C̄(V,V) − λᵀc̄ − μ.
- Simple kriging (SK) with mean m: Cλ = c̄, with σ²_SK = C̄(V,V) − λᵀc̄. The default m is the data mean. With
  **Decluster the data** it is the length-weighted, cell-declustered mean (see
  [grade-statistics.md](grade-statistics.md#declustering)); the cell size is given or searched for the minimum mean.

**Search**:
- Ellipsoid with ranges r1, r2, r3; by default the ranges of the longest variogram structure, in the variogram's
  rotation (both can be changed).
- The nearest samples are taken by anisotropic distance, at most `max_per_hole` per hole, up to `max_samples`.
- Blocks with fewer than `min_samples` in the ellipsoid are not estimated; they are never extrapolated beyond the
  search.
- **Octant search** (GSLIB kt3d `noct`):
  - The ellipsoid is divided into eight octants along its own axes: the signs of the three coordinates in
    search-ellipsoid units, with a sample on an axis plane counted on the positive side.
  - `max_per_octant` takes at most that many samples from each octant, nearest first, together with the per-hole
    limit. A block is then not estimated from one crowded side only.
  - `min_octants` estimates a block only when its samples occupy at least that many octants. Blocks beside or
    beyond the drilling, with all their samples on one side, stay unestimated and are counted separately in the
    statistics and warnings.
  - Up to 8 × `max_samples` nearest candidates are examined, so a full octant does not hide samples further away
    in empty ones.

**Per-block outputs**:
- estimate and kriging variance;
- **slope of regression** cov(Z_V, Z*)/var(Z*) = λᵀc̄ / λᵀCλ (1 = conditionally unbiased);
- **kriging efficiency** (C̄(V,V) − σ²_K)/C̄(V,V);
- number of samples and holes, mean distance, sum of weights;
- the geological-model unit at the block centre, where a model was used.

**Cross-validation**: leave-one-out at the data points (point kriging, same model and search). It reports the
mean error, RMSE, correlation, the slope of true on estimate, and the mean and mean square of the standardised
errors (estimate − true)/σ_K. These last two are about 0 and 1 when the variogram model describes the data.

## Checks shown with the model

- **Swath plots** along x, y or z: equal-weighted mean of the block estimates per band, against the mean of the
  samples in the band (not declustered).
- **Cut-off curve**: volume of blocks and mean estimate above each cut-off. There is no tonnage, because density is
  not part of the model. These are curves of the smoothed estimates, not of the true blocks (support and
  information effects).

## Outputs

- **Block model dataset** (`block_model`):
  - `blocks.npz`: every field, in x-fastest order;
  - `blocks.vti`: ParaView ImageData with all fields as cell data (NaN = not estimated);
  - CSV of the estimated blocks: i, j, k, x, y, z and all fields;
  - `samples.npz`: the exact data used.
- **Metadata**: grid, statistics, cross-validation, warnings, the variogram id, name and version, the search,
  method and discretisation, and the software version. The processing run records the parameters.

## Validation

`tests/test_kriging.py`, `tests/test_blockmodel.py`:

- **Exactness**: point kriging at a datum returns the datum with zero variance and a slope of 1, also with a nugget.
- **Independent solver**: OK in variogram form (Isaaks & Srivastava eq. 12.13) gives the same estimate and variance
  as the covariance-form engine to 1e-9, for a rotated spherical model and an anisotropic exponential model with a
  nugget.
- **Unbiasedness and SK**:
  - OK reproduces a constant field;
  - SK pulls towards the given mean;
  - beyond the range, SK returns the mean with the full variance.
- **Block support**:
  - C̄(V,V) converges to the Monte Carlo double integral of C over the block (1 % at 12 × 12 × 6);
  - block kriging variance is below point kriging variance;
  - the kriging efficiency matches its definition.
- **Search**:
  - maximum per hole;
  - empty ellipsoid gives no estimate;
  - anisotropic ellipsoid: 40 m is found along the 60 m axis but not across the 15 m axis.
- **Cross-validation on simulated Gaussian fields** (600 points, nugget 0.1 + spherical, 6 realisations): mean
  squared standardised error 1.0 ± 0.1 and mean standardised error 0 ± 0.06. The kriging variance therefore predicts
  the actual errors.
- **Job on the synthetic drillholes**: stored estimates and variances equal a direct kriging of the stored samples
  with the recorded parameters. Field arrays, swath, cut-off, CSV and VTI are consistent with the statistics.
- **E2E**: dialog, job, panel statistics, 3-D blocks with cut-off filter, swath and cut-off plots, CSV.

## Change of support (global grade–tonnage)

The cut-off curve of a block model is that of the *estimates*, which are smoother than true block grades. The
expected grade–tonnage of the *true* blocks of a domain is computed from the samples and the variogram (*Block
model* dialog ▸ *Grade–tonnage at this block size*). It uses the same data as the variogram version (table, field,
domain, top-cut), optionally declustered.

- **Krige's relation**: Var(Z_v) = Var(Z) − γ̄(v,v).
  - γ̄(v,v) = C(0) − C̄(V,V) is the mean variogram within the block, with the block discretisation above.
  - Var(Z) is the declustered data variance, or the variogram's total sill. A warning appears when the two differ
    by more than 20 %, because γ̄ then comes from a model that does not describe the data's variance.
- **Discrete Gaussian model** (Matheron 1976; Rivoirard 1994):
  - Z = φ(Y) with Y standard normal; φ is the declustered empirical anamorphosis, a step function.
  - φ is expanded in normalised Hermite polynomials η_k, with exact coefficients
    φ_k = Σ (z_i − z_{i−1}) η_{k−1}(b_i) g(b_i)/√k at the Gaussian scores b_i of the cumulative weights. By
    default 100 terms are used; the share of the variance they capture is reported, with a warning below 95 %.
  - Block grades are Z_v = Σ φ_k r^k η_k(Y_v), with r ∈ (0, 1] solving Σ_{k≥1} φ_k² r^{2k} = Var(Z_v) by bisection.
  - Tonnage, metal and grade above a cut-off are integrals over the standard normal density (trapezoid rule on
    [−10, 10], 40 001 nodes).
  - When Var(Z_v) is not below the variance the expansion represents, r is capped at 1 with a warning.
- **Affine correction** for comparison: z_v = m + √(Var(Z_v)/Var(Z)) (z − m). It keeps the shape of the sample
  distribution and can give negative grades (a warning appears).
- **Output:** tonnage (share of the domain's tonnage at constant density), mean grade and metal above each cut-off,
  for samples, DGM blocks and affine blocks. The default cut-offs are 15 data quantiles.
- **Tests:**
  - The Hermite polynomials are orthonormal.
  - For lognormal data (σ = 0.8), the coefficients equal m σ^k/√k! to within 0.004. Block tonnage and metal
    match the exact lognormal with log-standard deviation rσ (permanence of lognormality) to within 0.005 and 0.01,
    and r is recovered to within 0.01.
  - For Gaussian data the DGM equals the affine correction.
  - Through the API, γ̄(v,v) equals the kriging module's block variance, metal at cut-off 0 equals the mean on
    every support, and block grade above a high cut-off is lower than sample grade.
- **Scope:** global recoverable resources with ideal selection on true block grades. There is no information
  effect (blocks are selected on estimates in practice) and no local (per-panel) estimate, as uniform conditioning
  would give.

## Indicator kriging

*Drillholes ▸ Indicator kriging…* estimates, for each block, the proportion of its volume above a set of thresholds,
without assuming any distribution of the grades (Journel 1983). Code: `terraforge/geology/indicator.py` and the
processing operation `blockmodel.ik`.

- **Indicator variograms.** In *Variography…*, *Indicator ≤ t* replaces every value by 1 where it is ≤ t and 0
  otherwise, after the below-detection handling and the top-cut. The experimental variogram, map, fit and saved
  version are then those of the indicator; the saved version records the threshold. The data variance shown is
  p(1 − p), with p the proportion below t. Indicator variograms are refused by ordinary kriging and by the change of
  support.
- **Variants.**
  - *Multiple-indicator kriging (MIK)*: one indicator variogram per threshold. The thresholds are those of the
    chosen variograms, which must describe the same data (table, field, domain, top-cut).
  - *Median-indicator kriging*: one variogram (normally the median indicator's) for all thresholds, which are typed
    in. With a single model the weights are the same for every threshold, and order relations can fail only through
    negative weights. A variogram of the grades is accepted with a warning: its shape is used, and the sill does not
    change the weights.
- **Estimation.** The indicators are kriged at block support (point-to-block covariances averaged over the
  discretisation), by ordinary kriging, or by simple kriging with the global proportions as means. The search,
  maximum per hole and discretisation are those of the ordinary block model; the ellipsoid defaults to the ranges of
  the longest structure.
- **Order relations.** Kriged values are clipped to [0, 1]. Where they still decrease with the threshold, an upward
  correction (running maximum) and a downward correction (running minimum) are averaged (GSLIB `ik3d`). The largest
  correction is kept per block (`cdf_correction`). A warning appears when more than 20 % of the blocks need a mean
  correction above 0.01.
- **Local distribution.** Between two thresholds, and in both tails, the local distribution is the global
  distribution of the data in that class. The data are weighted by interval length, times the declustering weights
  when *Decluster* is on. With class probabilities p_j and class means and variances m_j, s²_j:
  - E-type estimate Σ p_j m_j;
  - local variance Σ p_j (s²_j + m_j²) − (E-type)²;
  - above threshold t_k: proportion 1 − F*(t_k) and mean grade Σ_{j>k} p_j m_j / Σ_{j>k} p_j.
- **The upper tail.** The class above the last threshold gets one global mean. If that class is large and
  skewed, blocks near low-grade holes receive the mean of the high-grade ones for their part above the threshold,
  and their E-type is biased high. On the synthetic test holes with thresholds at the quartiles, the top class
  (25 % of the data) has a mean of 0.27 ppm. In the low-grade holes the values above that threshold average
  0.08 ppm. A warning appears when the top class holds more than 10 % of the data and its mean is more than twice
  the last threshold. The remedy is more thresholds in the upper tail (90th, 95th, 97.5th percentiles).
- **Outputs (block model fields):** `estimate` (E-type), `local_variance`, `p_above_1 … p_above_K`,
  `cdf_correction`, `n_samples`, `n_holes`, `mean_distance`. The metadata keep the thresholds, the global (declustered)
  proportions, the class means, variances and counts, and the indicator grade–tonnage curve. That curve gives, per
  threshold, the mean proportion above it over the estimated blocks, the volume, and the mean grade above.
- **Tests:**
  - Order-relation corrections match the GSLIB averaging on hand-computed cases.
  - With the global cdf, the E-type, the local variance, the proportions above each threshold and their grades
    equal the weighted data moments exactly.
  - Point indicator kriging without nugget returns the indicators of the sample at a data location.
  - MIK with one model repeated equals median IK, and each threshold equals ordinary kriging of that indicator.
  - Simple IK beyond the range returns the global proportions, and the E-type the data mean.
  - Through the API, the job's E-type equals a direct computation from the stored samples.
- **Limitations:**
  - The proportions are those of point-support values within each block, not of mining blocks: there is no change
    of support of the local distributions (no affine or indirect lognormal correction).
  - No indicator cross-validation; no soft (prior-probability) data; no indicator co-kriging.

## Limitations

- **Grid:** regular and non-rotated, with no sub-blocking. The domain is decided by the block centre.
- **Domains:** hard domain boundaries come only from selecting one domain's samples (the variogram source) and from
  the unit restriction. There is no soft-boundary treatment.
- **Not implemented:**
  - kriging of multiple variables (co-kriging) or with external drift (indicator kriging is above);
  - local change of support (uniform conditioning) and the information effect; the global change of support is
    above;
  - tonnage (no density model).

## References

- Journel, A.G. (1983). Nonparametric estimation of spatial distributions. *Mathematical Geology* 15(3), 445–468.
- Goovaerts, P. (1997). *Geostatistics for Natural Resources Evaluation*, ch. 7. Oxford University Press.
- Deutsch, C.V., Journel, A.G. (1998). *GSLIB*, 2nd ed., §IV.1.9 and §V.1.6 (ik3d, postik). Oxford University Press.

- Matheron, G. (1976). Forecasting block grade distributions: the transfer functions. In *Advanced Geostatistics in
  the Mining Industry*, 239–251. Reidel.
- Rivoirard, J. (1994). *Introduction to Disjunctive Kriging and Non-Linear Geostatistics*, ch. 4–5. Oxford.
- Chilès, J.-P., Delfiner, P. (2012). *Geostatistics: Modeling Spatial Uncertainty*, 2nd ed., §6.8. Wiley.

- Journel, A.G., Huijbregts, C.J. (1978). *Mining Geostatistics*, ch. V. Academic Press.
- Isaaks, E.H., Srivastava, R.M. (1989). *An Introduction to Applied Geostatistics*, ch. 12–13. Oxford University Press.
- Deutsch, C.V., Journel, A.G. (1998). *GSLIB*, 2nd ed. (kt3d). Oxford University Press.
- Vann, J., Jackson, S., Bertoli, O. (2003). Quantitative kriging neighbourhood analysis. *5th International Mining Geology Conference*, AusIMM.
