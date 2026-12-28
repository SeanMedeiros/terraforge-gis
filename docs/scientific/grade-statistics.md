# Grade statistics (samples and composites)

<!-- docs-header -->
[Documentation](../README.md) › [Scientific reference](README.md)

> Statistics of drillhole samples and composites: distributions, declustering, decile analysis and top-cuts, and the downhole variogram.
<!-- /docs-header -->

<!-- toc -->
**Contents**

- [Data preparation](#data-preparation)
- [Statistics](#statistics)
- [Declustering](#declustering)
- [Decile analysis and top-cut (Parrish 1997)](#decile-analysis-and-top-cut-parrish-1997)
- [Downhole experimental variogram](#downhole-experimental-variogram)
- [Validation](#validation)
- [Limitations](#limitations)
- [References](#references)
<!-- /toc -->

Drillhole panel ▸ *Statistics…*, or `GET /api/datasets/{id}/boreholes/stats`. This is a read-only analysis: nothing
is written to the database, and the result, its parameters and the software version can be exported as JSON. It
works on any numeric field of any interval table, including composite tables.

## Data preparation

- **Value parsing** is the same as in compositing:
  - `<DL` (or a negative number, if chosen) becomes DL/2, DL or 0, or is treated as missing;
  - `>x` values are used as x and counted;
  - text that is not a number is counted and excluded.
- **Domains** come from any categorical field:
  - of the same table (e.g. `domain` in a composite table), or
  - of another table: each interval gets the domain with the largest overlap. Intervals that straddle a boundary are
    counted.
- Intervals without a domain are kept in **All** but in no domain group.

## Statistics

| Quantity | Definition |
|---|---|
| Weight | Interval length (default) or 1 (count) |
| Mean, variance | Σwg/Σw and Σw(g−m)²/Σw |
| CV | SD / mean |
| Quantiles (P05 … P99) | Midpoint plotting positions p_i = (C_i − w_i/2)/Σw, linear interpolation |
| ln-moments | Weighted mean and SD of ln g (positive values) |
| Histogram | Linear or log bins; bar height = share of the total weight |
| Log-probability plot | Grade (log axis) against the normal score Φ⁻¹(p_i); dashed line = weighted least-squares lognormal fit (σ of ln g is reported) |

The plot is drawn with at most 2000 points; the 50 lowest and 50 highest are always kept.

## Declustering

Infill drilling concentrates samples where grades are high, so the naive mean over-represents those areas. With
**decluster**, cell declustering (Journel 1983; Deutsch 1989, GSLIB `declus`) is applied per domain to the
desurveyed sample centres.

- **Weights.** A sample's weight is 1/(n_cells · n_i): n_cells is the number of occupied cells and n_i the number of
  samples in the sample's cell. Every occupied cell therefore carries the same total weight.
- **Grid origins.** The weights depend on where the grid starts, so they are averaged over 8 grids, with the origin
  shifted along the diagonal by k/8 of a cell.
- **Normalisation.** Weights are normalised to a mean of 1 and multiplied by the length weights.
- **Cells.** A cell is s × s·(Y/X) × s·(Z/X) in the dataset CRS.
- **Cell size.** The size is given, or searched over 24 sizes from 1/50 to 1/2 of the data extent. The search keeps
  the size giving the **minimum** declustered mean (infill on high grades) or the **maximum** (infill on low
  grades). The curve of mean against cell size is plotted so the choice can be judged. A size near the spacing of
  the regular drilling is the usual choice; the search is a guide.
- **What is declustered.** Moments, quantiles, histogram and probability plot. The decile analysis, the top-cut
  proposal and the downhole variogram are not, since they concern the metal in the samples and pairs along the
  holes.
- **Samples left out.** Samples whose hole cannot be desurveyed are left out and counted.
- **Tests:**
  - On a 10 × 10 grid with 21 extra samples at one node, the weights are exact: nodes 121/100, the cluster cell's
    22 samples 121/2200.
  - The declustered mean equals the mean of the cell means.
  - The search finds that mean at the grid spacing.
  - Combining with lengths matches a hand computation.

## Decile analysis and top-cut (Parrish 1997)

**Classes**: samples sorted by grade form ten classes of equal number; the top decile is split into percentiles.
Each class shows its share of the metal, Σ g·l, so long samples count for more.

**Indicators that capping should be considered**:
- the top decile holds more than 40 % of the metal;
- the top decile holds more than twice the metal of the ninth decile;
- the top percentile holds more than 10 % of the metal.

**Proposal**: the cap c at which the top percentile of the *capped* data holds exactly 10 % of the capped metal,
found by bisection.
- No cap is proposed when the uncapped top percentile already holds ≤ 10 %, or with fewer than 100 samples.
- The panel lists the samples capped, the metal removed, and the capped mean and CV, together with a table of caps
  at the 95–99.9 % quantiles.
- The proposal is a documented rule, not a decision. Check it against the log-probability plot (departure of the
  upper tail) and against the geology.
- *Composite with this top-cut…* only pre-fills the compositing dialog.

## Downhole experimental variogram

γ(h) = Σ (g_i − g_j)² / 2N(h), over pairs of intervals in the same hole and domain.
- **Distance**: between interval centres, along the hole (measured depth). This equals the 3-D distance for
  straight holes and is shorter than the chord for curved ones.
- **Lag classes**: centred, [kΔ − Δ/2, kΔ + Δ/2). The default lag Δ is the median interval length.
- **Plot**: the population variance is drawn as a reference line.
- **Nugget estimate**: a straight line through the first two lags, extrapolated to h = 0 and clamped to [0, γ(h₁)].
  It is reported as a share of the variance and is only an indicator for later variogram modelling.

## Validation

`tests/test_grade_stats.py`, `frontend/src/utils/gradeplots.test.ts`:

- **Weighted moments and quantiles**: hand-computed example.
- **Lognormal recovery** (σ = 0.8, n = 40 000):
  - CV within 4 % of √(e^{σ²} − 1);
  - σ of ln g within 1 %;
  - probability-plot slope within 2 %.
- **Deciles**: hand cases (equal shares, a single outlier, metal weighted by length).
- **Top-cut rule**: after capping, the top percentile holds 10.0 ± 0.2 % of the metal and the CV decreases. No cap is
  proposed for a uniform population or for fewer than 100 samples.
- **Variograms against analytic models**:
  - pure nugget: γ = 1 ± 3 %;
  - exponential (AR(1), ρ = 0.8): γ(h) = 1 − 0.8ʰ ± 0.03;
  - nugget 0.3 + exponential: nugget estimate = analytic two-lag extrapolation ± 0.03;
  - centred lag classes.
- **Inverse normal** against tabulated quantiles to 1e-6, and axis ticks.
- **API**:
  - the mean equals the length-weighted mean of the source CSV;
  - the domain counts add up;
  - composites have a lower CV than samples (support effect) and the same mean as the job's own balance.

## Limitations

- The variogram here is along the holes only; directional 3-D variograms and model fitting are in the variography
  dialog ([variography.md](variography.md)).
- Declustering is by cells only. Polygonal (nearest-neighbour) declustering is not implemented.
- The top-cut rule is a single published heuristic. Other methods (e.g. metal at risk, cutting curves) are not
  implemented.
- Multiple domains are analysed independently, with no contact analysis across boundaries.

## References

- Journel, A.G. (1983). Nonparametric estimation of spatial distributions. *Math. Geology* 15(3), 445–468.
- Deutsch, C.V. (1989). DECLUS: a Fortran 77 program for determining optimum spatial declustering weights.
  *Computers & Geosciences* 15(3), 325–332.
- Parrish, I.S. (1997). Geologist's Gordian knot: to cut or not to cut. *Mining Engineering* 49(4), 45–49.
- Isaaks, E.H., Srivastava, R.M. (1989). *An Introduction to Applied Geostatistics*. Oxford University Press.
- Rossi, M.E., Deutsch, C.V. (2014). *Mineral Resource Estimation*, ch. 2 and 4. Springer.
- Acklam, P.J. (2003). An algorithm for computing the inverse normal cumulative distribution function (rational approximation used in the plots).
