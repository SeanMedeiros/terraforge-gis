# Geological mapping

<!-- docs-header -->
[Documentation](README.md) › User guide

> Configurable attribute schemas for geological objects, geological symbology and the structural analysis workspace.
<!-- /docs-header -->

## Attribute schemas

Every geological object type has a schema. A schema defines:
- the geometry;
- the fields, each with a type, unit, min/max, allowed values (domain), whether it is required, and a **role**;
- conditional rules.

The built-in schemas are listed below. You can store custom copies per project with `POST /api/projects/{id}/geology/schemas`. Updating a custom schema increments its version.

| Schema | Geometry | Notes |
|---|---|---|
| Geological unit | Polygon | unit_code*, lithology, stratigraphic unit, age (+ Ma range), colour (#RRGGBB), lithological pattern |
| Geological contact | Line | contact type, certainty, units left/right of the digitising direction, dip |
| Fault | Line | fault type, certainty, hanging-wall side (relative to the digitising direction), dip, displacement |
| Fold axial trace | Line | fold type, generation, trend/plunge |
| Shear zone | Line | kinematics, width |
| Structural measurement | Point | structure type* (planar or linear), dip direction/dip **or** trend/plunge (conditional rules), azimuth reference, magnetic declination, facing, quality |
| Outcrop / station, Sample, Mineral occurrence, Alteration zone | Point / Polygon | see `geology/schemas.py` |

### Using schemas

- **New geological layer**: *Geology ▸ New geological layer*. This creates an empty layer with the schema's fields, in the project CRS (or any CRS you choose). Its provenance starts with `create.geological_layer`.
- **Binding an existing layer**: *Layer properties ▸ Geology*. Fields are matched by name and you can edit the mapping. The mapping is validated: the field must exist and its type must be compatible.
- **Enforcement on every edit**: types, ranges and domains are checked; e.g. a dip of 95 is rejected. The attribute form shows drop-downs for domains, and shows units and ranges.
- **QC report** (*Geology ▸ Schema & QC*) lists, per feature:
  - missing required values;
  - conditional rules, e.g. a planar measurement without dip;
  - domain, range and type violations;
  - invalid or wrong-type geometries.

  Required fields are checked by QC, not on each edit, so that a feature can be completed in several steps.
- The schema snapshot is stored with the dataset (`metadata.geology`), so a dataset remains self-describing even after its schema changes.

## Geological symbology

All symbols are generated in the browser. No sprite, font or tile server is required, so everything works offline.

### Structural symbols (point layers)

- **Rotation:**
  - Planes rotate with the RHR strike. The symbol is drawn with the strike line pointing to the top and the dip tick to the right.
  - Lines rotate with the trend.
  - Symbols are aligned to map north.
- **Shape by structure type:**

  | Shape | Used for |
  |---|---|
  | line + tick | bedding |
  | line + hooked tick | overturned bedding (facing field = `overturned`) |
  | filled triangle | foliation |
  | open triangle | cleavage |
  | barred tick | joint |
  | heavy line with dot | fault plane |
  | double line | vein / dyke |
  | crossed circle | horizontal planes (dip = 0) |
  | double tick | vertical planes (dip = 90) |
  | arrow | lineation |
  | double-headed arrow | fold axis |

- **Facing:** with a facing field (the schema's `facing`: upright / overturned / unknown; chosen automatically when the layer is bound to the structural-measurement schema), bedding records marked `overturned` get the overturned-bedding symbol: the dip tick ends in a hook, after the overturned-bedding entry of the FGDC Digital Cartographic Standard for Geologic Map Symbolization (FGDC-STD-013-2006, section 6). The symbol is drawn by TerraForge, not copied from the standard's font. Facing is ignored for other structure types, and a vertical bed (dip 90) keeps the vertical symbol. The stored dip direction and dip are drawn as they are; the symbol does not reinterpret them.
- **Labels:** dip or plunge values are drawn upright, on the dip-direction (or trend) side.
- Records with a missing or out-of-range orientation are drawn as **hollow circles**; they are never hidden. Symbols are never removed by label collision.
- Azimuths are drawn as stored. Correct magnetic azimuths before mapping; the stereonet can apply the per-record declination.

### Geological lines

- Dash pattern by certainty: observed solid; approximate long dash; inferred dash; concealed dotted.
- Fault-type decorations on the **hanging-wall side**, by default the right of the digitising direction: ticks for normal faults, teeth for thrust and reverse faults.
- Strike-slip faults have no decoration yet.

### Polygons

- Colour: single, categorized (*Classify* reuses a `color` attribute when present) or graduated.
- Lithological pattern overlay, either from a pattern attribute or per category: dots, sand, bricks, dashes, crosses, vees, waves, diagonal, circles, grid.
- **ICS colours** (categorized styles): colours each category from the International Chronostratigraphic Chart v2026-06 with the CGMW standard colours. It matches unit names (English or Brazilian Portuguese; accents, case and "Early/Lower", "Late/Upper" ignored) or the exact CCGM notation (e.g. `PP`, `J1`; case-sensitive). Unmatched categories keep their colour and are listed in a message. The legend note records "Colours: ICS chart v2026-06 (CGMW)"; it is cleared when the layer is reclassified. The table is served at `GET /api/geology/chronostratigraphy` (match: `POST /api/geology/chronostratigraphy/match`).
- Limitations: only global chronostratigraphic units (eons to ages) are covered — regional stages, lithostratigraphic units and age ranges such as "Cambrian–Ordovician" are not matched.

### Scale-dependent rendering

- A visibility range per layer, set as scale denominators.
- It is converted to zoom levels at the layer's latitude, because the Web Mercator scale varies with latitude.

## Structural analysis workspace

See [scientific/structural-geology.md](scientific/structural-geology.md). It provides:
- equal-area and equal-angle stereonets;
- poles or lines, great circles, Fisher mean with α95 cone, eigen analysis with the girdle and π-axis;
- rose diagrams of strike or dip direction.

Clicking a point selects the feature on the map, and you can restrict the plot to the map selection. The stereonet and rose diagram export as SVG, and the statistics as JSON.

## Not yet implemented (planned)

- Stratigraphic colour tables.
- Overturned-bedding symbol; strike-slip arrows; symbol-size scaling with map scale.
