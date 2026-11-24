# Gravity: drift, reductions and terrain correction

Implementation:
- `backend/terraforge/geophysics/gravity.py` (pure functions);
- the `gravity.reduce` operation in `backend/terraforge/processing/geophysics.py`.

Tests:
- `tests/test_gravity.py` (formulas against published constants and closed forms);
- `tests/test_gravity_api.py` (end to end on the synthetic survey).

## Survey registration

A gravity survey is a station point layer in a projected CRS. Registration states:

- the **channel** and what it holds:
  - `relative_reading`: meter units, needing a drift correction and a base tie;
  - `observed_gravity`: absolute, in mGal;
- the **elevation field** and the **height type**:
  - ellipsoidal, e.g. GNSS;
  - orthometric, above the geoid, with an optional geoid undulation field (N);
- the station id (repeat readings are compared);
- for relative readings, the time field, the base-reading flag, the base-station gravity and the meter calibration
  factor;
- the gravity datum / base tie (free text, recorded).

Nothing is assumed:
- relative readings without a time field, base flag and base gravity are refused;
- orthometric heights without N produce a warning that the free-air anomaly is the classical (geoidal) one.

## Drift correction and base tie

Readings are scaled by the calibration factor `c`. The base-station readings, sorted by time, are linearly interpolated:

    g(t) = g_base + c·r(t) − c·R_base(t)

The drift is linear between consecutive base occupations, so each loop (day) closes on the base. Readings outside the
time span of the base occupations are **not extrapolated**; they are left blank and counted. Times may be decimal
hours or ISO date-times. The drift rates between base occupations are reported.

Repeated stations are summarised: count, mean standard deviation and maximum range.

Earth tides are **not modelled**. Readings are assumed tide-corrected by the meter; otherwise the tide is partly
absorbed by the linear drift.

## Reductions

All values are in mGal; h in m; ρ in g/cm³; G = 6.67430 × 10⁻¹¹ m³ kg⁻¹ s⁻² (CODATA 2018).

| Term | Formula | Reference |
|---|---|---|
| Normal gravity on the ellipsoid | γ = γe (1 + k sin²φ) / √(1 − e² sin²φ), WGS 84 (γe = 9.7803253359 m/s², k = 0.00193185265241, e² = 0.00669437999013) | NIMA TR8350.2, eq. 4-1 |
| Height (free-air) correction, 2nd order | γh − γ = −(0.3087691 − 0.0004398 sin²φ) h + 7.2125 × 10⁻⁸ h² | Hinze et al. 2005 |
| Atmospheric correction (added) | 0.874 − 9.9 × 10⁻⁵ h + 3.56 × 10⁻⁹ h² | Hinze et al. 2005; Wenzel 1985 |
| Free-air anomaly | FAA = g_obs − γh + δg_atm | |
| Bouguer slab | BC = 2πGρh = 0.041936 ρ h | |
| Simple Bouguer anomaly | SBA = FAA − BC | |
| Terrain correction | TC = Σ \|gz\| of right rectangular prisms between the station elevation and each DEM cell | Nagy 1966; Plouff 1976 |
| Complete Bouguer anomaly | CBA = SBA + TC | |

φ is the geodetic latitude of the station, taken from its WGS 84 position. h is the ellipsoidal height when given
(or H + N); otherwise the orthometric height, with a recorded note.

### Terrain correction

Each DEM cell inside the correction radius is a prism. Its horizontal extent is the cell; vertically it spans
from the station elevation to the cell elevation.

- **Terrain above** the station attracts upward. **Valleys below** the station are mass that the Bouguer slab
  wrongly assumed. Both give a **positive** correction.
- Prism attraction uses the closed form, positive downward:
  `gz = Gρ Σ μᵢⱼₖ [x ln(y + r) + y ln(x + r) − z arctan(xy / zr)]`. Singular terms on faces and edges are handled
  (a station on a prism face gives finite values).
- Zones:
  - **inner zone** (default 1 km) at the DEM resolution;
  - **outer zone** (default up to 5 km, maximum 20 km) on the DEM block-averaged to 4 cells.
- DEM NoData cells are skipped and counted.
- Station elevations are compared with the DEM. Misfits > 10 m raise a warning (position, DEM resolution or
  vertical datum).

## Validation

| Check | Result |
|---|---|
| Normal gravity at the equator and pole | 978 032.53359 and 983 218.49378 mGal (TR8350.2 Table 3.4) |
| Normal gravity at 12°, 45°, −67° vs Somigliana's original form (axes a, b and γe, γp) | < 1 × 10⁻⁴ mGal |
| Second-order height correction at 45°, 1000 m | −308.477 mGal (≈ 0.3086 mGal/m) |
| Bouguer slab constant | 0.04194 mGal/(g cm⁻³ m) |
| Prism: wide thin prism → infinite slab 2πGρt | rel. error < 10⁻³ |
| Prism: distant 10 m cube → point mass GMz/r³ | rel. error < 10⁻⁴ |
| Prism: sign (mass below positive, above negative), station on a face (half of symmetric pair) | exact |
| Terrain correction: flat DEM | 0 |
| Terrain correction: one raised block | equals the block's prism attraction |
| Terrain correction: valley vs hill | same correction (symmetric) |
| Drift: recovery of known gravity through calibration and linear drift | < 10⁻⁶ mGal |
| Drift: extrapolation | refused |

**End to end on the synthetic survey.** The survey has 266 stations plus base readings, 3 daily loops, drift,
calibration factor 1.00035, 5 repeated stations and 0.01 mGal reading noise. Observed gravity was built by applying
the *inverse* of the reductions to a known model of prism bodies plus a regional. The reduction recovers
`CBA = geological + regional` with a maximum error of **0.026 mGal** and an RMS error of **0.0097 mGal**, i.e. at the
noise level.

This tests that the pipeline is internally consistent: drift, base tie, every correction and the terrain
correction, end to end. The terrain correction itself is validated independently by the prism tests above.

## Limitations

- **Bouguer slab only**: the spherical-cap (Bullard B) curvature correction is not applied. The flat-Earth terrain
  correction is limited to 20 km.
- No Earth-tide model (Longman); linear drift only.
- No indirect effect: orthometric heights without N give the classical free-air anomaly (stated).
- The terrain correction assumes the DEM and the station elevations share the same vertical datum, and the DEM
  covers the correction radius (missing cells are counted).
- The terrain correction is computed at a single reduction density, the same as the Bouguer density.

## References

- NIMA (2000). TR8350.2: *Department of Defense World Geodetic System 1984*, 3rd ed.
- Hinze, W.J., Aiken, C., Brozena, J., et al. (2005). New standards for reducing gravity data: the North American
  gravity database. *Geophysics* 70(4), J25–J32.
- Nagy, D. (1966). The gravitational attraction of a right rectangular prism. *Geophysics* 31(2), 362–371.
- Plouff, D. (1976). Gravity and magnetic fields of polygonal prisms and application to magnetic terrain
  corrections. *Geophysics* 41(4), 727–741.
- Blakely, R.J. (1995). *Potential Theory in Gravity and Magnetic Applications*. Cambridge University Press, ch. 7, 9.
- Wenzel, H. (1985). Hochauflösende Kugelfunktionsmodelle für das Gravitationspotential der Erde.
  *Wiss. Arb. Univ. Hannover* 137.
