# Coordinate reference systems and measurement

<!-- docs-header -->
[Documentation](../README.md) › [Scientific reference](README.md)

> Rules for coordinate reference systems — assignment versus transformation, missing CRSs — and how distances, areas and map scale are measured.
<!-- /docs-header -->

## CRS handling rules

1. **Transformation and assignment are distinct.**
   - Transformation changes coordinate values using a PROJ pipeline (reprojection operations, export to another CRS, the coordinate tool).
   - Assignment only declares what the existing numbers mean. It is allowed **only** for sources without a CRS, is required for them, and is recorded as `crs_origin = user_assigned` with a warning in provenance.
2. Assigning a CRS different from the one a source declares is refused. Use a reprojection instead.
3. The CRS is stored as WKT2 (authoritative) plus an EPSG code when it is identified with ≥ 90 % confidence. Custom CRSs are preserved.
4. Axis order is always x = easting/longitude, y = northing/latitude (`always_xy=True`).
5. The PROJ pipeline and its stated accuracy are reported by the transformation tool. When no grid-based datum shift is available offline, PROJ may use a ballpark transformation. The accuracy is then reported as unknown.

## Display vs. analysis

- The map is rendered in Web Mercator (EPSG:3857). Areas and distances measured on the map are **not** computed in 3857.
- Interactive measurement uses **geodesics on the WGS 84 ellipsoid** (Karney, 2013, via geographiclib). This is exact to machine precision for the ellipsoid; it is not a planar approximation.
- Feature measures shown in Identify are:
  - planar in the dataset's projected CRS (with the unit stated), or
  - geodesic for geographic CRSs.
- The cursor read-out in a projected CRS uses proj4js and is **for display only**. It has no grid shifts. All stored or computed coordinates go through PROJ on the server.

## Map scale

- Ground resolution: m/px = 2πR·cos φ / (512·2^z), with R = 6 378 137 m and MapLibre's 512-px tiles.
- The scale denominator assumes the OGC standardized rendering pixel of 0.28 mm, so 1:N on screen depends on the real physical pixel size.

## Validation (tests)

- WGS 84 → UTM 23S at (−45°, 0°) gives (500 000, 10 000 000) by definition of UTM.
- WGS 84 → Web Mercator matches the closed-form spherical Mercator to 1e-6 m.
- A UTM ↔ geographic round trip agrees within 1e-6 m.
- Vector reprojection output matches pyproj applied independently to 1e-10 degrees.
- Geodesics:
  - 1° of longitude on the equator = a·π/180 (to 1 mm).
  - The meridian arc 0–1° = 110 574.389 m (to 1 cm).
  - Polygon area does not depend on ring orientation.

## References

- Karney, C.F.F. (2013). Algorithms for geodesics. *J. Geodesy* 87, 43–55.
- PROJ contributors. PROJ coordinate transformation software library. https://proj.org
- OGC 05-078r4, Styled Layer Descriptor (standardized rendering pixel 0.28 mm).
