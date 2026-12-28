# Map layouts (print composer)

<!-- docs-header -->
[Documentation](README.md) › User guide

> The print layout composer: a map frame at a true print scale, coordinate grid, legend, atlas pages and export to PDF, SVG and PNG.
<!-- /docs-header -->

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
| Location map (inset) | Optional. The same visible layers rendered a second time, around the same centre, at a smaller scale; the map frame's extent is outlined in red (a red cross when the frame would be under 1 mm). Scale 1:N entered, or automatic (the frame spans about a fifth of the inset's width, rounded to a 1-1.25-2-2.5-5 series). Placed by default in the frame's lower-left corner; it can be moved and resized. The composer warns when the inset is not at a smaller scale than the frame or barely shows more than it. Layers: by default the layers visible in the frame; untick *Location map: same layers as the map frame* to choose any project layers (for example a regional geology layer hidden in the main map). Chosen layers are drawn whatever their visibility in the main map, in the main draw order, and are not listed in the legend. There is no separate basemap: the inset shows the project's own layers. |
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

## Atlas (one page per feature)

Tick *Atlas* and choose a **coverage layer** (map sheets, prospects, drill targets, geological units…): the layout
gets one page per feature, at most 200.
- **Page order:** by a field (numbers numerically, text in natural order, blanks last), then by feature id.
- **Scale:** *fit each feature* finds the scale at which the feature's extent plus the margin (% of its width and
  height on each side, default 10) fills the frame, and by default rounds it **up** to 1, 1.25, 2, 2.5 or 5 × 10ⁿ, so
  the feature always fits. *Layout scale* keeps the layout's scale and only centres each page on its feature. Point
  features keep the layout's scale.
- The extent is measured as the renderer draws it (Web Mercator metres × cos of the centre latitude, the scale being
  exact at the frame centre), so the fit is exact on the limiting side (unit test against the renderer's zoom rule).
- **Text:** `{field}` in the title, subtitle or notes is replaced by the feature's value; `{page}` and `{pages}` by the
  page numbers. Unknown names stay as typed.
- The preview shows one page at a time (◀ ▶). **PDF** export writes every page into one file, rendered one after the
  other at the export resolution; SVG and PNG export the page shown. Positions, legend, grid, inset and annotations
  are the same on every page.
- **Page feature:** outlined in magenta (default), outlined with everything else in the frame lightened (white at
  55 % opacity outside the feature), or not marked. The marking is vector (SVG/PDF), drawn over the map image and
  clipped to the frame; points get a circle.

## Arrangement and annotations

The template places the map frame, title, legend, information block, north arrow and scale bar automatically.

**Moving and resizing elements** (*Arrangement*, on by default):
- Each element is a box over the preview: drag it to move it, and drag its corner to resize it, in 1 mm steps.
- **Alignment guides:** while dragging, an edge or the centre of the box snaps to the edges and centres of the other
  elements and of the page when within 2 mm, and a dashed guide line shows what it aligned to. Snapped positions are
  kept to 0.1 mm. Hold *Alt* to move freely.
- Positions are stored as millimetres from the page's top-left corner. Boxes are kept on the page with a minimum
  size.
- *Automatic arrangement* discards all stored positions.

**How each element fits its box**:

| Element | Behaviour in its box |
|---|---|
| Map frame | Resizing changes the area shown; the **scale stays the one entered**. Verified: at 1:25 000 the 1000 m grid lines remain 40.0 mm apart after the frame is shrunk. |
| Scale bar | Chooses the longest round length that fits the box. |
| North arrow | Scales with the box height. |
| Legend | Rows shrink down to 3.4 mm; entries that still do not fit are omitted with a printed notice and a composer warning. |
| Title, information | Wrapped to the box width; a box too small for its text produces a warning. |

**Text annotations** (*Add text*) are free texts with:
- several lines;
- size in typographic points;
- bold, colour and rotation.

They are dragged on the page like the other elements.

## Persistence

Layouts are stored in the project document (`state.layouts`) with page settings, centre, scale, texts, grid options,
element switches, element positions (`items`) and annotations. They are saved with the project and reopened from the *Layout* menu.

## Limitations

- Rotated map frames are not supported.
- One location map per layout, without a basemap of its own.
- Atlas: at most 200 pages; the legend is the same on every page (not filtered to the page's extent); "lightened"
  marks polygon features only.
- Attribute labels are drawn with the fonts installed on the computer, so their typeface can differ between computers.
- Fonts in PDF are the standard PDF Helvetica.
