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
| Bouguer slab (default) | BC = 2πGρh = 0.041936 ρ h | |
| or spherical cap (option) | BC = slab + Bullard B: attraction of a shell of thickness h out to an arc of 166.735 km | Bullard 1936; LaFehr 1991; Hinze et al. 2005 |
| Simple Bouguer anomaly | SBA = FAA − BC | |
| Terrain correction | TC = Σ \|gz\| of right rectangular prisms between the station elevation and each DEM cell | Nagy 1966; Plouff 1976 |
| Complete Bouguer anomaly | CBA = SBA + TC | |

φ is the geodetic latitude of the station, taken from its WGS 84 position. h is the ellipsoidal height when given
(or H + N); otherwise the orthometric height, with a recorded note.

### Spherical cap (Bullard B)

`bouguer_geometry = "spherical_cap"` replaces the infinite slab by the cap recommended by Hinze et al. (2005). The
cap is the part of a spherical shell between the radii R and R + h within an arc of S = 166.735 km (Bullard 1936;
LaFehr 1991), with R = 6 371 008.77 m (GRS80 mean radius) and α = S/R. The output gets a `bullard_b_mgal` field
(cap − slab).

- **How it is computed.** The vertical attraction at the top of the cap is integrated exactly. Written with
  u = cos θ, the angular integral of G (r_p − r u)/ℓ³ is closed-form, and the radial integral from R to R + h is
  done by adaptive quadrature (relative accuracy about 10⁻¹²). The values are tabulated every 10 m over the station
  heights and interpolated (cubic, error < 10⁻⁶ mGal). LaFehr's closed form is not transcribed; the integral is
  checked against independent results instead.
- **Checks:**
  - opened to the whole sphere, the integral matches the closed form of a spherical shell (10⁻¹⁰);
  - for a thin layer the cap exceeds the slab by the factor S/2R = 1.3085 %, as the curvature of the layer
    predicts;
  - cap − slab is about +1.5 mGal near 2000 m (ρ = 2.67) and changes sign between 4100 and 4200 m, where Argast et
    al. (2009) place it (about 4150 m).
- **Terrain correction with the cap** is measured from the sphere through the station, not from its tangent plane:
  both faces of each column are lowered by d²/2R, so ground at the station's height everywhere needs no
  correction. With the slab, the tangent plane stays the reference. On the synthetic survey (stations at
  775–1092 m) the Bullard B term is 0.92–1.18 mGal, and the change of reference alters the terrain correction by
  at most 10⁻⁵ mGal.
- **Marine and airborne surveys** need the layered forms of Argast et al. (2009); they are not implemented.

### Terrain correction

Each DEM cell inside the correction radius is a prism. Its horizontal extent is the cell; vertically it spans
from the station elevation to the cell elevation.

- **Terrain above** the station attracts upward. **Valleys below** the station are mass that the Bouguer slab
  wrongly assumed. Both give a **positive** correction.
- Prism attraction uses the closed form, positive downward:
  `gz = Gρ Σ μᵢⱼₖ [x ln(y + r) + y ln(x + r) − z arctan(xy / zr)]`. Singular terms on faces and edges are handled
  (a station on a prism face gives finite values).
- Zones (together they cover the ground once, without gaps or overlaps):
  - **near zone**: the 7 × 7 DEM cells around the station's cell (`tc_near_cells` = 3 on each side), re-gridded
    at cell/5 (`tc_near_subdivision`) on a grid **centred on the station** and clipped to the block's outer cell
    edges. Heights come from bilinear interpolation between DEM cell centres.
  - **inner zone** (default 1 km) at the DEM resolution. A cell belongs to it when the centre of the outer-zone
    block that contains it is within the inner radius, so inner and outer zones meet along block edges.
  - **outer zone** (default up to 5 km, maximum 20 km) on the DEM block-averaged to 4 cells. Cells at the south
    and east edges of the DEM that do not fill a whole block stay at the DEM resolution. The inner radius must be at
    least one outer-zone block.
- **Why a near zone.** With cell-size prisms, the cell under the station is flat-topped at the cell-centre height.
  A station away from the cell centre on a slope then has a thin slab of misplaced mass right under or over it.
  On an infinite 10° plane slope this made the correction up to 25 % too large (11 % at 20°), depending only on
  where the station sat in its cell. The near zone removes this: the error is within ±0.35 % for any station
  position.
- **Earth curvature** (`tc_curvature`, on by default): terrain at horizontal distance d is lowered by d²/2R
  (R = 6371 km) relative to the plane tangent at the station: 0.08 m at 1 km, 2 m at 5 km, 31 m at 20 km. The
  prisms stay flat-topped and vertical; only their heights change.
