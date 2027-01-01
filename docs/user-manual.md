# User manual

<!-- docs-header -->
[Documentation](README.md) › User guide

> Task-by-task guide to the application: projects, data, the map, editing, processing, export and every geology and geophysics workspace.
<!-- /docs-header -->

<!-- toc -->
**Contents**

- [1. Projects](#1-projects)
- [2. Adding data](#2-adding-data)
- [3. Navigating](#3-navigating)
- [4. Layers](#4-layers)
- [5. Inspecting](#5-inspecting)
- [6. Editing vector layers](#6-editing-vector-layers)
- [7. Processing](#7-processing)
- [8. Exporting](#8-exporting)
- [9. Coordinate transformation tool](#9-coordinate-transformation-tool)
- [10. Geological mapping](#10-geological-mapping)
- [11. Structural analysis](#11-structural-analysis)
- [12. Map layouts](#12-map-layouts)
- [13. Drillholes](#13-drillholes)
- [14. Geological cross-sections](#14-geological-cross-sections)
- [15. Magnetics](#15-magnetics)
- [16. Gravity](#16-gravity)
- [17. Resistivity and IP](#17-resistivity-and-ip)
- [18. Radiometrics](#18-radiometrics)
- [19. Seismic (SEG-Y)](#19-seismic-seg-y)
- [20. Electromagnetics (FDEM / TDEM)](#20-electromagnetics-fdem--tdem)
- [21. 3-D geological model](#21-3-d-geological-model)
- [22. Point clouds (LAS/LAZ)](#22-point-clouds-laslaz)
- [23. Raster tools](#23-raster-tools)
- [24. Accounts, sharing and the audit log (multi-user servers)](#24-accounts-sharing-and-the-audit-log-multi-user-servers)
<!-- /toc -->

## 1. Projects

- **Start screen**:
  - Create a project (name, description, project CRS).
  - Open an existing one.
  - Open a `.tfproj.json` file.
  - **Demo project**: build it (the first time) or open it. The demo is built from **synthetic** sample data by the
    server, running every import and processing step for real, so it takes about 10–15 minutes; a progress bar shows the
    current stage. **Rebuild** deletes the existing demo project and builds it again.
- **Demo tour** (opens with the demo project; **Help ▸ Demo tour** reopens it): 27 steps, each with a short
  explanation and a **Show me** button that turns on the right layers, zooms to them and opens the right panel or
  viewer: the geological map, stereonet, drillholes, variography, declustering, indicator kriging, co-kriging,
  cross-section, fence diagram, 3-D model, magnetics, kriging of the magnetic grid, levelling, gravity,
  resistivity/IP, radiometrics, seismic, electromagnetics, EM 1-D models, laterally constrained EM inversion,
  airborne EM, lidar, map layout and processing history. A step whose data are not in
  the project (a demo built by an older version) is shown as unavailable: rebuild the demo.
- **Project ▸ Save** (Ctrl+S) stores the layer tree, styles, view and bookmarks.
  - Changes are autosaved separately every few seconds.
  - If the browser or server stops unexpectedly, reopening the project offers to **recover** the autosaved state.
- **Project ▸ Validate** checks that:
  - every layer references an existing dataset;
  - the original files exist and still match their SHA-256 checksums.
- **Project ▸ Save as copy** duplicates the project, its datasets and their files.

## 2. Adding data

**Layer ▸ Add data** (Ctrl+I), or drop files on the wizard.

1. Files are uploaded and **inspected**: format, layers, CRS, fields and a preview.
2. For a GeoPackage, tick the layers to import.
3. For CSV/XYZ tables, choose the X, Y and optional Z columns.
4. If the source has **no CRS**, you must pick the CRS the coordinates were recorded in. Nothing is guessed, and the choice is recorded in provenance.
5. **Import** shows a summary with feature counts, invalid geometries and rows without coordinates.

A table with **no coordinates at all**, such as a magnetic base-station record (time, value) or laboratory results,
can be imported with *No coordinates: import as an attribute table*. Its rows have no geometry, so there is nothing to
draw or zoom to, but its attribute table opens like any other layer's and processing operations can read it.

Rasters are added beneath vector layers. Original files are kept unchanged. Download one from *Layer properties ▸ Metadata*.

### From web services (OGC, STAC)

**Layer ▸ Connect to OGC / STAC service** accepts the address of a WMS, WMTS, WFS, OGC API or STAC catalog, for
example `https://geoservicos.sgb.gov.br/geoserver/wms` for the Brazilian Geological Survey.

1. **Connect.** The service's layers are listed with tags: *map* means the layer can be shown on the map; *data* means
   its features can be imported; *items* means it is a STAC collection to search.
2. **Select a layer** to see its description, extent, CRS list, formats and keywords.
3. Act on the layer:
   - **Add to map**: the layer is drawn by the browser from the server. For a WMS, choose the style first.
   - **Download and import**: features become a project dataset. Set a maximum, and optionally limit the request to
     the current map view.
   - **Search** (STAC): filter by dates and the current view, then use *import raster* / *import vector* on an asset.
4. **Save** keeps the connection in the project for next time.

Layers that cannot be used show the reason, for example "not offered in Web Mercator". Details, security notes and
limitations: [web-services.md](web-services.md).

## 3. Navigating

- Mouse: wheel to zoom, drag to pan, right-drag to rotate.
- Click the north arrow to reset the rotation.
- Type a scale (e.g. `1:25000`) in the status bar.
- Toolbar arrows give the previous and next extent.
- **Bookmarks** save named views with the project.
- **Additional map views** (*View ▸ Add map view*, up to 3) are shown beside the main map, for example to compare a
  reduced-to-pole grid with its derivative, or geology with magnetics. Each view has:
  - its own layer list (*Layers* button); the draw order and styles follow the main layer list;
  - a synchronisation mode: **linked** (same centre, scale and rotation as the main map, in both directions),
    **same centre** (own scale) or **independent**;
  - a red cross-hair showing where the cursor is in the other map.
  Editing, selection, identify and measuring work in the main map only. Views, with their names, layers and
  synchronisation, are saved with the project.
- Coordinate display (click *Project CRS* in the status bar): decimal degrees, DMS, or any EPSG CRS.

## 4. Layers

- **Visibility** with the eye icon. **Order** by drag-and-drop or the arrows.
- **Groups**: drop a layer onto a group's middle area.
- **Rename** by double-clicking the name.
- **Layer properties** (double-click the row):
  - Symbology:
    - single symbol, categorized (*Classify* uses a `color` attribute when present), or graduated (equal interval);
    - for rasters, pseudocolor or RGB, min/max or 2–98 % stretch, and a histogram;
    - **labels from an attribute**: size (CSS pixels; 12 px ≈ 9 pt in a layout), colour, white halo, a fixed number
      of decimals for numeric fields (rounded half away from zero, with thousands separators), and a scale limit
      (*Only at scales above 1:N*). Labels that would overlap are left out unless *draw overlapping labels* is ticked;
      symbols themselves are never hidden. Points are labelled beside the symbol, lines along the line, polygons
      inside (one label per map tile the polygon crosses). Labels are drawn with the fonts installed on the
      computer, without a glyph server, so they also work offline; the typeface can differ between computers.
  - Filter.
  - Metadata (CRS and its origin, extent, source and checksum, fields).
  - Statistics.
  - Provenance.
- **Removing a layer** asks whether to also delete the dataset permanently.

## 5. Inspecting

- **Identify** (i): click to list attributes of visible vector features and raster pixel values. Visible WMS and WMTS layers
  that the service marks as queryable are asked too (`GetFeatureInfo`); their answers appear under the layer
  name. This sends the clicked point to that service.
- **Select**: click, Shift+click or drag a box on the **active** layer. Selections are highlighted on the map and in the attribute table.
- **Attribute table**:
  - Sort by clicking a header; page through rows.
  - *Selected only* and the layer filter restrict the rows.
  - Double-click a row to zoom to the feature.
- **Measure distance or area**: click vertices, double-click to finish, Esc to clear. Results are geodesic (WGS 84).

## 6. Editing vector layers

1. Select a vector layer and press the **pencil** icon to start editing.
2. **Add feature**: click vertices, then double-click or press Enter to finish. Backspace removes the last vertex; Esc cancels. Points are created with a single click.
3. An attribute form opens after each new feature. Values are validated against the field types.
4. **Modify** mode:
   - Click a feature.
   - Drag a vertex to move it.
   - Drag a midpoint to insert a vertex.
   - Alt+click a vertex to delete it.
   - Every change is saved immediately.
5. **Delete** removes the selected feature(s).
6. **Undo/Redo** apply to this session's edits.
7. **Snapping** (magnet icon) snaps to vertices of the layer within 10 px.
8. Invalid geometries (e.g. self-intersections) are refused with an explanation. Overlapping polygons produce a topology warning.
9. In the attribute table during editing, double-click a cell to edit it, or use *Add field*.

All edits are logged on the server. Original source files are never modified.

## 7. Processing

Open the **Processing toolbox** and pick an operation. Inputs and parameters are validated live, and warnings explain the assumptions (e.g. z-factor). Jobs run in the background. Outputs are added to the map as *processed* datasets.

The **Processing history** lists every run with its parameters, software and library versions, warnings and errors. *Layer properties ▸ Provenance* shows the full lineage of a dataset and exports it as JSON.

The toolbox groups its 55 operations by category (terrain, raster tools, drillholes and block models, 3-D modelling,
magnetics and potential fields, levelling, gravity, resistivity/IP, electromagnetics, radiometrics, seismic, point
clouds, reprojection). Each operation's inputs, parameters, references and limitations are listed in the
[processing operations reference](processing-operations.md); the method and its validation are in the
[scientific reference](scientific/README.md).

## 8. Exporting

*Layer ▸ Export layer*. Formats: GeoPackage, GeoJSON, FlatGeobuf, Shapefile (.zip), CSV+WKT, and COG GeoTIFF for rasters. Vectors can be exported in another CRS (a true transformation).

## 9. Coordinate transformation tool

*Tools ▸ Coordinate transformation*: transform a list of coordinates between any two CRSs. The tool shows the PROJ pipeline and its accuracy.

## 10. Geological mapping

See [geological-mapping.md](geological-mapping.md) for the details. In short:

- *Geology ▸ New geological layer* creates a schema-based layer: units, contacts, faults, folds, structural measurements, samples, and so on.
- Attribute forms offer drop-downs for the allowed values, and the server rejects out-of-range values.
- *Layer properties ▸ Geology* binds an imported layer to a schema, runs QC, and applies the geological symbology:
  - strike/dip and lineation symbols;
  - fault line styles and decorations;
  - lithological patterns.

## 11. Structural analysis

*Geology ▸ Structural analysis* (compass icon):

1. Choose a point layer and state the measurement convention. The fields are suggested, never assumed.
2. Filter by structure type and press **Plot**.

The equal-area or equal-angle stereonet shows:
- poles (planes) or lines;
- optional great circles;
- the Fisher mean with its α95 cone;
- the best-fit girdle and π-axis;
- the eigenvalues, Woodcock K and C;
- the **Bingham** fit (k1, k2) and the 95 % confidence regions of the three eigenvectors. The net draws the region of
  the axis that defines the fabric: the mean axis of a cluster, or the π-axis (girdle pole) of a girdle;
- a rose diagram;
- optional **density contours**: *Kamb (counting cone)* or the smoother *exponential Kamb*, in σ (random data average
  3σ; contours every 2σ) or in multiples of uniform density. The legend under the net states the method, the uniform
  expectation and the maximum; the statistics table gives the maximum's direction and, for Kamb, the counting-cone
  size. The plot warns when fewer than 25 measurements are contoured.

Click points to select the features on the map, and export the plots as SVG and the statistics as JSON. The **orientation converter** (*Geology ▸ Orientation converter*) translates between dip direction/dip, RHR strike/dip and quadrant notation. It also computes poles, lines from rake, and the intersection of two planes.

## 12. Map layouts

*Layout ▸ New map layout* (printer icon) opens the composer:

1. Choose the page and the print scale. *Use map centre* centres the frame on the current view.
2. Fill in the title, author, sources and notes.
3. Choose the grid CRS and interval.
4. *Refresh preview*. With *Arrangement* on, every element is a box on the preview: drag it to move it and drag
   its corner to resize it. The map frame keeps the chosen scale when resized: the area shown changes instead.
   *Add text* places a free annotation (size in pt, bold, colour, rotation), which can be dragged too.
   *Automatic arrangement* restores the template.
5. Export to **PDF**, **SVG** or **PNG**.
   - **Atlas:** tick *One page per feature of a coverage layer*, choose the layer and the page order, and either fit
     each feature (with a margin, scale rounded up) or keep the layout scale. Write `{unit_code}` (any field),
     `{page}` or `{pages}` in the title to label each sheet. The page's feature is outlined (optionally with the rest
     lightened). Browse the pages with ◀ ▶; the PDF contains all of them.
6. *Store in project* keeps the layout, including positions and annotations; save the project to persist it.

The legend follows the visible layers and their current styles. See [map-layouts.md](map-layouts.md) for the accuracy notes and limitations.

## 13. Drillholes

1. *Drillholes ▸ Import* (drill icon): drop the collar, survey and interval CSV files.
2. For each file, confirm its role (collar / survey / interval table) and the column mapping.
3. Choose the CRS of the collars (projected, metres), the depth and elevation units, and **the dip convention used in your files**. The dip convention is mandatory; the wizard only describes the preview values.
4. *Import & desurvey* stores the tables and computes the hole trajectories by minimum curvature. It then adds map layers (collars, traces, one per interval table) and shows the validation summary.
5. The **Drillhole panel** lists the holes with their issue counts and the validation report. Click a hole to open its **strip log**:
   - categorical or numeric tracks, with log scale for assays;
   - survey values;
   - overlaps and gaps marked on the tracks;
   - SVG export.
6. *Identify* on a collar or interval segment offers a link to the hole's log.
7. *ZIP* exports the canonical tables (metres, dip positive downward) and the desurveyed traces. It also includes
   the downhole logs and the edit history.
8. **Downhole logs (LAS / DLIS)**: *Drillholes ▸ Import downhole logs*, or *Import downhole logs (LAS / DLIS)…* in
   the panel. Choose LAS (1.2, 2.0, 3.0) or DLIS files. A LAS 3.0 file with several data sections (e.g. log and core)
   or a DLIS file with several frames gives one row per data set; rows that cannot be imported (a time-indexed frame,
   a section without depth index) are greyed out with the reason. For a DLIS depth unit such as tenths of an inch,
   the row also shows the depth range in metres. Then, for each row:
   - confirm the hole (a name match is suggested);
   - check the depth unit (it is chosen only if the file states none);
   - enter the **depth offset**: 0 when depths are measured from the collar, otherwise the height of the logging
     datum above the collar. When the header names a different datum (e.g. `DREF = RF` with `EDF − EGL = 0.8 m`),
     the dialog shows it and offers a button to use it; it is never applied silently.

   Curves then appear as tracks in the strip log. In *Cross-section ▸ Section & data*, *Downhole log beside the
   holes* draws one curve along every projected hole.
9. **Corrections**: *Edit hole…* in the strip log opens the hole in tabs (collar, survey, one per interval table,
   history). Change values in metres and dip positive downward, give a reason and save. The hole is desurveyed and
   validated again, and the map layers update. *Add hole…* in the panel creates a hole; *Delete hole…* removes one.
   The history keeps who changed what and why, and the original files remain unchanged.
   - *Bulk edit…* changes many holes at once: choose the table (or the collars), optionally a condition (for
     example `LITH = mica schist` or `Au_ppm ≥ 0.1`), and an action. Actions: replace a value, set, multiply (with
     an optional new unit), add, clear, or delete the rows. *Preview* shows how many rows in which holes would
     change, with an example. Give a reason and *Apply*. If someone edited one of those holes in between, nothing
     is applied: preview again.
   - *Edit history…* lists every edit of the dataset, including deleted holes. *Undo from here* brings a hole back
     to its state before that edit, after you give a reason. The undo is itself recorded, so nothing is lost.
10. **Compositing**: *Composite…* in the drillhole panel.
    - Choose the sample table, the fields (with an optional top-cut each) and the output table name.
    - Choose fixed length (with the residual rule) or one composite per domain. Optionally choose a domain table and
      field (e.g. `lithology.UNIT`) and the domain values to composite.
    - Choose length or length × density weighting, the minimum sampled fraction, how unsampled core and values below
      detection are treated, and whether negative numbers mean below detection.
    - Live validation shows errors and warnings before the run.
    - The result is a read-only interval table, shown in the strip log, cross-sections and 3-D model inputs, and a
      map layer.
    - The panel lists the composites, the skipped holes, the means of samples and composites, and the share of the
      accumulation not carried into composites.
    - After the source is edited, the affected holes are listed as out of date; *Run again…* replaces the table and
      its layer.

See [scientific/drillholes.md](scientific/drillholes.md).
11. **Grade statistics**: *Statistics…* in the drillhole panel.
    - Choose a table (samples or composites), a field, optional domains (e.g. `lithology.UNIT`, or `domain` in a
      composite table), the weighting and the treatment of values below detection.
    - The summary table gives n, length, mean, SD, CV, quantiles and the top-cut proposal per domain. Click a row to
      see its histogram, log-probability plot, downhole variogram (with a nugget estimate) and decile analysis.
    - The top-cut proposal follows Parrish's rule and is only a starting point. *Composite with this top-cut…* opens
      the compositing dialog with the cap filled in.
    - Each chart can be exported as SVG; the whole result as JSON.
    - *decluster* weights clustered samples down (cell declustering). Give a cell size, or leave it empty to search
      for the size with the lowest (or highest) mean. The *Declustering* box shows the naive and declustered means,
      the range of the weights and the curve of mean against cell size.
12. **Variography**: *Variography…* in the drillhole panel.
    - Choose the table (composite tables are proposed first, with their domain), the field and the domain value, an
      optional top-cut, and which pairs to use.
    - Set the model rotation (azimuth, dip, rake of the major axis; the axis directions are shown below), then
      *Model axes* to compute variograms along the three axes. Directions, tolerances, bandwidths and the lag can be
      edited.
    - *Compute variograms* draws each direction with the model curve. Point size shows the number of pairs, and the
      dashed line is the data variance.
    - *Compute map* draws a variogram map in a chosen plane with the model range ellipses.
    - *Fit sills and ranges* fits the nugget, sills and ranges (each can be fixed). The warnings say when a range has
      no data along its axis, when a parameter reached its bound, or when the sill is far from the variance.
    - *Save version* stores the model, the experimental variograms and the fit under a name. Saving again adds a
      version, and *Load* restores a saved model.
13. **Block model by kriging**: *Block model…* in the drillhole panel.
    - Choose a saved variogram version. The data (table, field, domain, top-cut) come from it.
    - Set the block size and discretisation, and optionally a 3-D geological model and the units the blocks must lie
      in.
    - Choose ordinary or simple kriging and the search: ellipsoid ranges (default: the variogram ranges), minimum
      and maximum samples, maximum per hole, and the octant limits: *Max per octant*, and *Min octants*, the number
      of sides a block's samples must surround it on. Leave-one-out cross-validation runs by default.
    - *Decluster the data* reports the declustered mean and uses it as the simple-kriging mean.
    - *Grade–tonnage at this block size* computes, before kriging, the expected tonnage and grade above cut-offs of
      true blocks of this size (change of support: discrete Gaussian model and affine correction), next to those of
      the samples. See [scientific/kriging.md](scientific/kriging.md#change-of-support-global-gradetonnage).
    - The panel shows the number of estimated blocks, the means of blocks and data, the mean slope of regression and
      kriging efficiency, the cross-validation result (mean squared standardised error ≈ 1 when the model fits) and
      any warnings.
    - *View* opens the 3-D blocks (colour by estimate, kriging variance, slope, efficiency, samples or distance; a
      cut-off filter; x/y/z clipping; vertical exaggeration; samples), a swath plot along x, y or z, and the curve of
      volume and mean grade above cut-off.
    - Downloads: CSV of the estimated blocks and VTI for ParaView.
    - *Uniform conditioning…* (on a kriged model) treats its blocks as panels and gives, for each panel, the
      expected share of selective mining units (SMUs) above each cut-off, their grade and metal. Set the SMU size
      (it must fit in the panel; the number of SMUs per panel is shown), up to 12 cut-offs, and the Gaussian-model
      options. The result is a new block model listed with a table of SMU tonnage, grade and volume above each
      cut-off, next to the global change of support for comparison. See
      [scientific/kriging.md](scientific/kriging.md#uniform-conditioning-local-change-of-support).
- **Indicator kriging** (*Indicator kriging…*):
  - Make the indicator variograms first: in *Variography…* type a threshold in *Indicator ≤*, compute, fit and save.
    Repeat for each threshold. The y axis then has no unit, and the sill is about p(1 − p).
  - *Multiple indicator* uses one saved indicator variogram per threshold; the variograms of the same data are
    ticked. *Median indicator* uses one variogram and the thresholds you type.
  - Blocks, search, ordinary or simple kriging, and declustering are set as for the ordinary block model.
  - The panel shows the E-type mean against the data mean, how many blocks needed order-relation corrections, and
    the share of the volume above each threshold. *View* colours the blocks by E-type, local variance, the
    proportion above any threshold, or the correction.
  - The proportions are of sample-size volumes within each block, not of mining blocks. Read the warning about the
    upper tail: with few thresholds the top class carries one global mean. See
    [scientific/kriging.md](scientific/kriging.md#indicator-kriging).
  - *SMU support…* (on an indicator model) corrects each block's distribution to mining-unit size: choose a variogram
    of the grades (indicator variograms are not offered), the SMU size and the cut-offs (default: the thresholds).
    The result lists the SMU tonnage, grade and volume above each cut-off next to the indicator model's own
    proportions. See [scientific/kriging.md](scientific/kriging.md#change-of-support-of-indicator-distributions).
- **Co-kriging**:
  - *Coregionalisation…*: choose the table, the primary (the variable to estimate) and the secondary, and
    optionally a domain and top-cuts, then *Compute*. Three plots appear per direction: each variable's variogram
    and their cross variogram, with dashed lines at the variances and the covariance.
  - Set the structures (or *Copy structures from* a saved variogram), then *Fit sills*. The table lists the sills
    of each component and their correlation ("negligible" when a component holds under 1 % of a variable's sill).
    The model is always valid. *Save* keeps it with your variograms, versioned.
  - *Co-kriging…*: choose a saved coregionalisation, the blocks and the search, the number of secondary samples,
    and *Ordinary* or *Standardised*. The panel shows by how much the secondary reduced the estimation variance on
    average. *View* colours the blocks by that reduction, by the variance, or by the secondary weights.
  - Co-kriging pays off when the secondary is sampled more densely than the primary. With both on the same
    intervals the gain is small, and the panel warns. See
    [scientific/kriging.md](scientific/kriging.md#coregionalisation-and-co-kriging).
- **Collocated co-kriging**: in *Block model…*, choose a **Secondary**: a raster (a geophysical grid, say; pick the
  band) or a block model (pick its field; the blocks then take that model's grid). Leave *Correlation ρ* empty to
  compute it from the samples, or type a value. The button becomes *Co-krige*. The model's card shows ρ, the number
  of pairs and the mean weight of the secondary; *View* colours the blocks by the estimate, the variance, the
  secondary value or its weight. A warning appears when ρ is under 0.2: the secondary then barely changes the
  estimates. See [scientific/kriging.md](scientific/kriging.md#collocated-co-kriging).

## 14. Geological cross-sections

1. *Drillholes ▸ New cross-section*, or *Draw section line on map* in the Cross-sections panel.
2. Click the vertices from **A** to **A′**; bends are allowed. Double-click to finish.
3. In the dialog, set:
   - the name;
   - the **projection half-width** (data farther from the line are ignored);
   - the vertical exaggeration;
   - the **section CRS** (projected, metres; the proposal and its reason are shown);
   - the DEM, the map layers to intersect or project, and the drillhole sets with the interval table and colour field;
   - the north reference of structural azimuths.
4. The **section viewer** shows:
   - topography (gaps where the DEM has NoData);
   - a strip with the map units along the line;
   - map line crossings, with apparent dip when the feature has an orientation;
   - structural measurements as apparent-dip symbols. `*` means a magnetic azimuth without declination;
   - drillholes with interval strips. The label gives the offset from the line; dashed trace = outside the corridor.

   The title block always states **V.E. ×N**, the width and the CRS.
5. **Interpretation** tab:
   - draw lines (contact, fault, horizon) or unit polygons; click to add vertices, double-click or Enter to finish;
   - *Snap to observations* attaches vertices to interval contacts and surface crossings;
   - select an object to edit its properties or drag its vertices; Delete removes it; Ctrl+Z undoes.

   *Save interpretation* stores it, in true metres and apart from the observed data.
6. *Section & data*: change the VE, the elevation range, the width or the data selection. The data are re-projected.
7. *Notes*: warnings, assumptions and provenance of the assembled data.
8. Export to **SVG**, **PDF** (A3 width, with the printed horizontal and vertical scales) or **Interp. GeoJSON** (3-D lines and polygons in the section CRS).
9. The section line is drawn on the map with its corridor and A/A′ labels.

See [scientific/cross-sections.md](scientific/cross-sections.md).

10. *Section & data ▸ Grids to profile* draws grid profiles (for example the RTP of the magnetics) above the section, at the same horizontal scale.
11. **Compare sections.** In the Cross-sections panel, tick 2 to 4 sections and click *Compare selected*.
    - All sections are drawn at the same horizontal scale, VE and elevation range. Change the VE or the
      elevation range once for all of them. Show them *one above the other* or *side by side*.
    - Where two section lines cross, the other section's name is marked on each drawing.
    - The **Ties** table lists, at each crossing, the elevation of each named interpreted line on both sections
      and their difference (Δz). Differences larger than the tolerance you choose are flagged. Lines are matched
      by role and name, so give the same label to the same contact on every section.
    - *SVG* exports all drawings in one file.
12. **Fence diagram (3-D).** Tick 1 to 12 sections and click *Fence diagram (3-D)*. The sections stand in 3-D on
    their lines, folded at the bends, with:
    - their interpretation, topographic profiles and drillholes (at their true positions, with the interval colours);
    - the ties where sections cross;
    - optionally, a DEM surface.

    Rotate with the mouse, change the vertical exaggeration, switch each element on or off, and save a *PNG*. In
    the 3-D model viewer, *Sections* shows the project's sections inside the model. See
    [scientific/cross-sections.md](scientific/cross-sections.md#fence-diagrams-and-sections-in-3-d).

## 15. Magnetics

1. Import the survey points: *Layer ▸ Add data*, a CSV/XYZ file with X/Y columns and the CRS declared.
2. *Geophysics ▸ Geophysics panel*: choose the point layer and **register** it:
   - channel (e.g. TMI) and whether it is a total field or an anomaly;
   - units;
   - line field and fiducial field;
   - status (raw / corrected / processed);
   - platform, line spacing, sensor height, date, instrument, and the corrections already applied;
   - the **geomagnetic field direction** (I, D) and where it came from: typed in, or **Compute with IGRF-14** (date, position — prefilled with the layer centre — and height above the WGS84 ellipsoid). Typing over computed values removes the IGRF attribution.
3. **Run QC**. The checks are missing/dummy values, range, spikes (fourth difference with the single-spike signature), gaps, bad and repeated coordinates. Values are never changed.
   - Click a line to see its **profile** with the fourth difference and the flags.
   - *Select on map* selects the flagged records.
4. **Grid** the channel: cell size (default ¼ of the line spacing), method, blanking distance. QC-flagged records are excluded by default.
   - Methods: Clough–Tocher cubic, Delaunay linear, minimum curvature with tension, or **ordinary kriging**.
   - Minimum curvature is exact up to 1 million nodes. Larger grids (up to 16 million) are solved in overlapping tiles: an approximation whose self-check (largest difference between tiles) is recorded in the grid metadata, with a warning when it exceeds 0.1 % of the data range.
   - Ordinary kriging writes two layers: the estimate and the **kriging standard deviation** (uncertainty under the chosen variogram). Choose *Fitted to the data*, or a type and enter nugget, sill, range (and, for anisotropy, the range across and the azimuth of the major axis). **Fit variogram** draws the experimental variogram with the three fitted models; **Use** copies one into the form. Keep *Quadrant search* on for line surveys.
5. *Processing ▸ Toolbox ▸ Geophysics / Magnetics ▸ IGRF removal*: anomaly = TMI − F(IGRF-14) at each record, with one date or a date/date-time column, and a constant height above the ellipsoid or a height column. The new layer is registered as an anomaly with the IGRF field direction at the survey centre.
6. *Processing ▸ Toolbox ▸ Geophysics*: upward/downward continuation, vertical and horizontal derivatives, analytic signal, reduction to the pole or equator, regional–residual.
   - Each grid inherits the units and field direction and records the chain of operations.
   - RTP warns at low latitudes and reports its maximum amplification; downward continuation reports its gain.
7. Show grid profiles in a cross-section (see §14).

See [scientific/magnetics.md](scientific/magnetics.md).

**Levelling.** In *Processing ▸ Geophysics*:
- **Diurnal correction (base station)** subtracts the base-station variation, interpolated in time, from the total
  field. The base values come from a base-station layer (time and value fields) or from a column of the survey.
- **Tie-line levelling** adjusts every line to the tie lines at their crossings, with a constant per line and,
  optionally, a drift along each traverse line.

- **Micro-levelling (decorrugation)** works on a grid of the levelled survey and removes the remaining stripes
  parallel to the lines. Line direction and spacing come from the survey registration. Set *max_correction* and look
  at the correction grid it writes beside the result: geology in it means the filter removed too much.
- **Diurnal correction** can clean the base-station record first: *base_despike_window* removes spikes (Hampel
  filter) and *base_lowpass_window* smooths it (running mean), both in the time unit of the record. For a distant base
  station, *base_time_shift* (how much later the survey sees a variation, in seconds for date-times) and *base_scale*
  (amplitude ratio survey / base) adjust the base record; give them from a second base station or the survey
  contract, since they are not estimated from the data.
- **Drape to level (equivalent sources)** grids a magnetic or gravity survey flown at varying heights onto a level
  surface: give the sensor-height field, the level height and the cell size. Use it before the wavenumber-domain
  filters, which assume a flat surface. A level below part of the data means downward continuation there (reported).
- **Level to drape (equivalent sources)** does the reverse for a grid: choose the level grid and a terrain model, and
  give the clearance (and the level height, unless the grid came from *Drape to level*). Each node gets the field at
  its terrain height + clearance. Where the drape is below the level this is downward continuation; if the sources
  are too shallow for the lowest drape point, the operation says what depth is needed.
- **Heading correction** subtracts the offsets of a cloverleaf test (headings and offsets as comma-separated lists);
  each line gets the offset of its direction of travel (`TMI_HC`). **Lag correction** moves the readings along each
  line by the sensor lag, in metres or samples (`TMI_LAG`); the end of each line is left blank. Run both before
  tie-line levelling.
- **Apply micro-levelling to line data** samples that correction grid at every record and writes a survey layer with
  `ML_CORR` and the micro-levelled channel (`TMI_DC_LEV_ML`).

Diurnal correction and tie-line levelling each write a new survey layer with the correction and the corrected channel
(`TMI_DC`, `TMI_DC_LEV`), keep the QC flags, and record what was done. Levelling also adds a layer of crossings with the differences before and after.
Run QC first. Note that levelling cannot recover the overall level, nor (with drift) the tie lines' own gradient along
the traverse lines: see [scientific/magnetics.md](scientific/magnetics.md).


## 16. Gravity

1. Import the stations (CSV with X/Y; declare the CRS).
2. In the *Geophysics panel*, choose the layer and the method **Gravity**. Columns are suggested and always shown.
   - Choose relative meter readings or observed absolute gravity.
   - Choose the **survey**: ground stations, marine (ship: give the water-depth field) or airborne (give the field with
     the terrain elevation below the aircraft).
   - Set the elevation field (sensor height for marine, aircraft altitude for airborne) and **height type**: ellipsoidal (GNSS) or orthometric, with an optional geoid undulation field.
   - Set the station id.
   - For relative readings, also set the time field, the base-reading flag, the **base-station gravity** and the calibration factor.
3. **Reduce**:
   - set the density (default 2.67 g/cm³) and the atmospheric correction;
   - with orthometric heights and no N field, choose a **geoid model**: the built-in EGM96, or a geoid grid you
     imported (EGM2008, or a national model such as MAPGEO2015). The reduction then uses ellipsoidal heights
     h = H + N, and the output adds `geoid_n_m` and the **indirect effect** (`ie_faa_mgal`, `ie_sba_mgal`: classical
     minus ellipsoidal anomaly);
   - for a marine survey, set the sea-water density (1.03 g/cm³); the water layer is replaced by rock. For an airborne
     survey, the terrain below the aircraft is the Bouguer layer. A DEM (for marine surveys, a bathymetry with negative
     heights below sea level) gives their terrain correction, which replaces that uniform layer by the real sea floor or
     terrain and can be negative;
   - for relative meter readings, tick **Remove Earth tide** unless the meter already applied one; give the survey
     date when the times are hours of the day, and the local time − UTC offset (e.g. −3 for Brasília). The tide is in
     `tide_mgal`;
   - for relative meter readings, optionally choose an **ocean loading** BLQ file: the "gravity + tilt" coefficients of
     your area, e.g. from the free Onsala ocean-loading service. Each station uses the nearest site in the file (a
     warning counts stations more than 10 km away). The default sign follows Onsala and SPOTL (positive upwards = a
     decrease of g); the units come from the file's SCF. The loading is in `ocean_load_mgal`;
   - choose the **Bouguer** geometry: infinite slab (default) or spherical cap (slab + Bullard B, Hinze et al.
     2005). With the cap, the output has a `bullard_b_mgal` field and the terrain correction is measured from the
     sphere through each station;
   - with the cap and a local DEM, optionally choose a **regional terrain** model (e.g. 30 arc seconds, any CRS) to
     carry the terrain correction from the outer radius to 166.7 km; its part is in `tc_regional_mgal`. A warning
     says if the model does not reach 166.7 km from every station;
   - optionally choose a DEM for the **terrain correction**, with the inner and outer zone radii. Around each
     station the DEM is re-gridded finely (near zone) and distant terrain is lowered for the Earth's curvature;
     both can be turned off (`tc_near_subdivision` = 1, `tc_curvature` off) to compare with older results.

   The result is a new station layer with g_obs, γ, the free-air and atmospheric terms, FAA, the Bouguer correction, SBA, TC and CBA. The summary shows the drift rates, repeated stations and the station–DEM misfit.
4. Select the reduced layer and **grid** the anomaly. Then use upward continuation, derivatives and regional–residual from the toolbox. RTP/RTE are refused for gravity.
5. Add the anomaly grid to a cross-section as a profile.

See [scientific/gravity.md](scientific/gravity.md).

## 17. Resistivity and IP

1. *Geophysics ▸ Import resistivity / IP line* and choose a unified-format file (`.ohm`/`.dat`, as written by pyGIMLi/BERT and many converters). Dropping it into *Add data* also leads here.
2. **Georeference** the line:
   - CRS;
   - easting/northing of x = 0;
   - grid azimuth, or a second point on the line.

   Choose where the electrode elevations come from (file, DEM or flat) and the IP units. An electrode layer is added to the map.
3. In the *Resistivity / IP panel*, **Run QC**: negative or out-of-range ρa, large geometric factors, reciprocal errors, repeats. Open the **pseudosection**; flagged data are outlined in red.
4. **Invert**:
   - data error (default 3 %), iterations, optional cell size and depth;
   - flagged data excluded;
   - optionally IP;
   - *Model*: *Smooth (L2)* or *Blocky* (sharp, piecewise-constant boundaries);
   - *Depth of investigation*: two more inversions with low and high reference resistivities (reference factor,
     default 10). It takes about three times as long.

   The inversion runs in the background (SimPEG, 2.5-D).

   **Time-lapse.** With two surveys of the same line, select the earlier one in the panel as the baseline. Under
   *Time-lapse*, choose the monitor survey and the method, then click *Time-lapse*:
   - *Difference* (default): the monitor model is tied to the baseline model. Set the *repeat error* to how well
     a measurement repeats between the surveys (default 1 %).
   - *Two independent inversions*.

   The result opens on the *Change (%)* tab. The demo project includes a repeat survey of its line after a
   synthetic infiltration.
5. Open the model. The tabs show:
   - resistivity, with low-coverage cells faded and, when computed, the cells below the depth of investigation
     faded and the DOI drawn as a dashed line;
   - the DOI index (when computed);
   - the change in resistivity, for a time-lapse model;
   - chargeability;
   - the misfit pseudosection;
   - convergence and settings.
6. Export SVG and the model as CSV (with easting/northing).

   **3-D inversion.** With two or more lines over the same ground (same CRS), tick them under *3-D inversion of
   several lines* (2 to 8) and click *3-D inversion*. It takes several minutes. Open the model from *3-D models*:
   - *Plan slice*: a horizontal slice; the slider sets its elevation;
   - *Section along a line*: a vertical section along any of the lines;
   - downloads: *VTK (.vti)* for ParaView, and *CSV*.

   The demo project includes four parallel lines over a synthetic lens and dyke (*ERT 3-D grid line 1–4*).

See [scientific/resistivity-ip.md](scientific/resistivity-ip.md).

## 18. Radiometrics

1. Import the point data (CSV with K, eU, eTh columns) through *Add data*, declaring its CRS.
2. *Geophysics ▸ Geophysics panel*. The method is pre-selected as **Radiometrics** when K/eU/eTh columns are recognised: check the fields and the **units of each channel** (% / ppm / cps), the line and fiducial fields, and state which corrections the source applied. Window data must already be corrected; raw multichannel spectra go through **Geophysics ▸ Process gamma-ray spectra** first (below).
3. **QC** runs on the channel you choose; flags are kept per channel.
4. **Grid** each channel with the same cell size. *Exclude QC-flagged records* is available only for a channel that has its own QC run.
5. **Radiometric products**:
   - *Dose rate and ratios* (IAEA 2003 coefficients) creates a new point layer with `dose_ngy_h`, `u_th`, `u_k` and `th_k`. Ratios are blank where K < 0.25 % or eTh < 2 ppm.
   - *Ternary K–eTh–eU* combines the three grids (red, green, blue) with a 2–98 % stretch per channel; NoData is transparent.
   - Grid ratios are available in the processing toolbox (`radiometrics.grid_ratio`).

**Raw multichannel spectra** (*Geophysics ▸ Process gamma-ray spectra*):
1. Import the spectra as points: one row per spectrum, with the channels in fields named by a prefix and the channel number
   (`CH000` … `CH255`), plus live time, cosmic channel, radar altitude, air temperature and pressure.
2. In the dialog, choose the layer (the spectrum fields are detected) and **Load system file…**: the JSON with the spectrometer's
   calibration (energy gain and offset, backgrounds, stripping ratios, attenuation coefficients, sensitivities, nominal height). The
   table shows what was loaded. Fields named in the file are pre-selected; check them.
3. Set the **NASVD components** (0 = none). Start with 8, open the result and look at the singular values: keep only the components
   above the flat noise tail, then process again.
4. **Process**. The result is a new radiometric survey (K %, eU ppm, eTh ppm, with corrected TC and the window rates), ready for
   gridding and products. The spectral icon in the dialog, or *Spectra and NASVD* in the Geophysics panel, opens the viewer: mean
   spectrum with the windows, singular values, any stored spectrum raw against cleaned, and the components.

See [scientific/radiometrics.md](scientific/radiometrics.md).

## 19. Seismic (SEG-Y)

1. *Geophysics ▸ Import 2-D seismic line (SEG-Y)* (or drop a `.sgy` into *Add data*). The file is inspected: number of traces and samples, sample interval, whether CDP or source coordinates exist, and the textual header.
2. Choose where the trace positions come from (CDP X/Y, source X/Y, or manual start point + azimuth + spacing), **state the CRS** and the vertical domain (time or depth). The coordinate scalar is applied automatically and reported. A line layer is added to the map.
3. In the *Seismic panel*, **Open section**:
   - band-pass corners, AGC window, clip percentile and colours apply to the display only;
   - the *Spectrum* tab compares the stored and filtered spectra;
   - the *Headers* tab shows the textual header, format and scalars;
   - export the section as SVG.
4. To keep a processed version, use *Band-pass / AGC → new SEG-Y*. A new line is written (headers copied, float samples) and recorded in the processing history; the original is untouched. *SEG-Y* downloads the file.

**Horizons** (*Section* tab, *Horizon* bar):
1. **New**: name, event (peak, trough or a zero crossing) and colour.
2. **Seeds**: click near the event on a few traces — at least one on each side of every fault. Seeds snap to the nearest
   event of that type.
3. **Track**. The horizon grows from the seeds across the line and stops where the event can no longer be followed (fault,
   pinch-out, noise). The status shows the picked traces and the gaps; the notes list where tracking stopped.
4. Fix it:
   - **Manual** picks a single trace;
   - **Erase** removes a range: click its first and last trace;
   - **Retrack** tracks again from the seeds and manual picks;
   - *Tracking settings* change the band-pass, search and correlation windows, minimum similarity and maximum
     amplitude ratio.
5. **Export as points** writes a point layer with the two-way time at each picked CDP, marked *interpreted*; **CSV**
   downloads the picks.

Horizons are saved with the project (and its project file), each change increases their version, and the traces are
never changed.

**Depth conversion** (*Processing ▸ Toolbox ▸ Geophysics / Seismic*):
- *Seismic horizons → depth points* converts every pick of the horizons of a line; *Two-way time → depth* converts a
  point layer with a TWT field (ms), for example exported horizon points.
- Choose the velocity model: `table` (checkshot pairs typed as `TWT ms:depth m`, comma-separated, e.g.
  `0:0, 250:230, 500:480`), `linear_fit` (v0 and k fitted to the same pairs), `linear` (v0, k) or `constant`. For
  horizons, `layer_cake` takes one interval velocity per horizon, top first.
- Set the elevation of the seismic reference datum (TWT = 0). The output has `DEPTH_M` (below the datum), `ELEV_M` and
  `VAVG_MS`, and is marked *interpreted*; the model is kept in the processing history. Times below the last checkshot
  are converted with the last interval velocity, and the job warns.

See [scientific/seismic.md](scientific/seismic.md).

## 20. Electromagnetics (FDEM / TDEM)

1. Import the point table (Layer ▸ Add data, declaring its CRS). The table needs one row per station or sample, with in-phase/quadrature columns (FDEM) or one column per gate (TDEM).
2. In the *Geophysics panel*, choose **Electromagnetics**. Then either load a **system description** (JSON) or fill the form:
   - FDEM: frequency, coil (HCP/VCP), separation, in-phase/quadrature fields and units, and the quadrature sign;
   - TDEM: gate fields and centre times (in ms), units of dBz/dt per moment, configuration, loop size and turn-off ramp.
   - TDEM offset loop or airborne: a *system geometry* box appears. Choose the transmitter (wire loop or vertical
     dipole), give the loop polygon (x, y per line, from the loop centre, x in the flight direction) or keep the
     side above, the receiver offset (x in-line, y cross-line, z up) or offset fields, the component and the sign
     of the data in the file, and the waveform (time in µs ≤ 0, current per line, ending with `0, 0`). The box
     shows the loop area and a summary of the waveform; a waveform or polygon it cannot accept is refused with the
     reason. For airborne systems the height is the transmitter's (altimeter field).

   State the sensor height (field or constant). Nothing is guessed: check every value before saving.
3. Products:
   - FDEM **σa — exact half-space** (HCP or VCP), or **σa — low induction number**. Both write a new layer with σa (mS/m) and the induction number B for each channel.
   - TDEM **ρa — late time**, or **ρa — exact half-space** (central loop). Both write a new layer with ρa (Ω·m) for each gate.
4. **1-D inversion** (same panel, on the registered survey): choose the stride (invert every n-th sounding), the
   errors (relative % and an absolute floor in the data units — set the floor to the noise level of the late gates
   or small responses), *Soundings*: *independent* or *laterally constrained (LCI)* — each line inverted together,
   neighbouring soundings tied by a lateral smoothness of weight 1 by default (0.3–3 give similar models; a gap
   longer than 3 spacings starts a new segment) — and, for FDEM, a fixed magnetic susceptibility, then click *Invert*. Each sounding becomes a
   smooth layered model, at about 1 s per sounding (3–10 s with an airborne geometry and waveform). Open the result
   from the list:
   - the resistivity section of each line, against depth below the ground, and the system used;
   - the χ² of every sounding above it (≈ 1 means the data are fitted);
   - CSV export.

   The demo project includes the 1-D models of its 25 TDEM soundings (independent and LCI) and of every second sounding of an airborne
   TDEM line (polygonal loop at 28–44 m, offset receiver, trapezoidal waveform).
5. **Profiles and soundings**: channels along a line (log scales for σa, ρa and decays). Click a station to see its sounding curve; export as SVG.
6. Grid a channel; *Interpolate log10(value)* is preselected for σa and ρa.

Apparent values describe a homogeneous half-space; the 1-D inversion gives a layered model. See [scientific/electromagnetics.md](scientific/electromagnetics.md).

## 21. 3-D geological model

1. *Geology ▸ 3-D geological model builder*. Choose the **DEM**: it defines the model CRS, the elevation of mapped data and the air above ground. The extent and z range are filled from the DEM; set the number of cells.
2. **Pile**: series youngest first, units youngest first in each series, and the **basement**. The interface points of a unit mark its **base**. Choose whether each series erodes or onlaps older ones. Faults are separate series placed above the series they offset.
3. **Constraints**:
   - mapped contacts between unit polygons (*Colours from layer* takes the unit colours);
   - structural measurements, assigned to one surface and filtered by type;
   - downhole contacts, mapping logged values to units;
   - section interpretations, whose lines carry a `unit` property;
   - fault traces, with dip and dip direction;
   - contact lines and points.
4. **Check constraints** lists the points and orientations per surface, the warnings and any blocking problem. **Compute model** is enabled only after a successful check.
5. The job creates:
   - the model (panel *3-D models*);
   - the modelled geological map, as a layer.
6. **3-D view**:
   - topography coloured by the modelled map, unit bases, faults, input points and orientations, drillholes;
   - a block slice along x, y or z;
   - vertical exaggeration, opacity, PNG export.

   Downloads: VTI (ParaView), OBJ and the exact inputs (JSON). *Edit & recompute* reopens the builder with the same specification.
7. **Uncertainty…** (in the model's box):
   - Give a standard deviation for the interface points of each source (drillholes, sections, map layers…) and for
     the orientations, and choose the number of realisations (30 gives probabilities within about ±0.09).
   - The job recomputes the model that many times. Under the model, the panel then shows the mean entropy, the
     share of uncertain cells and unit volume ranges.
   - A *surface entropy* map layer shows where the modelled geological map is uncertain.
   - *3-D view (entropy)* colours the block slice by information entropy, by the most probable unit or by P(unit).

The model is an interpolation of your data and your pile; review the warnings. See [scientific/geomodel-3d.md](scientific/geomodel-3d.md).

## 22. Point clouds (LAS/LAZ)

1. **Layer ▸ Add data** with a `.las` or `.laz` file. The wizard shows:
   - the point count;
   - the LAS version and point format;
   - the CRS read from the file. If the file has none, select it. A CRS different from the file's is refused.

   The import keeps the original file, computes statistics and adds a **footprint** layer.
2. **Tools ▸ Point clouds** shows:
   - density;
   - the z range;
   - points per class;
   - warnings, for example a missing vertical datum.
3. **3-D view**: colour by elevation, class, intensity or return number. Hide classes, change the point size and vertical exaggeration, export a PNG. The view shows a reproducible subset of at most 1.5 M points and says so.
4. **Classify ground**: low-noise removal, then the progressive morphological filter. Set the maximum window larger than the largest building. A new LAZ is written: 2 ground, 1 other, 7 low noise.
5. **Rasterise**: DTM (TIN or IDW of ground points), DSM, height above ground, density or intensity, at the chosen resolution. Cells far from points stay empty.

See [scientific/pointcloud.md](scientific/pointcloud.md).

## 23. Raster tools

From **Processing**:

- **Raster calculator**: choose raster A (it defines the output grid) and, optionally, B–F.
  - Write an expression such as `(A - B) / (A + B)` or `where(A > 900, A - 900, 0)`. `A_2` is band 2 of A.
  - The form checks the expression as you type. Inputs on another grid are warped onto A's grid, which a warning tells you.
- **Clip raster by polygons**: cells outside the polygons become NoData; the output is optionally cropped.
- **Resample raster**: new cell size in the same CRS. Use `average` (continuous data) or `mode` (categories) when coarsening.
- **Contours**: give an interval and base, or explicit levels. Every *n*-th line is flagged as an index contour.
- **Zonal statistics**: statistics of a raster band inside each polygon, written to a new polygon layer.
- **Focal (neighbourhood) statistics**: each cell gets the mean, median, min, max, range, std, sum, count or majority
  of the cells in a square or circular window of radius *r* cells around it. NoData cells in the window are ignored.
  Use it to smooth a grid, to measure local roughness (std, range), or to clean a class map (majority).
- **Polygonise**: turns a raster of classes (integer values) into polygons, one per connected group of cells with the
  same value, with its value, number of cells and area. Classify a continuous raster first, for example
  `floor(A / 100)` in the raster calculator for 100 m elevation bands.
- **Mosaic rasters**: combines rasters A–F on the grid of A, over all their extents. Choose what happens where they
  overlap: first, last, minimum, maximum or mean. Inputs on another grid or CRS are resampled onto A's grid, and a
  warning tells you which.
- **Histogram matching**: makes a raster's values follow the distribution of a reference raster (for example to make
  two images look alike before a mosaic). The values take the reference's units.
- **Viewshed**: choose a DEM in a projected CRS and a point layer with the observers (up to 50). Set the eye height,
  the height of what must be seen (0 = the ground), the radius, and whether to correct for Earth curvature and
  refraction. Each cell of the result is the number of observers that see it; NoData means it was beyond the radius.

See [scientific/raster-tools.md](scientific/raster-tools.md).

## 24. Accounts, sharing and the audit log (multi-user servers)

On a server that requires sign-in, the first screen asks for your e-mail and password. Your name appears at the
right of the menu bar (and on the start screen); its menu holds the account actions.

- **Change password**: at least 10 characters; a long passphrase is best. Your other sessions are signed out.
- **Sharing & members** (with a project open):
  - Every project is private to its members.
  - The owner adds colleagues by e-mail, as *viewer* (read only), *editor* (import, edit, process, save) or
    *owner* (also manages members and can delete the project).
  - A project always keeps at least one owner.
  - A colleague's account must exist first; an administrator creates it.
- **Viewers** can still duplicate a project (*Project → Save as copy*); the copy is theirs.
- **The start screen** lists only your projects, showing your role where you are not the owner. Deleting is
  available to owners only.
- **Administration** (administrators only):
  - **Accounts**: create an account, grant or remove administrator rights, deactivate an account (it is signed out
    at once) or reset a password.
  - **Audit log**: every change made through the application, with sign-ins, failed sign-ins and account changes.
    Filter by event or account and page through older entries.
- **Expired sessions**: when a session expires (after 12 hours by default), the sign-in screen appears. The
  project you had open stays in the browser; sign in again to continue. Unsaved changes are also kept by
  autosave.
- **Provenance**: each processing run records the account that started it (*Processing history*, field
  `submitted_by`).

On a personal workstation in single-user mode there is no sign-in; the user menu shows *Local user*, and the
account actions explain how to enable accounts.
