# Block models by kriging

<!-- docs-header -->
[Documentation](../README.md) › [Scientific reference](README.md)

> Block models by kriging: ordinary and simple kriging, change of support, uniform conditioning, indicator kriging, co-kriging and collocated co-kriging.
<!-- /docs-header -->

<!-- toc -->
**Contents**

- [Inputs](#inputs)
- [Method](#method)
- [Checks shown with the model](#checks-shown-with-the-model)
- [Outputs](#outputs)
- [Validation](#validation)
- [Change of support (global grade–tonnage)](#change-of-support-global-gradetonnage)
- [Uniform conditioning (local change of support)](#uniform-conditioning-local-change-of-support)
- [Indicator kriging](#indicator-kriging)
- [Change of support of indicator distributions](#change-of-support-of-indicator-distributions)
- [Coregionalisation and co-kriging](#coregionalisation-and-co-kriging)
- [Collocated co-kriging](#collocated-co-kriging)
- [Limitations](#limitations)
- [References](#references)
<!-- /toc -->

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
  effect (blocks are selected on estimates in practice). The local, per-panel version is uniform conditioning, below.

## Uniform conditioning (local change of support)

A block model by ordinary kriging with large blocks (the *panels*) can be conditioned to give, for each panel, the
expected proportion of selective mining units (SMUs) above each cut-off, their metal and mean grade (*Block models*
▸ *Uniform conditioning…*). Code: `terraforge/geology/uc.py` and the processing operation `blockmodel.uc`.

- **Data and model:** the samples, value handling and variogram model are those the panels were kriged with (read
  from the panel model's metadata), optionally declustered for the anamorphosis.
- **Discrete Gaussian model** (as above): point anamorphosis φ; SMU support coefficient r from
  Var(Z_v) = Var(Z) − γ̄(v,v); panel support coefficient r_V from the panel size and discretisation; and s for the
  kriged panels from Var(Z*_V).
  - Var(Z*_V) is the experimental variance of the panel estimates (default), or Var(Z_V) − mean σ²_K.
  - φ_r and φ_s are computed exactly from the step anamorphosis, φ_r(y) = Σ Δ_j Φ((r y − b_j)/√(1 − r²)) + z_min
    (the integral form of the Hermite sum). They stay within the data range for every y; the truncated Hermite sum,
    used only for r, s and the variances, diverges in the tails when r is close to 1. (Version 0.50.0 used the
    Hermite sum here; with r near 1 it produced proportions of 1 and grades far above the data. Fixed in 0.50.1.)
  - The SMU and the kriged panel are bi-Gaussian with correlation ρ = s/r. This follows from SMUs uniformly located in
    the panel (corr(Y_v, Y_V) = r_V/r) and conditionally unbiased panel estimates (corr(Y_V, Y*_V) = s/r_V).
- **Per panel**, with y* = φ_s⁻¹(Z*_V) and the cut-off z_c = φ_r(y_c):
  - T(z_c) = Φ((ρ y* − y_c)/√(1 − ρ²)) — proportion of the panel's tonnage in SMUs above the cut-off;
  - Q(z_c) = ∫ φ_r(ρ y* + √(1 − ρ²) u) g(u) du over u ≥ (y_c − ρ y*)/√(1 − ρ²) — their metal per unit of panel
    tonnage (upper tail of one trapezoid integral on 3 201 nodes of u ∈ [−8, 8], shared by all cut-offs, so Q never
    increases with the cut-off);
  - m(z_c) = Q/T — their mean grade.
- **Checks:**
  - the SMU must not be larger than the panel along any axis;
  - a panel that is not a whole number of SMUs, panels estimated by simple kriging, a mean slope of regression below
    0.9 and fewer than 4 SMUs per panel give warnings;
  - s > r is refused (the estimates would vary more than the SMUs); s > r_V gives a warning;
  - estimates outside the panel anamorphosis' range are set to its end values and counted.
- **Output:** a block model on the panel grid with the panel estimate, its Gaussian value and, per cut-off (at most
  12), `tonnage_k`, `grade_k` and `metal_k`. The curve summed over the panels (volume at constant density) is shown
  next to the global DGM curve of the SMUs over the whole domain.
- **Tests:**
  - Lognormal case (exact Hermite expansion m σⁿ/√n!): Z_v given y* is lognormal, so T and Q have closed forms. The
    computed values match them to 10⁻⁶ (T) and 10⁻⁴ relative (Q), and y* to 10⁻⁶.
  - Conditional unbiasedness: below every grade, Q equals the panel estimate (Σ φ_n (rρ)ⁿ ηₙ(y*) = φ_s(y*)), on a
    skewed empirical anamorphosis with 10 % zeros.
  - Averaging T and Q over Y*_V ~ N(0, 1) gives the global DGM curve of the SMUs (tonnage ± 0.002).
  - Monte Carlo of the bi-Gaussian pair (400 000 draws) agrees with T (± 0.003) and Q (± 1 %).
  - Skewed data with r = 0.96 (where the Hermite sum reaches 10⁴ in the tails): the exact transforms stay within the
    data range, are monotone and keep the mean; proportions stay below 1 and grades below the data maximum.
  - The job on the synthetic drillholes: estimates copied from the panels, proportions in [0, 1] and decreasing with
    the cut-off, grades above the cut-off, the stored curve equal to the mean over panels; validation refuses an SMU
    larger than the panel, decreasing cut-offs and a uniform-conditioning model as input.
- **Limits:** ideal selection on true SMU grades (no information effect); one DGM for the whole domain; the result
  says how much of each panel is ore, not where in the panel it is (no localisation); no density model.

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
  - The proportions are those of point-support values within each block, not of mining blocks; the change of support
    of the local distributions is the next section.
  - No indicator cross-validation; no soft (prior-probability) data; no indicator co-kriging.

## Change of support of indicator distributions

An indicator-kriging model can be corrected to the support of selective mining units (*Block models* ▸ *SMU
support…*). Code: `terraforge/geology/ik_support.py` and the processing operation `blockmodel.ik_support`.

- **Local distribution of a panel:** the mixture Σ_j p_j F_j, with the panel's class probabilities p_j and the
  (declustered) distribution F_j of the data in each class — the same model as the E-type. The data and weights are
  reloaded from the indicator model's source and declustering cell; the class means must match the stored ones,
  else the data changed and the run is refused.
- **Variance adjustment factor:** f = D²(v|V) / D²(·|V) = (γ̄(V,V) − γ̄(v,v)) / γ̄(V,V), the dispersion variance of SMUs
  within the panel over that of points (Krige's relation), from a variogram of the grades chosen by the user (indicator
  variograms are refused) on the same data.
- **Affine correction:** SMU grades within the panel follow m_V + √f (Z − m_V), Z from the panel's mixture. For a
  cut-off z_c, with z* = m_V + (z_c − m_V)/√f:
  - T(z_c) = Σ_j p_j P_j(Z > z*), the proportion of the panel in SMUs above the cut-off;
  - Q(z_c) = (1 − √f) m_V T + √f Σ_j p_j E_j[Z 1{Z > z*}], their metal per unit of panel tonnage; grade Q/T.
  These are exact sums over the sorted, weighted data of each class. “Above” is strict, as for the indicators.
- **Output:** a block model on the panel grid with the E-type, the SMU local variance and, per cut-off (default: the
  thresholds; at most 12), `tonnage_k`, `grade_k`, `metal_k`. The curve summed over the panels is listed next to the
  indicator model's own (point-support) curve.
- **Tests:**
  - Brute force: enumerating every weighted datum of each panel's mixture, transforming it and summing gives the same
    T and Q (to 10⁻¹²), the same mean and the corrected variance.
  - f = 1 returns the kriged proportions at the thresholds (including data tied with a threshold); below every grade Q
    is the E-type; the corrected variance is f times the point variance.
  - Per panel, the SMU proportion above a cut-off is smaller than the point proportion where the cut-off is above the
    panel mean and larger where it is below; grades are above their cut-off.
  - The job on the synthetic drillholes: E-type kept, point curve equal to the indicator model's, these per-panel
    inequalities, proportions in [0, 1]; an indicator variogram, an SMU larger than the panel and an already corrected
    model are refused.
- **Limits:** the affine correction keeps the shape of each local distribution — for skewed grades and small SMUs it
  under-states the low-grade part and keeps a point-like upper tail (GSLIB's indirect lognormal correction is not
  implemented); one f for all panels; no information effect; proportions, not locations, within each panel. The
  within-class distributions are those of the data, so in a sparse upper tail the proportion above a cut-off falls in
  steps: on the demo drillholes (no data between 0.175 and 0.4165 ppm, nor between 0.84 and 1.6 ppm) the SMU and point
  proportions above 0.3 and 1 ppm are equal. More thresholds in the tail, or more data, reduce this.

## Coregionalisation and co-kriging

*Drillholes ▸ Coregionalisation…* models two variables of the same interval table together; *Drillholes ▸
Co-kriging…* estimates the first (primary) from its own samples and those of the second (secondary). Code:
`terraforge/geology/coreg.py`, the processing operation `blockmodel.cokrige`.

- **Data.** Each variable keeps all its own samples (heterotopic data allowed); intervals with both values are
  matched by hole, from and to. The direct variograms use every sample of each variable. The cross variogram uses
  the intervals with both: γ12(h) is the mean of (z1_j − z1_i)(z2_j − z2_i) / 2 over the pairs. Below-detection
  handling, domain and a top-cut per variable are as for single-variable variography.
- **Linear model of coregionalisation.** Γ(h) = N·1[h ≠ 0] + Σ_s B_s g_s(h). The basic structures g_s (types,
  ranges, rotation) are shared, and N and the B_s are 2 × 2 sill matrices. The model is valid exactly when every
  matrix is positive semi-definite: |b12| ≤ √(b11 b22) in each component.
- **Fit (Goulard & Voltz 1992).** The structures are fixed: typed in, or copied from a saved variogram. The sills
  minimise Σ_k w_k ‖Γ̂(h_k) − Γ(h_k)‖²_F over the lags where all three variograms have a value, with weights by pairs
  (default), pairs / h², or equal. Each matrix is updated in turn by weighted least squares and projected onto the
  positive semi-definite cone (negative eigenvalues set to 0), until the sills stop changing. Because the weights
  are common to the three entries, each update is the exact minimiser for that matrix, so the fitted model is always
  valid. When a projection is active, the cross sill was limited by the direct ones, and a warning says so.
- **Correlation per component.** b12 / √(b11 b22) for the nugget and each structure. The dialog shows "negligible"
  when either variable has under 1 % of its sill in the component, because ±1 from a near-zero matrix means
  nothing.
- **Ordinary co-kriging.** Primary samples are searched as for kriging (ellipsoid, minimum, maximum, per hole,
  octants). Secondary samples are searched in the same ellipsoid up to their own maximum, and their count is not a
  condition for estimating. Covariances are averaged over the block discretisation.
  - *Traditional* (`ock`): Σλ1 = 1 and Σλ2 = 0. The kriging solution (λ2 = 0) is feasible, so the co-kriging
    variance never exceeds the ordinary-kriging variance with the same primary samples.
  - *Standardised* (`sock`; Isaaks & Srivastava 1989, Goovaerts 1997 §6.2.2): the secondary is shifted to the
    primary mean (z2 − m2 + m1, global means), with one constraint Σλ1 + Σλ2 = 1. This usually gives the secondary
    more weight.
- **Outputs:**
  - `estimate`, `cokriging_variance`, `ok_variance` (ordinary kriging with the same primary samples);
  - `variance_reduction` = 1 − co-kriging / kriging variance, and `secondary_weight` (sum of |λ2|, in the
    secondary's units);
  - `n_samples`, `n_secondary`, `n_holes`, `mean_distance`.
- **When it helps.** Co-kriging improves on kriging when the secondary is correlated with the primary *and* adds
  information where the primary is missing. When both are measured on the same intervals, the gain is small, and
  nil for a proportional (intrinsic) model.
  - On synthetic holes with 40 % nugget and a structure correlation of 0.8–0.95, the mean variance reduction was
    0.3–1.4 % with co-located data, and 3–9 % with a secondary sampled three times as densely.
  - A warning appears when the mean reduction is below 1 %, or the correlation of the two variables is below 0.2.
  - In the demo and test data, Au and Cu are generated independently (correlation 0.06), so the coregionalisation
    and the co-kriging say exactly that.
- **Tests:**
  - PSD projection on a hand-computed case.
  - A noise-free experimental set computed from a known LMC is fitted back exactly, and inconsistent cross
    variograms still give a valid model.
  - The cross variogram of a variable with itself is its variogram (and with its negative, the negative).
  - With zero cross-covariance, co-kriging equals ordinary kriging (estimates and variances).
  - Without nugget, co-kriging is exact at the primary data.
  - The co-kriging variance is never above the kriging variance.
  - On fields simulated from a known LMC (Cholesky), both co-kriging methods lower the mean squared error against
    the truth.
- **Limitations:**
  - Two variables; ordinary co-kriging only (no simple or indicator co-kriging; collocated co-kriging is below).
  - The structures' ranges are not fitted.
  - The standardised variant uses the global (not declustered) means.
  - No co-kriging cross-validation.

## Collocated co-kriging

*Drillholes ▸ Block model…*, with a **Secondary** chosen: the grades (primary, Z) are estimated from their samples
and from one secondary value Y known at every block — a raster (a geophysical grid, for instance) or a field of
another block model. Code: `terraforge/geology/collocated.py`, the processing operation `blockmodel.cck`.

- **Markov model 1** (Xu et al. 1992; Almeida & Journel 1994). Only the secondary value at the block is used; it
  screens the farther secondary values. The cross-covariance is then proportional to the primary covariance:
  C_ZY(h) = b·C_Z(h), with b = ρ·σ_Y/σ_Z, where σ_Z² is the sill of the primary variogram and ρ, σ_Y² the
  correlation and the secondary variance. No cross variogram or secondary variogram is needed.
- **ρ, means and variance of Y** come from the collocated pairs: each sample with the secondary value at its
  location (raster sampled at the sample's x, y; or the value of the block that contains it). The pairs are weighted
  by length, and by the cell-declustering weights when declustering is on. ρ can also be typed in (|ρ| < 0.98).
- **Support.**
  - *Block model secondary* (`block`): its value is taken as the block average of Y. Primary–secondary covariance
    b·C̄(x_i, V), secondary–block covariance b·C̄(V, V), secondary variance σ_Y². The blocks are those of the
    secondary model (its grid, and its domain when it has one).
  - *Raster secondary* (`point`): sampled at the block centre x₀. Primary–secondary covariance b·C(x_i − x₀),
    secondary–block b·C̄(V, x₀). Every block of a column gets the same map value.
- **Systems.** The primary samples are searched as for kriging. The secondary adds one row and one column.
  - *Simple* (`sck`): Z* = m_Z + Σλ_i (z_i − m_Z) + ν (y₀ − m_Y). With ρ = 0, it is simple kriging.
  - *Ordinary* (`ock`): the secondary is rescaled to the primary mean (y₀ − m_Y + m_Z) and Σλ_i + ν = 1 (Goovaerts
    1997, §6.2.4).
  - Variance: C̄(V,V) − Σλ_i C̄(x_i,V) − ν·cov(Y₀,V) (− the Lagrange multiplier for the ordinary system).
- **Outputs:** `estimate`, `kriging_variance`, `secondary` (the value used), `secondary_weight` (ν), `weight_sum`
  (Σλ_i), `n_samples`, `n_holes`, `mean_distance`. The secondary values at the samples are kept with the samples.
- **Checks:**
  - weak correlation (|ρ| < 0.2) is warned about: the secondary then changes the estimates little;
  - samples without a secondary value are counted and left out of ρ;
  - blocks without a secondary value are not estimated;
  - a collocated model is refused as panels for uniform conditioning.
- **Tests** (`tests/test_collocated.py`):
  - both systems and both supports against an independent assembly and solution (10⁻⁹);
  - ρ = 0 gives simple kriging exactly; ordinary weights add up to one;
  - simulation: Gaussian fields with Y = 0.7 Z + noise (exactly MM1), 30 realisations, 25 data each. Collocated
    co-kriging has under 75 % of the mean squared error of kriging, and its mean variance is within 10 % of its
    actual mean squared error;
  - jobs with a synthetic raster (the secondary at a block is the raster at its centre) and with a block model.
- **Demo data.** The synthetic Au of the demo is not generated from any geophysical grid. On it, ρ is 0.19 with the
  reduced-to-pole TMI, 0.15 with the Bouguer anomaly, −0.12 with K and −0.01 with the EM conductivity. The
  estimates stay close to ordinary kriging (correlation 0.99), as they should. The demo has no collocated model for
  that reason.
- **Limitations:**
  - Markov model 1 only. When the secondary is much smoother than the primary, MM1 over-states its weight; Markov
    model 2 is not implemented.
  - One correlation for the whole domain (no local or per-domain ρ).
  - No cross-validation of the collocated model.

## Limitations

- **Grid:** regular and non-rotated, with no sub-blocking. The domain is decided by the block centre.
- **Domains:** hard domain boundaries come only from selecting one domain's samples (the variogram source) and from
  the unit restriction. There is no soft-boundary treatment.
- **Not implemented:**
  - kriging with external drift (indicator kriging, co-kriging and collocated co-kriging are above);
  - the information effect (selection on future grade-control estimates), localised uniform conditioning and the
    indirect lognormal correction; the global and local changes of support (uniform conditioning, affine correction of
    indicator distributions) are above;
  - tonnage (no density model).

## References

- Goulard, M., Voltz, M. (1992). Linear coregionalization model: tools for estimation and choice of cross-variogram matrix. *Mathematical Geology* 24(3), 269–286.
- Wackernagel, H. (2003). *Multivariate Geostatistics*, 3rd ed. Springer.
- Isaaks, E.H., Srivastava, R.M. (1989). *An Introduction to Applied Geostatistics*, ch. 17. Oxford University Press.

- Journel, A.G. (1983). Nonparametric estimation of spatial distributions. *Mathematical Geology* 15(3), 445–468.
- Goovaerts, P. (1997). *Geostatistics for Natural Resources Evaluation*, ch. 7. Oxford University Press.
- Deutsch, C.V., Journel, A.G. (1998). *GSLIB*, 2nd ed., §IV.1.9 and §V.1.6 (ik3d, postik). Oxford University Press.

- Matheron, G. (1976). Forecasting block grade distributions: the transfer functions. In *Advanced Geostatistics in
  the Mining Industry*, 239–251. Reidel.
- Rivoirard, J. (1994). *Introduction to Disjunctive Kriging and Non-Linear Geostatistics*, ch. 4–5; uniform
  conditioning. Oxford.
- Chilès, J.-P., Delfiner, P. (2012). *Geostatistics: Modeling Spatial Uncertainty*, 2nd ed., §6.8 and ch. 6. Wiley.
- Remacre, A.Z. (1989). Uniform conditioning versus indicator kriging. In Armstrong, M. (ed.), *Geostatistics*,
  vol. 4. Kluwer.
- Neufeld, C., Deutsch, C.V. (2005). Calculating recoverable reserves with uniform conditioning. *Proceedings of
  IAMG'05*, vol. 2, 1065–1070.

- Xu, W., Tran, T.T., Srivastava, R.M., Journel, A.G. (1992). Integrating seismic data in reservoir modeling: the
  collocated cokriging alternative. SPE 24742.
- Almeida, A.S., Journel, A.G. (1994). Joint simulation of multiple variables with a Markov-type coregionalization
  model. *Mathematical Geology* 26(5), 565–588.
- Goovaerts, P. (1997). *Geostatistics for Natural Resources Evaluation*, ch. 6. Oxford University Press.

- Journel, A.G., Huijbregts, C.J. (1978). *Mining Geostatistics*, ch. V. Academic Press.
- Isaaks, E.H., Srivastava, R.M. (1989). *An Introduction to Applied Geostatistics*, ch. 12–13. Oxford University Press.
- Deutsch, C.V., Journel, A.G. (1998). *GSLIB*, 2nd ed. (kt3d). Oxford University Press.
- Vann, J., Jackson, S., Bertoli, O. (2003). Quantitative kriging neighbourhood analysis. *5th International Mining Geology Conference*, AusIMM.