- DEM NoData cells are skipped and counted.
- Station elevations are compared with the DEM, interpolated bilinearly at the station. Misfits > 10 m raise a
  warning (position, DEM resolution or vertical datum). The near zone takes the DEM surface as it is: a station
  elevation that disagrees with the DEM by a few metres still places mass next to the station.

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
| Terrain correction: infinite plane slope of 10°, 20°, 35° out to 1 km, 25 m DEM, 7 station positions in the cell, vs the exact column integral G ρ R ∫(1 − (1 + m² cos² θ)^−½) dθ | within ±0.35 % (up to +25 % without the near zone) |
| Terrain correction: inner/outer zones vs all at DEM resolution, on a DEM constant within each block, stations near the edge strips | equal to 10⁻⁹ |
| Terrain correction: curvature on flat ground at the station height, 20 km, vs 2πGρ ∫(1 − r/√(r² + t²)) dr with t = r²/2R | within 5 % (9.2 × 10⁻⁴ mGal) |
| Terrain correction: curvature on rough terrain vs a flat-Earth run on the DEM lowered by d²/2R | equal to 10⁻⁹ |
| Drift: recovery of known gravity through calibration and linear drift | < 10⁻⁶ mGal |
| Drift: extrapolation | refused |

**End to end on the synthetic survey.** The survey has 266 stations plus base readings, 3 daily loops, drift,
calibration factor 1.00035, 5 repeated stations and 0.01 mGal reading noise. Observed gravity was built by applying
the *inverse* of the reductions to a known model of prism bodies plus a regional. The reduction recovers
`CBA = geological + regional` with a maximum error of **0.026 mGal** and an RMS error of **0.0097 mGal**, i.e. at the
noise level.

This tests that the pipeline is internally consistent: drift, base tie, every correction and the terrain
correction, end to end. The terrain correction itself is validated independently by the prism, plane-slope,
zone and curvature tests above. Synthetic stations sit on the DEM surface interpolated bilinearly.

**Change in 0.31.** The near zone, the zone partition and the curvature drop were added after a review. On the
synthetic DEM (25 m cells, slopes up to 12°), with corrections of 0.05–1.0 mGal, the correction changed by up to
0.23 mGal (95 % of stations under 0.14 mGal); curvature accounts for at most 0.004 mGal of that. Results from
earlier versions should be recomputed.

## Limitations

- The terrain correction is limited to 20 km, with flat-topped vertical prisms whose heights include the curvature
  drop (not spherical prisms or tesseroids). With the spherical cap, terrain between 20 and 166.7 km is represented
  only by the cap's uniform layer at the station height (Hinze et al. 2005 correct it to 166.7 km).
- The spherical cap is for land stations; the marine and airborne cases (layers of water or air, Argast et al.
  2009) are not implemented.
- Relief finer than the DEM cell (a cliff, a road cut, a building next to the station) is not represented; the
  near zone interpolates the DEM, it does not add detail. Field inner-zone (Hammer zones A–B) estimates are not
  supported.
- No Earth-tide model (Longman); linear drift only.
- No indirect effect: orthometric heights without N give the classical free-air anomaly (stated).
- The terrain correction assumes the DEM and the station elevations share the same vertical datum, and the DEM
  covers the correction radius (missing cells are counted).
- The terrain correction is computed at a single reduction density, the same as the Bouguer density.

## References

- NIMA (2000). TR8350.2: *Department of Defense World Geodetic System 1984*, 3rd ed.
- Hinze, W.J., Aiken, C., Brozena, J., et al. (2005). New standards for reducing gravity data: the North American
  gravity database. *Geophysics* 70(4), J25–J32.
- Bullard, E.C. (1936). Gravity measurements in East Africa. *Phil. Trans. R. Soc. London A* 235, 445–531.
- LaFehr, T.R. (1991). An exact solution for the gravity curvature (Bullard B) correction. *Geophysics* 56(8),
  1179–1184.
- Argast, D., Bacchin, M., Tracey, R. (2009). An extension of the closed-form solution for the gravity curvature
  (Bullard B) correction in the marine and airborne cases. *ASEG Extended Abstracts* 2009, 1–6.
- Nagy, D. (1966). The gravitational attraction of a right rectangular prism. *Geophysics* 31(2), 362–371.
- Plouff, D. (1976). Gravity and magnetic fields of polygonal prisms and application to magnetic terrain
  corrections. *Geophysics* 41(4), 727–741.
- Blakely, R.J. (1995). *Potential Theory in Gravity and Magnetic Applications*. Cambridge University Press, ch. 7, 9.
- Wenzel, H. (1985). Hochauflösende Kugelfunktionsmodelle für das Gravitationspotential der Erde.
  *Wiss. Arb. Univ. Hannover* 137.
