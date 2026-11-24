# Map layouts (print composer)

Open it from *Layout ▸ New map layout* or the printer icon.

## What a layout contains

| Element | Details |
|---|---|
| Page | A4, A3, A2, A1 or Letter; landscape or portrait. The template places the map frame with an information panel on the right (landscape) or at the bottom (portrait). |
| Map frame | Rendered offscreen at a **print scale you set** (1:N). The scale is exact at the frame centre. Layers, styles and visibility come from the current map. Interactive overlays (sketches, measurements, selection halos) are excluded. |
| Coordinate grid | Lines of constant easting/northing (or longitude/latitude) in any CRS, computed **on the server with PROJ** and densified, so they are correctly curved and rotated on the display projection. The interval is set by you or chosen automatically (1-2-2.5-5 series). Labels go on all four sides. |
| Legend | Generated from the visible layers and their styles, listing only values present in the data:
  - structural symbols by type;
  - line certainty classes and fault decorations;
  - categories with lithological patterns, and graduated classes;
  - raster colour ramps with min/max and band description;
  - active layer filters.

  If there are too many entries for the panel, the rest are omitted and the number is stated. |
| Scale bar | Alternating segments with a round length (1-2-5 series), drawn for the frame's print scale. |
| North arrow | True north. The map is always north-up (bearing 0). |
| Scale / CRS block | Scale at the map centre; display projection and its **scale variation within the frame**; project CRS; grid CRS and interval; **meridian convergence** and **point scale factor** at the centre (PROJ). |
| Text | Title, subtitle, author, organisation, date, data sources (pre-filled from the visible datasets: source file and CRS), notes. |
| Notices | A red notice is printed automatically when visible data are synthetic. The footer records the software version, date and frame resolution. |

## Exports

| Format | How |
|---|---|
| **SVG** | Vector text, grid, legend and decorations; the map frame embedded as PNG at the export DPI. |
| **PDF** | jsPDF + svg2pdf.js in the browser (vector text and graphics); the map frame embedded as JPEG (quality 0.95) to keep exports fast and compact. Document properties include the title and author. |
| **PNG** | The whole page rasterised at the export DPI. |

If the requested DPI × frame size exceeds the GPU renderbuffer limit, the frame is rendered at the highest possible DPI and a warning is shown. The effective DPI is printed in the footer.

## Accuracy notes (verified by tests)

- A print scale of 1:N sets the MapLibre zoom so that 1 CSS pixel (0.2646 mm) covers N × 0.2646 mm on the ground at the centre latitude. The unit test checks this to 1e-4 relative.
- **End-to-end check:** in the exported SVG of a 1:25 000 layout, adjacent 1000 m UTM grid lines are 40.0 ± 0.15 mm apart.
- Web Mercator scale varies as 1/cos φ. The variation across the frame is computed and printed; for typical geological map frames it is below 0.1 %. At small scales over large latitude ranges it becomes significant, and the printed value says so.
- Meridian convergence and point scale factor come from PROJ (`Proj.get_factors`). Tests: zero convergence and k₀ = 0.9996 on the UTM central meridian; |γ| ≈ Δλ·sin φ one degree off it.
- Grid lines: points along each line are checked against an independent pyproj transformation to 1 mm.

## Persistence

Layouts are stored in the project document (`state.layouts`) with page settings, centre, scale, texts, grid options and element switches. They are saved with the project and reopened from the *Layout* menu.

## Limitations

- Fixed templates: elements cannot yet be freely positioned or resized.
- Rotated map frames are not supported.
- No overview/inset map. No multi-page atlas.
- Attribute text labels on the map are not rendered (no glyph server). Dip and plunge values are.
- Fonts in PDF are the standard PDF Helvetica.
