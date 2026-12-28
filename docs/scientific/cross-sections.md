# Geological cross-sections

<!-- docs-header -->
[Documentation](../README.md) › [Scientific reference](README.md)

> Geometry of geological cross-sections: section coordinates, topographic profiles, projected drillholes, apparent dips, vertical exaggeration, interpretation, ties and fence diagrams.
<!-- /docs-header -->

<!-- toc -->
**Contents**

- [Section definition](#section-definition)
- [Section coordinates](#section-coordinates)
- [Topographic profile](#topographic-profile)
- [Drillholes](#drillholes)
- [Map layers](#map-layers)
- [Apparent dip and plunge](#apparent-dip-and-plunge)
- [Vertical exaggeration (VE)](#vertical-exaggeration-ve)
- [Interpretation](#interpretation)
- [Exports](#exports)
- [Comparing sections and ties](#comparing-sections-and-ties)
- [Fence diagrams and sections in 3-D](#fence-diagrams-and-sections-in-3-d)
- [References](#references)
<!-- /toc -->

Implementation: `backend/terraforge/geology/sections.py` (geometry, pure functions),
`backend/terraforge/services/sections.py` (assembly from datasets), `frontend/src/utils/sectionGeom.ts`
(display geometry), `frontend/src/components/Sections.tsx` (viewer and interpretation editor).

## Section definition

A section is a polyline **A → A′** with any number of vertices (bends are allowed), stored in a
**projected CRS with metre units**. The CRS is chosen explicitly when the section is created. The default
proposed is the project CRS when it is projected, then the CRS of a drillhole dataset, and otherwise the UTM
zone of the line midpoint. The proposal is shown in the dialog and never applied silently. A line drawn on
the map in longitude/latitude is **transformed** into that CRS (PROJ), not relabelled.

The **projection half-width** `w` defines a corridor either side of the line. Only data inside the corridor
are projected onto the section.

## Section coordinates

Every map point (x, y) is located by:

- **chainage** `d`: distance from A along the polyline to the foot of the perpendicular on the nearest segment;
- **offset** `o`: signed perpendicular distance to that segment. **Positive offset = left of A → A′.** With A
  drawn on the left of the section view, the viewer stands on the right-hand side of the line, so a positive
  offset means the object lies *behind* the section plane.

Points whose perpendicular foot falls before A or after A′, or with `|o| > w`, are excluded. Projection is
orthogonal and **elevations are unchanged**. Every projected object keeps its offset, and the viewer shows it
(for example `SYN-DH-03 (+12 m)`). Projected data are never presented as lying on the section line.

At a bend, the nearest segment is used. Points near a sharp bend can be equidistant from two segments; this
is a known limitation of projecting onto polyline sections.

## Topographic profile

The DEM is sampled every `step` metres (default: DEM pixel size), always including the vertices and A′.

- **Bilinear interpolation** of the four surrounding pixel centres. Points within half a pixel of the raster
  edge are clamped to the edge pixels.
- A sample whose neighbourhood touches a NoData cell, or that lies outside the raster, is **NaN**. Gaps are
  drawn as gaps and counted in the warnings, never filled.
- Very long sections (more than 16 million pixels in the window) read a DEM averaged by an integer factor.
  The factor is reported in the warnings.
- The DEM CRS may differ from the section CRS: sample points are transformed into the DEM CRS.

Verified: on an analytic plane the profile equals the plane to 1e-3 m, and a NoData block appears as a gap of
the expected extent (`tests/test_sections_api.py`).

## Drillholes

Hole trajectories are **recomputed** by minimum curvature from the stored collar and surveys, with the same
code and conventions as at import (see [drillholes.md](drillholes.md)). Traces are sampled every 2 m and at
every survey station, then projected. A hole is shown when part of its trace lies inside the corridor. Trace
segments outside the corridor are drawn dashed.

Interval strips (for example lithology) are positioned along the same arc, so interval boundaries keep the
accuracy of the desurvey. Colours reuse the categories of the interval layer on the map when it exists.

If the drillhole dataset is in another CRS, positions are transformed horizontally. Elevations are kept, and
a warning says so. The viewer compares each collar elevation with the DEM at the collar. A difference greater
than 5 m raises a warning, because it usually means the vertical datums differ.

Verified with a synthetic hole collared 150 m from the line and drilled towards it at −60°. The bottom offset
is 150 − 200·cos 60° = 50 m, and the elevation drop is 200·sin 60°. Both match to 1e-3 m.

## Map layers

| Geometry | What is computed |
|---|---|
| Polygons (e.g. geological units) | Intersection with the line → chainage intervals `[d0, d1]` with the unit code and colour (surface geology strip). |
| Lines (contacts, faults) | Crossing points with the line; the acute angle between the trace and the section; the apparent dip if the feature has dip direction and dip. Overlapping (collinear) parts are reported with `coincident = true`. |
| Points with orientations | Projected (d, o); apparent dip (planes) or apparent plunge (lines). Elevation from the point Z if present, otherwise from the DEM at the point's own location; none if neither exists. |
| Other points | Projected (d, o, z). |

Fields are found from the bound geological schema roles (`dip_direction`, `dip`, `strike_rhr`, `trend`,
`plunge`, `azimuth_reference`, `declination`, `unit_code`, `color`), falling back to usual field names.

## Apparent dip and plunge

For a plane with dip direction `δd` and dip `δ`, cut by a vertical section of azimuth `α`:

    tan(δ_app) = tan(δ) · cos(α − δd)

The value is positive when the trace dips towards A′. The angle between strike and section is also reported
(90° = section along the dip). Reference: Ragan (2009), ch. 2.

For a line with trend `t` and plunge `p`:

    tan(p_app) = tan(p) / |cos(t − α)|

The value is signed in the same way. The angle between the line and the section plane, `asin(|cos p · sin(t − α)|)`,
is reported so that strongly oblique lineations are recognisable.

### North references

The section azimuth `α` is a **grid azimuth** of the section CRS. Measurement azimuths are converted before
use:

- **true north** (default; configurable per section, overridden by a per-record `azimuth_reference` field):
  rotated by the grid azimuth of true north at the measurement point;
- **grid north**: grid of the layer CRS → true → section grid;
- **magnetic north**: the declination field is added when present. Otherwise the value is used uncorrected,
  flagged with `*` in the viewer and counted in the warnings.

The grid azimuth of true north is computed numerically: a 1e-5° step along the meridian is projected and its
direction measured. This avoids any dependence on the sign convention of "meridian convergence". The tests
compare it with PROJ's `get_factors` (same magnitude, first-order `Δλ·sin φ` sign). The apparent dip of a
fault in UTM 23S, about 1° from the central meridian, is checked against an independent geodesic computation
(`pyproj.Geod`).

## Vertical exaggeration (VE)

VE is **display only**. The viewer uses vertical pixels per metre = VE × horizontal pixels per metre exactly
(unit-tested). Angles are drawn as `atan(VE · tan θ)`. The value `V.E. ×N` is printed in the section title
block and in the vertical scale bar.

All stored geometry — topography, interpretation — is in **true metres**. The E2E test draws a line on a
VE 2 section and checks that the stored slope is half the screen slope.

## Interpretation

Interpretation objects are lines (role: contact, fault, horizon, other) and unit polygons. They have a label,
unit code, colour, certainty and notes, and are stored on the section as `(d, z)` vertices.

- Stored **separately from observed data**. Marked `data_status = interpreted` in every export.
- Drawn with distinct styles. Inferred, approximate and concealed lines are dashed.
- Editing: draw, drag vertices, delete, undo. Optional **snapping to observations**: interval contacts,
  surface crossings, measurement points.
- Saving uses optimistic concurrency: a save based on an outdated version is refused (HTTP 409).
- Validation: at least 2 vertices for a line and 3 for a polygon; finite numbers; unique ids. A warning is
  given for self-intersecting polygons and for vertices beyond the section ends.

**3-D export**: `GET /api/sections/{id}/interpretation.geojson` converts `(d, z)` back to `(x, y, z)` in the
section CRS along the polyline. These points can feed 3-D modelling (planned GemPy surface points, Phase 6).

## Exports

- **SVG**: the drawing as shown, without editing handles.
- **PDF**: the drawing scaled to a 420 mm (A3) width. A line states the resulting horizontal and vertical
  scales. Checked by measuring tick spacing in the PDF: 1 000 m = 73.79 mm → 1:13 553 as printed. Non-Latin-1
  symbols (′, →, −) are replaced for the standard PDF fonts.
- **Interpretation GeoJSON** (3-D, see above).
- The section definition and interpretation are part of the project file (`.tfproj.json`) and are copied when
  a project is duplicated. Dataset references are remapped.

## Comparing sections and ties

Two to four sections can be drawn together (*Cross-sections* panel ▸ tick the sections ▸ *Compare selected*).

- **One scale for all.** Every section uses the same horizontal scale, the same VE and the same elevation range.
  The longest section fills the width, so a section half as long is drawn half as wide. Without this, two
  drawings that look alike can differ by a factor in scale, and slopes cannot be compared.
- **Ties.** A tie is a point where two section lines cross. There, both sections share the same vertical line,
  so an interpreted surface must have the same elevation on both. Ties are found by exact segment-by-segment
  intersection of the two polylines.
  - When both sections use the same CRS, the lines are intersected in that CRS.
  - When the CRSs differ, the second line is first densified every 25 m and then transformed. A straight segment
    in one projected CRS is a curve in another, so transforming only its two ends would move the crossing. The
    chainage on each section is then computed in that section's own CRS.
  - Checked: with one section in UTM 23S and the other in SIRGAS 2000 / Brazil Polyconic, finding the crossing in
    either CRS gives the same point (within 1 cm) and the same chainages (within 5 cm).
  - The angle between the lines at a tie is measured on the ellipsoid, from the geodesic azimuth of each line.
    An angle measured in a projected CRS would depend on that CRS: the Polyconic projection is not conformal, and
    in the test above it changed the angle by 0.08°. Below 15° a warning says that the tie position is
    sensitive to small changes of the lines.
  - Where two lines run along each other (collinear overlap), no single tie point exists; this is reported
    instead.
- **Mis-ties.** At each tie, interpreted lines (contact, fault, horizon, other) with the same role and name
  (label, else unit code) are compared. The table lists where each line crosses the tie vertical on each
  section, and Δz = z(B) − z(A) in true metres when each side has exactly one crossing. A line that crosses
  the vertical more than once, such as a recumbent fold, lists every crossing and gets no single Δz. Rows above
  a chosen tolerance (default 5 m) are flagged.
  - Unnamed lines and unit polygons are not compared.
  - The topography of each section's DEM at the tie is shown too. A difference there points to different DEMs
    or vertical datums.
- The comparison can be exported as one SVG with all drawings, one above the other.

## Fence diagrams and sections in 3-D

![Fence diagram of two sections of the demo project (synthetic data, V.E. ×2)](../img/fence-diagram.png)

A section is drawn in its own plane of chainage d and elevation z. In map space that plane is a vertical
"fence" standing on the section line and folded at each of its bends. *Cross-sections* panel ▸ tick 1 to 12
sections ▸ *Fence diagram (3-D)* shows the ticked sections together in 3-D. The 3-D model viewer can also show
every section of the project inside the model (*Sections* box).

- **Placement.** A point (d, z) of a section is placed at the point of the section line at chainage d, at its
  own elevation. This is the same mapping as the 3-D GeoJSON export. Nothing is re-projected or re-interpreted:
  the 3-D view shows exactly what was drawn on each section.
- **Bends.**
  - An interpreted line gets an extra vertex wherever it crosses the chainage of a bend, with the elevation
    interpolated linearly in d, so it follows the folded panel. Joining its original vertices directly in map
    space would cut across the corner.
  - A unit polygon is cut at the bends into pieces, one for each flat panel segment (shapely intersection with
    the strip between two bend chainages). Each piece is triangulated in its own (d, z) plane and then placed in
    3-D. The pieces add up to the original area exactly.
- **One CRS.**
  - All sections are shown in one projected CRS: the first section's, or the model's in the model viewer.
  - When a section uses another CRS, its line and the edges of its interpretation are densified every 25 m
    before they are transformed, as for ties.
  - Checked: a dogleg section in UTM 23S shown in UTM 24S puts its bend vertex at the exact transform of the
    bend, within 1 mm.
- **What is shown.**
  - Each section's plane, between the elevation limits of its view.
  - Unit polygons in the unit's colour, and lines by role. Inferred or uncertain lines are dashed.
  - The topographic profile.
  - The drillholes of each section's data selection, at their true desurveyed positions. Each hole is shown once,
    even when it is used by several sections. A hole can lie off the section planes, within the projection width,
    which is why the 2-D section shows it projected.
  - The interval values of the drillholes, as coloured tubes.
  - A vertical orange line at each tie between two sections, found as described above.
  - Optionally, a DEM surface around the fence, sampled bilinearly on a grid of at most 160 × 160 nodes.
- **Vertical exaggeration** applies to the whole scene.
- **Tests** (synthetic data with analytic answers):
  - A fault drawn across a bend gets its vertex exactly at the bend, at the interpolated elevation.
  - A unit polygon spanning the bend becomes two pieces, one on each leg, and their total area equals the
    original.
  - Topography on both legs equals the planar DEM to within 1 mm.
  - A vertical hole and a hole inclined 60° towards 180° end at their analytic positions.
  - The tie of two crossing sections lies at the crossing point.
  - The DEM surface equals the plane.


- Orthogonal projection only. Projection along the fold axis or the structural plunge is not implemented.
- The vertical datums of the DEM and drillholes are assumed identical. A misfit above 5 m raises a warning.
- Map line crossings without orientation attributes show position only. No dip is assumed.
- One interval table and colour field per section view at a time.
- Fence diagrams show the interpretation as drawn on each section. They do not build surfaces between sections:
  joining interpreted lines across sections into surfaces is a modelling step. Use the 3-D geological model, with
  the section interpretation as a source.
- Mis-ties are checked only where section lines cross. Sections that do not cross cannot be tied.

## References

- Ragan, D.M. (2009). *Structural Geology: An Introduction to Geometrical Techniques*, 4th ed. Cambridge
  University Press.
- Groshong, R.H. (2006). *3-D Structural Geology*, 2nd ed. Springer. Ch. 7 (cross-sections, data projection,
  vertical exaggeration).
- Sawaryn, S.J., Thorogood, J.L. (2005). A compendium of directional calculations based on the minimum
  curvature method. *SPE Drilling & Completion* 20(1), 24–36.
