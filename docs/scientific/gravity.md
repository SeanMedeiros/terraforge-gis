# Gravity: drift, reductions and terrain correction

<!-- docs-header -->
[Documentation](../README.md) › [Scientific reference](README.md)

> Gravity survey reduction: drift and base ties, Earth tide, normal gravity, free-air, Bouguer and terrain corrections, with their validation.
<!-- /docs-header -->

<!-- toc -->
**Contents**

- [Survey registration](#survey-registration)
- [Drift correction and base tie](#drift-correction-and-base-tie)
- [Reductions](#reductions)
- [Validation](#validation)
- [Limitations](#limitations)
- [References](#references)
<!-- /toc -->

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
- the **survey type**, taken from the platform: ground stations, marine (ship) or airborne. A marine survey needs a
  water-depth field; an airborne one a field with the terrain elevation below the aircraft. A survey type that
  contradicts the platform is refused;
- the **elevation field** (station elevation; sensor height above sea level for marine; aircraft altitude for
  airborne) and the **height type**:
  - ellipsoidal, e.g. GNSS;
  - orthometric, above the geoid, with an optional geoid undulation field (N); without it, a geoid model can be
    chosen in the reduction;
- the station id (repeat readings are compared);
- for relative readings, the time field, the base-reading flag, the base-station gravity and the meter calibration
  factor;
- the gravity datum / base tie (free text, recorded).

Nothing is assumed:
- relative readings without a time field, base flag and base gravity are refused;
- orthometric heights without N produce a warning: without a geoid model in the reduction the anomalies are the
  classical (geoidal) ones.

## Drift correction and base tie

Readings are scaled by the calibration factor `c`. The base-station readings, sorted by time, are linearly interpolated:

    g(t) = g_base + c·r(t) − c·R_base(t)

The drift is linear between consecutive base occupations, so each loop (day) closes on the base. Readings outside the
time span of the base occupations are **not extrapolated**; they are left blank and counted. Times may be decimal
hours or ISO date-times. The drift rates between base occupations are reported.

Repeated stations are summarised: count, mean standard deviation and maximum range.

### Earth tide (option)

`earth_tide` removes the tide from relative readings before the drift correction:
r' = r − T / c, with T the tidal change of gravity (positive when gravity rises) and c the calibration factor.
**Leave it off if the meter already applied a tide correction** (CG-5 and CG-6 can); validation reminds you.

- **Model.** The Moon and the Sun are point masses. Their tidal acceleration at the station is the attraction at the
  station minus the attraction at the Earth's centre, exact to all degrees:
  GM [(D − r)/|D − r|³ − D/|D|³]. It is projected on the ellipsoidal vertical, with GM from JPL DE430/440. The result
  is multiplied by a gravimetric factor δ, default 1.16 for an elastic Earth (Longman 1959 used 1.20). T = −δ a_up.
- **Positions** of the Moon and the Sun come from astropy's built-in ephemerides (ERFA, the IAU SOFA routines), in the
  Earth-fixed frame, with **no network access**. Downloading of Earth-rotation tables is switched off. The tables
  bundled with astropy are used, and UT1 falls back to UTC beyond them; a difference under 0.9 s changes the tide by
  far less than 1 µGal.
- **Times:** date-times with a time zone are used as they are. Date-times without one, and hours of the day, are
  local times shifted by `tide_utc_offset_h`. Hours of the day need `tide_date`.
- **Checks:**
  - the Moon at the zenith, the nadir and the horizon gives the exact point-mass values (10⁻¹²) and their degree-2
    limits (2GMr/d³ within 3 %, −GMr/d³);
  - the ephemeris gives the Moon's geocentric distance at the 14 November 2016 perigee as 356 509 km within 5 km, at
    11:23 UTC within 20 minutes, as published. At the 31 October 2016 apogee (406 662 km) it gives 7 km more:
    1.7 × 10⁻⁵ relative, below 10⁻⁵ mGal of tide;
  - over 60 days at 45° N the strongest semidiurnal line is M2 (12.42 h) and the strongest diurnal line is K1 or O1;
    the range stays below 0.35 mGal;
  - end to end, readings of the synthetic survey with the tide added give back the tide-free reduction within the
    rounding of the stored values (2 × 10⁻⁴ mGal); without the option they differ by more than 0.01 mGal.
- **Limitations:** one gravimetric factor for all tidal waves. Not modelled: ocean loading (it can reach several µGal
  near coasts), frequency-dependent Love numbers, polar motion and the tilt of the meter. A separate permanent-tide
  convention (zero-tide or mean-tide) is not applied, so the correction removes the permanent part too.

### Ocean tide loading (option)

The ocean tides load the crust and move water masses near the station: the gravity measured on land changes by a few
µGal (tens of µGal near some coasts). The correction needs the station area's ocean-loading coefficients, which the
user obtains, for example, from the free ocean-loading service of Onsala Space Observatory (Bos & Scherneck), choosing
the "gravity + tilt" output in BLQ format.

- **BLQ file:** per site, a name, a line with `GRAV` and `lon/lat`, the scale factors `SCF=` (relative to mGal; 1e4
  means the values are nm/s²), then 3 amplitude rows (gravity, tilt E, tilt N) and 3 rows of Greenwich phase lags
  (degrees, lags positive) for M2 S2 N2 K2 K1 O1 P1 Q1 Mf Mm Ssa. Only the gravity row is used.
- **Synthesis** (method of the IERS program HARDISP, D. C. Agnew; IERS Conventions 2010, ch. 7): each constituent's
  admittance is its amplitude and phase divided by its Cartwright–Tayler–Edden amplitude; within each species
  (long-period, diurnal, semi-diurnal) the admittance is interpolated in frequency with a natural cubic spline to 342
  tides; the signal is the sum of their harmonics. Doodson arguments come from ERFA (IERS 2003 fundamental arguments,
  GMST IAU 2006), with UT1 = UTC. The 342 tides include the nodal satellites, so the 18.6-year nodal modulation is in
  the result (M2's amplitude varies by about ±3.7 %).
- **Sign:** the loading community gives gravity "positive upwards": a positive value is an upward acceleration, i.e. a
  **decrease** of the measured g (SPOTL, Agnew 2012; the Onsala files state "Gravity is defined positive upwards").
  The change of measured gravity is therefore minus the synthesised value. For files with the opposite convention,
  choose "positive = increase of g".
- **Stations:** each reading uses the nearest BLQ site; a warning counts readings more than 10 km away, the distance
  beyond which the IERS recommends recomputing coefficients. A record without position is used for every station.
- Times as for the Earth tide (date-times, or hours of the day + the survey date and UTC offset). The change is in
  `ocean_load_mgal` and is removed from the readings before the drift correction.
- This part of TerraForge is a derived work of HARDISP (IERS Conventions Software License): not IERS software,
  re-implemented in Python with other routine names; see `backend/terraforge/geophysics/oceanload.py` and
  `THIRD_PARTY_NOTICES.md`. Publications using results computed with it should acknowledge HARDISP.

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

### Geoid undulation and the indirect effect

Modern reductions use the height above the **ellipsoid**, h, for normal gravity and every correction: the anomaly is
then the gravity disturbance's counterpart and needs no geoid (Li & Götze 2001; Hinze et al. 2005). With
orthometric heights H, h = H + N needs the geoid undulation N:

- from a field of the survey (N per station), or
- from a **geoid model** chosen in the reduction:
  - **EGM96**, built in: NGA's 15′ worldwide grid (public domain), shipped with TerraForge so it works offline;
  - any **geoid grid imported as a raster** (N in metres): EGM2008, or a national model such as MAPGEO2015 for Brazil.
    Station positions are transformed to the grid's CRS.
- N is interpolated bilinearly between the grid nodes; on a global grid the longitude wraps around 180°. Stations
  outside the grid get no anomaly (a warning counts them).

When N is used, the output also has:

- `geoid_n_m`, N at each station;
- `ie_faa_mgal` and `ie_sba_mgal`, the **indirect effect**: the classical anomaly (computed with H) minus the
  ellipsoidal one (with h), for the free-air and the simple Bouguer anomaly. To first order
  ie_FAA ≈ −0.3086 N and ie_SBA ≈ (−0.3086 + 2πGρ) N mGal: about +1.3 mGal for N = −6.6 m and ρ = 2.67 g/cm³.

The terrain correction is unchanged: station elevations and DEM heights are compared in the same (orthometric)
datum. EGM96 refers to the WGS 84 ellipsoid while normal gravity uses WGS 84 too; the difference to GRS80 heights is
below a millimetre.

### Marine and airborne Bouguer corrections

The Bouguer correction removes the attraction of a layer between the reference surface (sea level) and the terrain
surface t, as seen from the sensor at height h_obs:

| Survey | Layer | Slab | Spherical cap |
|---|---|---|---|
| Ground | rock, 0 … h (h_obs = h) | 2πGρh | shell of thickness h within 166.735 km, at its top |
| Marine | water depth d below the sea surface replaced by rock: density ρ − ρw, −d … 0 | −2πG(ρ − ρw)d (the anomaly increases) | the same layer as a spherical shell, seen from the sensor near the sea surface |
| Airborne | rock, 0 … t (terrain below the aircraft), seen from the aircraft altitude h_obs ≥ t | 2πGρt (independent of altitude) | shell of thickness t within 166.735 km, seen from radius R + h_obs |

ρw = 1.03 g/cm³ by default. The cap attraction is the closed-form angular integral and adaptive radial quadrature of
`shell_segment`, the same as for ground stations, with the observation point placed above the layer (Argast et al.
2009 give the closed-form solution for these cases; the integral is evaluated numerically here). For marine data
the layer between the geoid and the ellipsoid is not modelled, and depths are measured from the sea surface.

**Terrain correction of marine and airborne surveys.** With a DEM (for marine data, a bathymetry with negative heights
below sea level), the uniform layer is replaced by the real one. For each prism column of the DEM, the Bouguer layer
is the mass between sea level and the surface s: rock (ρ) where s ≥ 0, water replaced by rock (ρw − ρ) where s < 0.
The correction is the attraction, at the sensor, of the layer assumed by the simple Bouguer correction (surface s0
everywhere: the terrain below the aircraft, or minus the water depth) minus that of the real layer (s = DEM height).

- It can be negative: a hill below the aircraft adds mass above the assumed slab; a trench below a ship adds water
  replaced by rock.
- On land with s0 equal to the station elevation it is exactly the ground terrain correction (tested).
- It uses the same zones, near-zone re-gridding and curvature as the ground correction; the regional zone (beyond
  20 km) is for ground surveys only.
- The station–DEM check compares the terrain below the aircraft (airborne) or minus the water depth (marine) with the
  DEM.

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

### Regional terrain zone (to 166.7 km)

With the spherical cap, an optional **regional terrain model** (`tc_regional_dem_id`) extends the terrain
correction from the outer radius to an arc of 166.735 km (`tc_regional_radius`), as Hinze et al. (2005) do. It is
meant for a coarse model, e.g. 30 arc seconds (about 1 km).

- **Geometry on the sphere.** At these distances flat prisms no longer work: at 166 km the sphere is 2.2 km below
  the station's horizontal, and each column's vertical is tilted by 1.5°. Each regional cell is a line mass along its
  own radial direction, from the station's sphere (R + h_s) to the terrain (R + h). It is an excess where the terrain
  is higher and a deficit where it is lower, with linear density ρ × cell area (R = 6 371 008.77 m).
  - The attraction of a straight segment has a closed form; only its component toward the Earth's centre is used.
  - The correction is minus that attraction. Terrain far beyond the horizon can be higher than the station and still
    lie below its horizontal, so this term can be **negative**.
- **Edges.** Cells crossing the outer radius or the regional radius, and cells near the station, are split into
  9 × 9 sub-cells selected by their own centres. Without this, the cells straddling the zone edges gave errors of
  1–4 % on a uniform ring.
- **Input.** Any raster: models in longitude/latitude are read as they are (only the part within reach of the
  stations); others are resampled to longitude/latitude (cell averages). The share of each station's radius the model
  covers is checked, and a warning names the shortest reach.
- **Output:** `tc_regional_mgal`, included in `tc_mgal` and the complete Bouguer anomaly.
- **Checks:**
  - a line mass matches numerical quadrature (10⁻¹⁰);
  - a uniform layer over the whole ring (5–166.7 km and 20–166.7 km; layers above and below the station;
    0.02°–0.05° cells) matches the exact shell-segment integral within 0.5 %;
  - a layer only beyond 60 km, 200 m higher than the station, gives a negative correction, matching the shell
    integral;
  - a Gaussian hill about 6.5 km away gives the same correction (within 1 %; 0.0979 and 0.0983 mGal) as local
    prisms from a projected DEM and as regional columns from a longitude/latitude grid;
  - the API test checks that `tc_mgal` = local + regional for every station, and recomputes one station directly.
- The zones meet at the outer radius judged by cell centres on each side (local blocks, regional sub-cells), so a
  thin ring there can be counted twice or missed; with sub-cells of 0.1–0.2 km this is small.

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
| EGM96 interpolation at 3 000 random points and across 180° | Equal to PROJ's vgridshift on the same grid (1e-9 m); global range −107 to +85 m. |
| Imported geoid grid in UTM (planar N) | Reproduced exactly at arbitrary points; NaN outside the grid. |
| Indirect effect (EGM96, synthetic stations) | h = H + N; ie_FAA = −0.3086 N (0.3 %), ie_SBA = (−0.3086 + 0.1119) N (0.5 %); classical anomaly = ellipsoidal + indirect effect. |
| Layer attraction as the sphere radius grows (airborne over land; sensor above a water layer) | Converges to the closed-form flat disc; the difference falls exactly as 1/R. |
| Layer attraction far above the cap | Point mass of the cap (0.2 %). |
| Marine slab (API) | SBA − FAA = 2πG(ρ − ρw)d exactly; cap version as computed independently. |
| Airborne cap (API) | Equal to the layer seen from the aircraft; its Bullard B differs from the ground value of the same terrain. |
| Ocean-loading synthesis vs HARDISP's own test case (Onsala, 2009-06-25, 24 hourly up/south/west displacements) | Within 3.2 × 10⁻⁶ m (the reference is printed to 10⁻⁶ m; Orekit accepts 3.4–4.7 × 10⁻⁶ m). |
| Ocean loading with M2 only, fitted at the M2 argument over 30 days | Amplitude and phase lag reproduced including the nodal satellite (0.5 %, 0.3°); spectral peak at 12.42 h. |
| Gravity BLQ units and sign | SCF 1e4 → nm/s²; positive-upwards values become a decrease of g; the opposite option flips it. |
| Survey with the ocean loading added to the readings (API) | Reduction with the BLQ gives back the result without it (2 × 10⁻⁴ mGal). |
| Marine/airborne terrain correction over flat terrain at the station's surface | Zero. |
| Raised block below an aircraft; trench below a ship (all in the fine zone, no curvature) | Exactly minus / plus the prism attraction of the block (1e-12 relative). |
| Marine/airborne form on land with s0 = station elevation | Equals the ground terrain correction (plane and sphere references, all zones; 1e-7 relative, round-off). |
| Airborne survey with a DEM (API) | Same as the function; negative next to a hill; CBA = SBA + TC. |

## Limitations

- The local terrain correction is limited to 20 km, with flat-topped vertical prisms whose heights include the
  curvature drop (not spherical prisms or tesseroids). Beyond it, the regional zone (spherical cap only) uses radial
  line masses, not tesseroids; without a regional model, terrain from the outer radius to 166.7 km is represented
  only by the cap's uniform layer at the station height.
- Marine and airborne surveys: their terrain correction needs a DEM or bathymetry in the same vertical datum as the
  survey's heights; the regional zone (beyond 20 km) is for ground surveys only.
- Relief finer than the DEM cell (a cliff, a road cut, a building next to the station) is not represented; the
  near zone interpolates the DEM, it does not add detail. Field inner-zone (Hammer zones A–B) estimates are not
  supported.
- Earth tide: Moon and Sun with one gravimetric factor (see above). Ocean loading only from the BLQ coefficients the
  user supplies (no ocean tide model is bundled). Drift is linear between base readings.
- Without N (field, model or grid), orthometric heights give the classical anomalies (stated). EGM96 is a global
  model of degree 360 (about 55 km resolution): a national geoid grid is more accurate where one exists.
- The terrain correction assumes the DEM and the station elevations share the same vertical datum, and the DEM
  covers the correction radius (missing cells are counted).
- The terrain correction is computed at a single reduction density, the same as the Bouguer density.

## References

- NIMA (2000). TR8350.2: *Department of Defense World Geodetic System 1984*, 3rd ed.
- Hinze, W.J., Aiken, C., Brozena, J., et al. (2005). New standards for reducing gravity data: the North American
  gravity database. *Geophysics* 70(4), J25–J32.
- Longman, I.M. (1959). Formulas for computing the tidal accelerations due to the moon and the sun. *J. Geophys.
  Res.* 64(12), 2351–2355.
- Bullard, E.C. (1936). Gravity measurements in East Africa. *Phil. Trans. R. Soc. London A* 235, 445–531.
- LaFehr, T.R. (1991). An exact solution for the gravity curvature (Bullard B) correction. *Geophysics* 56(8),
  1179–1184.
- Argast, D., Bacchin, M., Tracey, R. (2009). An extension of the closed-form solution for the gravity curvature
  (Bullard B) correction in the marine and airborne cases. *ASEG Extended Abstracts* 2009, 1–6.
- Nagy, D. (1966). The gravitational attraction of a right rectangular prism. *Geophysics* 31(2), 362–371.
- Plouff, D. (1976). Gravity and magnetic fields of polygonal prisms and application to magnetic terrain
  corrections. *Geophysics* 41(4), 727–741.
- Blakely, R.J. (1995). *Potential Theory in Gravity and Magnetic Applications*. Cambridge University Press, ch. 7, 9.
- Agnew, D.C. (2012). *SPOTL: Some Programs for Ocean-Tide Loading*. SIO Technical Report, Scripps Institution of
  Oceanography.
- Petit, G. & Luzum, B. (eds.) (2010). *IERS Conventions (2010)*. IERS Technical Note 36, ch. 7 (HARDISP).
- Cartwright, D.E. & Tayler, R.J. (1971). New computations of the tide-generating potential. *Geophys. J. R. astr.
  Soc.* 23, 45–74; Cartwright, D.E. & Edden, A.C. (1973). Corrected tables of tidal harmonics. *Geophys. J. R. astr.
  Soc.* 33, 253–264.
- Li, X. & Götze, H.-J. (2001). Ellipsoid, geoid, gravity, geodesy, and geophysics. *Geophysics* 66(6), 1660–1668.
- Lemoine, F.G. et al. (1998). *The Development of the Joint NASA GSFC and the National Imagery and Mapping Agency
  (NIMA) Geopotential Model EGM96*. NASA/TP-1998-206861.
- Wenzel, H. (1985). Hochauflösende Kugelfunktionsmodelle für das Gravitationspotential der Erde.
  *Wiss. Arb. Univ. Hannover* 137.
