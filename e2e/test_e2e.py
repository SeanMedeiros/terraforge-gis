"""Browser end-to-end test of the main GIS workflow (Playwright + real backend).

Prerequisites: backend running at TERRAFORGE_E2E_URL (default http://127.0.0.1:8000)
serving the built frontend (TERRAFORGE_FRONTEND_DIST). Uses only SYNTHETIC sample data.

Run:  python -m pytest e2e/test_e2e.py -s
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
URL = os.environ.get("TERRAFORGE_E2E_URL", "http://127.0.0.1:8000")
OUT = ROOT / "e2e-artifacts"
SAMPLES = ROOT / "sample-data"
CHROME = os.environ.get("CHROME_PATH", "/usr/bin/google-chrome")


@pytest.fixture(scope="module")
def page():
    OUT.mkdir(exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(
            executable_path=CHROME if Path(CHROME).exists() else None,
            headless=True,
            args=["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"],
        )
        ctx = browser.new_context(viewport={"width": 1600, "height": 950}, accept_downloads=True)
        pg = ctx.new_page()
        errors: list[str] = []
        pg.on("pageerror", lambda e: errors.append(str(e)))
        # the server sends a strict Content-Security-Policy; any violation is a bug
        pg.on("console", lambda m: errors.append(m.text) if "Content Security Policy" in m.text else None)
        # Leaving a page with unsaved edits raises "beforeunload": accept it, or a test that failed mid-edit would
        # block every later navigation in this shared page. Other dialogs are dismissed.
        pg.on("dialog", lambda d: d.accept() if d.type == "beforeunload" else d.dismiss())
        yield pg
        assert not errors, f"Uncaught page errors: {errors}"
        browser.close()


def open_app(page: Page) -> None:
    """Fresh navigation: the page is shared by the module, so leave whatever the previous test left running."""
    page.goto("about:blank")
    page.goto(URL)


def shot(page: Page, name: str):
    page.wait_for_timeout(1200)
    page.screenshot(path=str(OUT / f"{name}.png"))


def pick_crs(page: Page, container: str, code: str):
    box = page.locator(container)
    box.locator("input").first.fill(code.split(":")[1])
    box.locator("button.crs-item", has_text=code).first.click()


def import_files(page: Page, files: list[Path], configure=None):
    page.get_by_test_id("tb-import").click()
    page.get_by_test_id("file-input").set_input_files([str(f) for f in files])
    expect(page.get_by_test_id("do-import")).to_be_visible(timeout=30000)
    if configure:
        configure()
    page.get_by_test_id("do-import").click()
    expect(page.get_by_test_id("import-summary")).to_be_visible(timeout=60000)
    summary = page.get_by_test_id("import-summary").inner_text()
    page.get_by_test_id("import-close").click()
    return summary


def test_full_workflow(page: Page):
    name = f"E2E synthetic demo {int(time.time())}"
    page.goto(URL)
    expect(page.get_by_test_id("health")).to_contain_text("PostGIS", timeout=15000)

    # 1. create project in SIRGAS 2000 / UTM 23S
    page.get_by_test_id("new-project-name").fill(name)
    pick_crs(page, ".start .crs-picker", "EPSG:31983")
    page.get_by_test_id("create-project").click()
    expect(page.get_by_test_id("project-title")).to_contain_text(name)
    expect(page.get_by_test_id("project-crs")).to_have_text("EPSG:31983")

    # 2. import GeoPackage with all three layers
    def gpkg_cfg():
        page.get_by_test_id("layer-check-structural_measurements").check()
        page.get_by_test_id("layer-check-faults").check()

    s = import_files(page, [SAMPLES / "synthetic_geology_utm23s.gpkg"], gpkg_cfg)
    assert "geological_units" in s and "structural_measurements" in s and "faults" in s
    assert "60 features" in s

    # 3. import DEM (raster)
    s = import_files(page, [SAMPLES / "synthetic_dem_utm23s.tif"])
    assert "400×300 raster" in s

    # 4. CSV without CRS: must declare the CRS explicitly
    def csv_cfg():
        expect(page.locator(".warn-box", has_text="carry no CRS")).to_be_visible()
        pick_crs(page, "[data-testid=assign-crs]", "EPSG:31983")

    s = import_files(page, [SAMPLES / "synthetic_soil_samples_utm23s.csv"], csv_cfg)
    assert "120 features" in s
    page.get_by_test_id("tb-full-extent").click()
    shot(page, "01_imported_layers")

    tree = page.get_by_test_id("layer-tree").inner_text()
    for n in ("geological_units", "structural_measurements", "faults", "synthetic_dem_utm23s", "synthetic_soil_samples_utm23s"):
        assert n in tree

    # 5. categorized symbology of geological units by unit_code (colours from the 'color' attribute)
    page.get_by_test_id("layer-geological_units").click()
    page.get_by_test_id("layer-geological_units").get_by_test_id("layer-props-btn").click()
    page.get_by_test_id("renderer").select_option("categorized")
    page.get_by_test_id("style-field").select_option("unit_code")
    page.get_by_test_id("classify").click()
    expect(page.locator(".legend-row", has_text="Ng")).to_be_visible()
    # ICS chart colours for the age field (CGMW colours, chart v2026-06), then back to unit codes
    page.get_by_test_id("style-field").select_option("age")
    page.get_by_test_id("classify").click()
    expect(page.locator(".legend-row", has_text="Neoproterozoic")).to_be_visible()
    page.get_by_test_id("ics-colours").click()
    expect(page.get_by_test_id("colour-source")).to_contain_text("ICS chart v2026-06")
    colours = {r.locator("span").last.inner_text().split(" (")[0]: r.locator("input[type=color]").input_value()
               for r in page.locator(".legend-edit .legend-row").all() if r.locator("input[type=color]").count()}
    assert colours == {"Paleoproterozoic": "#f74370", "Neoproterozoic": "#feb342"}, colours
    page.get_by_test_id("style-field").select_option("unit_code")
    page.get_by_test_id("classify").click()
    expect(page.locator(".legend-row", has_text="Ng")).to_be_visible()
    expect(page.get_by_test_id("colour-source")).to_have_count(0)
    # Attribute labels (drawn from local fonts: no glyph server)
    page.get_by_test_id("label-field").select_option("unit_code")
    page.get_by_test_id("label-size").fill("14")
    page.wait_for_function("""() => { const m = window.__tfMap; const ids = m.getStyle().layers.map((l) => l.id).filter((i) => i.endsWith('-label-poly'));
        return ids.length === 1 && m.queryRenderedFeatures({ layers: ids }).some((f) => f.properties.unit_code === 'Ng'); }""", timeout=20000)
    page.get_by_role("tab", name="Statistics").click()
    expect(page.get_by_test_id("stats-table")).to_be_visible()
    page.get_by_role("tab", name="Provenance").click()
    expect(page.get_by_test_id("provenance")).to_contain_text("import.vector")
    page.keyboard.press("Escape")
    shot(page, "02_categorized_geology")

    # 6. identify at map centre
    page.get_by_test_id("tb-identify").click()
    box = page.get_by_test_id("map").bounding_box()
    page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    expect(page.get_by_test_id("identify-panel")).to_be_visible(timeout=10000)
    ident = page.get_by_test_id("identify-panel").inner_text()
    assert "synthetic_dem_utm23s" in ident and "geological_units" in ident
    shot(page, "03_identify")
    page.get_by_test_id("identify-panel").locator(".icon-btn").click()

    # 7. geodesic distance measurement
    page.get_by_test_id("tb-measure-line").click()
    cx, cy = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    page.mouse.click(cx - 200, cy)
    page.mouse.click(cx + 200, cy)
    page.mouse.dblclick(cx + 200, cy)
    expect(page.get_by_test_id("measure-result")).to_contain_text("km")
    shot(page, "04_measure")
    page.keyboard.press("Escape")
    page.get_by_test_id("tb-measure-line").click()

    # 8. attribute table + filter
    page.get_by_test_id("layer-structural_measurements").click()
    page.get_by_test_id("tb-attributes").click()
    expect(page.get_by_test_id("attribute-table")).to_contain_text("60 feature(s)")
    page.get_by_test_id("attribute-table").locator("th").filter(has_text="dip").nth(1).click()
    shot(page, "05_attribute_table")

    # 9. hillshade through the processing toolbox (async job + provenance)
    page.get_by_test_id("layer-synthetic_dem_utm23s").click()
    page.get_by_test_id("tb-processing").click()
    page.get_by_test_id("op-terrain.hillshade").click()
    expect(page.get_by_test_id("run-op")).to_be_enabled(timeout=10000)
    page.get_by_test_id("run-op").click()
    expect(page.get_by_test_id("layer-tree")).to_contain_text("hillshade", timeout=60000)
    expect(page.get_by_test_id("history-panel")).to_contain_text("terrain.hillshade")
    shot(page, "06_hillshade_and_history")
    page.get_by_test_id("tb-processing").click()
    page.get_by_test_id("tb-history").click()

    # 10. edit: add a fault line, fill its attributes, undo, redo
    page.get_by_test_id("attribute-table").locator("button[title=Close]").click()
    page.get_by_test_id("layer-faults").click()
    page.get_by_test_id("tb-start-edit").click()
    page.get_by_test_id("tb-add-feature").click()
    # Delay the attribute fetch: the form must stay disabled until it arrives, so nothing typed is overwritten
    # (this race once lost the fault_id typed below).
    import re as _re

    held = []

    def _hold(route):
        held.append(route)
    feat_re = _re.compile(r".*/api/datasets/[^/]+/features/\d+$")
    page.route(feat_re, _hold)
    page.mouse.click(cx - 120, cy - 80)
    page.mouse.click(cx - 20, cy - 30)
    page.mouse.dblclick(cx + 80, cy - 60)
    expect(page.get_by_test_id("feature-form")).to_be_visible(timeout=10000)
    expect(page.get_by_test_id("feature-form-loading")).to_be_visible()
    expect(page.get_by_test_id("ff-fault_id")).to_be_disabled()
    expect(page.get_by_test_id("feature-form-save")).to_be_disabled()
    assert held, "the attribute fetch was not intercepted"
    for r in held:
        r.continue_()
    page.unroute(feat_re, _hold)
    expect(page.get_by_test_id("ff-fault_id")).to_be_enabled(timeout=10000)
    page.get_by_test_id("ff-fault_id").fill("F3-e2e")
    page.get_by_test_id("ff-certainty").fill("inferred")
    page.get_by_test_id("feature-form-save").click()
    shot(page, "07_edited_fault")
    page.get_by_test_id("tb-undo").click()
    page.wait_for_timeout(800)
    page.get_by_test_id("tb-undo").click()
    page.wait_for_timeout(800)
    page.get_by_test_id("tb-redo").click()
    page.wait_for_timeout(800)
    page.get_by_test_id("tb-redo").click()
    page.wait_for_timeout(800)
    page.get_by_test_id("tb-stop-edit").click()
    page.get_by_test_id("tb-attributes").click()
    expect(page.get_by_test_id("attribute-table")).to_contain_text("3 feature(s)")
    expect(page.get_by_test_id("attribute-table")).to_contain_text("F3-e2e")
    page.get_by_test_id("tb-attributes").click()

    # 11. save, reload, reopen: layers and styles persist
    page.get_by_test_id("tb-save").click()
    expect(page.get_by_test_id("toast-success").last).to_contain_text("saved")
    open_app(page)
    page.locator(".project-open", has_text=name).click()
    expect(page.get_by_test_id("layer-tree")).to_contain_text("hillshade")
    tree2 = page.get_by_test_id("layer-tree").inner_text()
    assert tree2 == page.get_by_test_id("layer-tree").inner_text()
    for n in ("geological_units", "faults", "hillshade"):
        assert n in tree2
    assert page.locator("[data-testid='layer-geological_units'] .swatch.multi").count() == 1
    page.wait_for_function("() => window.__tfMap.getStyle().layers.some((l) => l.id.endsWith('-label-poly'))")  # labels saved with the style
    shot(page, "08_reopened_project")


def test_geology_workflow(page: Page):
    """Phase 3: schema binding + QC, geological symbology, new geological layer with schema-validated
    digitising, structural analysis (stereonet, rose) and the orientation converter."""
    name = f"E2E geology {int(time.time())}"
    page.goto(URL)
    page.get_by_test_id("new-project-name").fill(name)
    pick_crs(page, ".start .crs-picker", "EPSG:31983")
    page.get_by_test_id("create-project").click()
    expect(page.get_by_test_id("project-title")).to_contain_text(name)

    def gpkg_cfg():
        page.get_by_test_id("layer-check-structural_measurements").check()
        page.get_by_test_id("layer-check-geological_units").uncheck()

    import_files(page, [SAMPLES / "synthetic_geology_utm23s.gpkg"], gpkg_cfg)

    # Bind the structural layer to the built-in schema, run QC, apply geological symbology
    page.get_by_test_id("layer-structural_measurements").click()
    page.get_by_test_id("layer-structural_measurements").get_by_test_id("layer-props-btn").click()
    page.get_by_role("tab", name="Geology").click()
    page.get_by_test_id("geo-bind").click()
    expect(page.get_by_test_id("toast-success").last).to_contain_text("Schema bound")
    page.get_by_test_id("geo-qc").click()
    expect(page.get_by_test_id("qc-report")).to_contain_text("0 of 60 feature(s) with issues")
    page.get_by_test_id("geo-apply-style").click()
    page.keyboard.press("Escape")
    page.get_by_test_id("tb-full-extent").click()
    expect(page.locator("[data-testid='layer-structural_measurements'] img.sym-swatch")).to_have_count(1)
    shot(page, "g1_structural_symbols")

    # Stereonet of planar measurements (lineations excluded by default for the planar convention)
    page.get_by_test_id("tb-structural").click()
    page.get_by_test_id("st-run").click()
    expect(page.get_by_test_id("stereonet")).to_be_visible(timeout=40000)  # slow CI runners
    stats = page.get_by_test_id("st-stats").inner_text()
    assert "48 / 60" in stats and "Mean plane" in stats
    assert page.get_by_test_id("stereo-point").count() == 48
    expect(page.get_by_test_id("rose")).to_be_visible()
    # Bingham fit and the 95 % region of the principal axis (cluster of poles), drawn by default and toggled off
    expect(page.get_by_test_id("st-bingham-k")).to_contain_text("·")
    assert page.get_by_test_id("stereo-bingham-2").count() >= 1  # the cluster's principal axis only
    assert page.get_by_test_id("stereo-bingham-0").count() == 0
    page.get_by_test_id("st-bingham").uncheck()
    expect(page.get_by_test_id("stereo-bingham-2")).to_have_count(0)
    page.get_by_test_id("st-bingham").check()
    # click a pole -> feature selected on the map
    page.get_by_test_id("stereo-point").first.click()
    page.wait_for_timeout(300)
    assert page.evaluate("() => document.querySelectorAll('[data-testid=stereo-point][fill=\"#ffd400\"]').length") == 1
    shot(page, "g2_stereonet")
    # Kamb density contours (random data would average 3 sigma); legend and statistics are part of the figure
    page.get_by_test_id("st-contours").select_option("kamb")
    page.get_by_test_id("st-run").click()
    expect(page.get_by_test_id("stereo-density")).to_be_attached(timeout=15000)
    assert page.locator("[data-testid=stereo-density] path").count() >= 2
    expect(page.get_by_test_id("stereo-density-legend")).to_contain_text("uniform = 3")
    expect(page.get_by_test_id("st-stats")).to_contain_text("Kamb counting cone")
    expect(page.get_by_test_id("st-density-max")).to_contain_text("σ at")
    page.get_by_test_id("st-contour-units").select_option("mud")
    page.get_by_test_id("st-run").click()
    expect(page.get_by_test_id("stereo-density-legend")).to_contain_text("MUD", timeout=15000)
    assert page.get_by_test_id("stereo-point").count() == 48  # points still drawn over the density
    shot(page, "g2b_stereonet_kamb")
    page.get_by_test_id("tb-structural").click()

    # New geological layer from the schema and schema-validated digitising
    page.get_by_test_id("tb-new-geo").click()
    page.get_by_test_id("geo-schema").select_option("builtin:structural_measurement")
    page.get_by_test_id("geo-name").fill("Field structures 2026")
    page.get_by_test_id("geo-create").click()
    expect(page.get_by_test_id("layer-Field structures 2026")).to_be_visible()
    page.get_by_test_id("layer-Field structures 2026").click()
    page.get_by_test_id("tb-start-edit").click()
    page.get_by_test_id("tb-add-feature").click()
    box = page.get_by_test_id("map").bounding_box()
    page.mouse.click(box["x"] + box["width"] / 2 + 40, box["y"] + box["height"] / 2 + 30)
    expect(page.get_by_test_id("feature-form")).to_be_visible(timeout=10000)
    page.get_by_test_id("ff-structure_type").select_option("foliation")
    page.get_by_test_id("ff-dip_direction").fill("135")
    page.get_by_test_id("ff-dip").fill("95")  # out of range -> rejected by the schema
    page.get_by_test_id("feature-form-save").click()
    expect(page.get_by_test_id("toast-error").last).to_contain_text("maximum 90")
    page.get_by_test_id("ff-dip").fill("40")
    page.get_by_test_id("feature-form-save").click()
    expect(page.get_by_test_id("feature-form")).to_have_count(0)
    # An overturned bed: drawn with the overturned-bedding symbol once the geological style is applied
    page.mouse.click(box["x"] + box["width"] / 2 - 60, box["y"] + box["height"] / 2 - 40)
    expect(page.get_by_test_id("feature-form")).to_be_visible(timeout=10000)
    page.get_by_test_id("ff-structure_type").select_option("bedding")
    page.get_by_test_id("ff-dip_direction").fill("300")
    page.get_by_test_id("ff-dip").fill("70")
    page.get_by_test_id("ff-facing").select_option("overturned")
    page.get_by_test_id("feature-form-save").click()
    expect(page.get_by_test_id("feature-form")).to_have_count(0)
    page.get_by_test_id("tb-stop-edit").click()
    page.get_by_test_id("layer-Field structures 2026").get_by_test_id("layer-props-btn").click()
    page.get_by_role("tab", name="Geology").click()
    page.get_by_test_id("geo-apply-style").click()
    page.get_by_role("tab", name="Symbology").click()
    expect(page.get_by_test_id("sym-facing")).to_have_value("facing")
    page.keyboard.press("Escape")
    page.wait_for_function("() => window.__tfMap && window.__tfMap.hasImage('tf-sym|bedding_overturned|1d2a33')", timeout=15000)
    assert page.evaluate("() => window.__tfMap.hasImage('tf-sym|foliation|1d2a33')")
    page.get_by_test_id("tb-attributes").click()
    expect(page.get_by_test_id("attribute-table")).to_contain_text("foliation")
    expect(page.get_by_test_id("attribute-table")).to_contain_text("135")
    page.get_by_test_id("attribute-table").locator("button[title=Close]").click()
    shot(page, "g3_new_geological_layer")

    # Orientation converter
    page.get_by_test_id("menu-geology").click()
    page.get_by_test_id("menu-orientation").click()
    page.get_by_test_id("conv-text").fill("N30E 45SE")
    page.get_by_test_id("conv-run").click()
    out = page.get_by_test_id("conv-output").inner_text()
    assert "120.0/45.0" in out and "030.0/45.0" in out and "300 → 45" in out
    page.get_by_test_id("conv-text").fill("030/45")
    page.get_by_test_id("conv-run").click()
    expect(page.locator(".err-box")).to_contain_text("Ambiguous")
    page.keyboard.press("Escape")
    page.get_by_test_id("tb-save").click()
    expect(page.get_by_test_id("toast-success").last).to_contain_text("saved")


def test_layout_composer_exports(page: Page):
    """Phase 3: map layout with legend, scale bar, north arrow and PROJ grid; PDF, SVG and PNG exports."""
    import re

    name = f"E2E layout {int(time.time())}"
    page.goto(URL)
    page.get_by_test_id("new-project-name").fill(name)
    pick_crs(page, ".start .crs-picker", "EPSG:31983")
    page.get_by_test_id("create-project").click()

    def gpkg_cfg():
        page.get_by_test_id("layer-check-structural_measurements").check()
        page.get_by_test_id("layer-check-faults").check()

    import_files(page, [SAMPLES / "synthetic_geology_utm23s.gpkg"], gpkg_cfg)
    page.get_by_test_id("tb-full-extent").click()
    page.wait_for_timeout(1500)

    page.get_by_test_id("tb-layout").click()
    expect(page.get_by_test_id("layout-preview")).to_be_visible(timeout=60000)
    page.get_by_test_id("layout-title").fill("Synthetic geological map — E2E")
    page.get_by_test_id("layout-author").fill("TerraForge test suite")
    page.get_by_test_id("layout-scale").fill("25000")
    page.get_by_test_id("layout-refresh").click()
    page.wait_for_timeout(500)
    expect(page.get_by_test_id("layout-refresh")).to_be_enabled(timeout=60000)
    shot(page, "l1_layout_composer")

    with page.expect_download(timeout=120000) as d:
        page.get_by_test_id("export-svg").click()
    svg = Path(d.value.path()).read_text()
    assert "Synthetic geological map — E2E" in svg and "Scale 1:25 000 at the map centre" in svg
    assert "Legend" in svg and "geological_units" in svg and "SYNTHETIC" in svg
    assert "Meridian convergence" in svg and re.search(r"7 \d{3} 000", svg), "UTM northing grid labels expected"
    assert svg.count("<polyline") >= 4  # grid lines
    # Print scale check: adjacent 1000 m easting lines must be 1000 / 25000 m = 40 mm apart on paper
    xs = []
    for pts in re.findall(r'<polyline[^>]*points="([^"]+)"', svg):
        coords = [tuple(map(float, p.split(","))) for p in pts.split()]
        if abs(coords[0][0] - coords[-1][0]) < 2 and abs(coords[0][1] - coords[-1][1]) > 20:  # near-vertical line
            xs.append(sum(c[0] for c in coords) / len(coords))
    xs.sort()
    gaps = [b - a for a, b in zip(xs, xs[1:])]
    assert gaps and all(abs(g - 40.0) < 0.15 for g in gaps), gaps
    (OUT / "layout.svg").write_text(svg)

    # Free arrangement: drag the legend, shrink the map frame, add an annotation
    def frame_width(svg_text):
        return float(re.search(r'<image x="[^"]+" y="[^"]+" width="([^"]+)"', svg_text).group(1))

    def legend_x(svg_text):
        return float(re.search(r'<g data-element="legend"><text x="([^"]+)"', svg_text).group(1))

    w0, lx0 = frame_width(svg), legend_x(svg)
    legend_box = page.get_by_test_id("arrange-legend").bounding_box()
    page.mouse.move(legend_box["x"] + 20, legend_box["y"] + 20)
    page.mouse.down()
    page.mouse.move(legend_box["x"] - 60, legend_box["y"] + 40, steps=8)
    page.mouse.up()
    expect(page.get_by_test_id("layout-refresh")).to_be_enabled(timeout=60000)
    handle = page.get_by_test_id("arrange-frame-resize").bounding_box()
    page.mouse.move(handle["x"] + 5, handle["y"] + 5)
    page.mouse.down()
    page.mouse.move(handle["x"] - 80, handle["y"] - 30, steps=8)
    page.mouse.up()
    expect(page.get_by_test_id("layout-refresh")).to_be_enabled(timeout=60000)
    page.get_by_test_id("annot-add").click()
    page.get_by_test_id("annot-text").fill("Mapped area: SYNTHETIC block")
    page.get_by_test_id("layout-refresh").click()
    expect(page.get_by_test_id("layout-refresh")).to_be_enabled(timeout=60000)
    shot(page, "l1b_layout_arranged")
    with page.expect_download(timeout=120000) as d:
        page.get_by_test_id("export-svg").click()
    svg2 = Path(d.value.path()).read_text()
    assert frame_width(svg2) < w0 - 10, (frame_width(svg2), w0)
    assert legend_x(svg2) < lx0 - 5, (legend_x(svg2), lx0)
    assert "Mapped area: SYNTHETIC block" in svg2 and 'data-annotation="' in svg2
    xs = []
    for pts in re.findall(r'<polyline[^>]*points="([^"]+)"', svg2):
        coords = [tuple(map(float, p.split(","))) for p in pts.split()]
        if abs(coords[0][0] - coords[-1][0]) < 2 and abs(coords[0][1] - coords[-1][1]) > 20:
            xs.append(sum(c[0] for c in coords) / len(coords))
    xs.sort()
    gaps = [b - a for a, b in zip(xs, xs[1:])]
    assert gaps and all(abs(g - 40.0) < 0.15 for g in gaps), gaps  # the scale is unchanged by the smaller frame
    (OUT / "layout_arranged.svg").write_text(svg2)

    # Location (inset) map at 1:250 000: the main frame's outline is 25 000 / 250 000 of the frame's size
    page.get_by_test_id("inset-show").check()
    page.get_by_test_id("inset-scale").fill("250000")
    page.get_by_test_id("layout-refresh").click()
    expect(page.get_by_test_id("layout-refresh")).to_be_enabled(timeout=60000)
    expect(page.get_by_test_id("arrange-inset")).to_be_visible()
    shot(page, "l1c_layout_inset")
    with page.expect_download(timeout=120000) as d:
        page.get_by_test_id("export-svg").click()
    svg3 = Path(d.value.path()).read_text()
    ins = svg3[svg3.index('<g data-element="inset">'):]
    ins = ins[:ins.index("</g>")]
    ext = re.search(r'data-role="extent"[^>]* width="([^"]+)" height="([^"]+)"', ins)
    fw = frame_width(svg3)
    assert ext and abs(float(ext.group(1)) - fw / 10) < 0.005 * fw / 10 + 0.05, (ext.group(1) if ext else None, fw)
    assert "Location · 1:250 000" in ins and "<image" in ins
    (OUT / "layout_inset.svg").write_text(svg3)

    # Alignment guides: drag the location map 3 mm left; it snaps to the map frame's left edge (tolerance 2 mm)
    px_mm = page.get_by_test_id("arrange-overlay").bounding_box()["width"] / 420.0  # A3 landscape
    ib = page.get_by_test_id("arrange-inset").bounding_box()
    page.mouse.move(ib["x"] + ib["width"] / 2, ib["y"] + ib["height"] / 2)
    page.mouse.down()
    page.mouse.move(ib["x"] + ib["width"] / 2 - 3.6 * px_mm, ib["y"] + ib["height"] / 2, steps=6)
    expect(page.get_by_test_id("arrange-guide").first).to_be_visible()
    page.mouse.up()
    expect(page.get_by_test_id("layout-refresh")).to_be_enabled(timeout=60000)
    with page.expect_download(timeout=120000) as d:
        page.get_by_test_id("export-svg").click()
    svg4 = Path(d.value.path()).read_text()
    frame_x = float(re.search(r'<image x="([^"]+)"', svg4).group(1))
    inset_x = float(re.search(r'<g data-element="inset">.*?<image x="([^"]+)"', svg4, re.S).group(1))
    assert abs(inset_x - frame_x) < 0.051, (inset_x, frame_x)

    # Location map with its own layers: none -> only the background; geological units only -> units drawn
    import base64
    import io

    from PIL import Image

    def inset_colours():
        with page.expect_download(timeout=120000) as dl:
            page.get_by_test_id("export-svg").click()
        sv = Path(dl.value.path()).read_text()
        part = sv[sv.index('<g data-element="inset">'):]
        href = re.search(r'<image[^>]*href="data:image/(?:png|jpeg);base64,([^"]+)"', part).group(1)
        im = Image.open(io.BytesIO(base64.b64decode(href))).convert("RGB")
        return {c for _, c in im.getcolors(1 << 24)}

    page.get_by_test_id("inset-same-layers").uncheck()
    for n in ("geological_units", "structural_measurements", "faults"):
        expect(page.get_by_test_id(f"inset-layer-{n}")).to_be_checked()
        page.get_by_test_id(f"inset-layer-{n}").uncheck()
    page.get_by_test_id("layout-refresh").click()
    expect(page.get_by_test_id("layout-refresh")).to_be_enabled(timeout=60000)
    empty = inset_colours()
    assert empty == {(0xEE, 0xF0, 0xEC)}, empty  # background only (the extent outline is SVG, not in the image)
    page.get_by_test_id("inset-layer-geological_units").check()
    page.get_by_test_id("layout-refresh").click()
    expect(page.get_by_test_id("layout-refresh")).to_be_enabled(timeout=60000)
    units = inset_colours()
    assert len(units) > len(empty) + 20, (len(units), len(empty))
    shot(page, "l1d_layout_inset_layers")

    with page.expect_download(timeout=180000) as d:
        page.get_by_test_id("export-pdf").click()
    pdf = Path(d.value.path()).read_bytes()
    assert pdf[:5] == b"%PDF-" and len(pdf) > 50_000
    (OUT / "layout.pdf").write_bytes(pdf)

    with page.expect_download(timeout=180000) as d:
        page.get_by_test_id("export-png").click()
    png = Path(d.value.path()).read_bytes()
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    (OUT / "layout.png").write_bytes(png)

    # Atlas: one page per geological unit, sorted by code, each fitted with a 10 % margin
    import math

    import httpx

    pid0 = next(p["id"] for p in httpx.get(f"{URL}/api/projects").json() if p["name"] == name)
    units_ds = next(d for d in httpx.get(f"{URL}/api/projects/{pid0}/datasets").json() if d["name"] == "geological_units")
    feats = httpx.get(f"{URL}/api/datasets/{units_ds['id']}/features", params={"geometry": "true", "limit": 500}).json()["features"]
    feats.sort(key=lambda f: (str(f["properties"]["unit_code"]).lower(), f["id"]))
    n_units = len(feats)
    assert n_units >= 3
    page.get_by_test_id("layout-title").fill("Unit {unit_code} — sheet {page} of {pages}")
    page.get_by_test_id("atlas-enable").check()
    page.get_by_test_id("atlas-layer").select_option(label="geological_units")
    page.get_by_test_id("atlas-sort").select_option("unit_code")
    expect(page.get_by_test_id("atlas-page")).to_contain_text(f"Page 1 of {n_units}", timeout=30000)
    expect(page.get_by_test_id("export-pdf")).to_contain_text(f"PDF ({n_units} pages)")

    def expected_scale(f):  # same rule as the app: Mercator extent x cos(centre latitude), +10 % per side, nice value up
        xs, ys = [], []
        def walk(c):
            if isinstance(c[0], (int, float)):
                xs.append(c[0]); ys.append(c[1])
            else:
                for q in c:
                    walk(q)
        walk(f["geometry"]["coordinates"])
        R = 6378137
        my = lambda la: R * math.log(math.tan(math.pi / 4 + math.radians(la) / 2))  # noqa: E731
        cy = (my(min(ys)) + my(max(ys))) / 2
        lat_c = math.degrees(2 * math.atan(math.exp(cy / R)) - math.pi / 2)
        k = math.cos(math.radians(lat_c))
        return k, R * math.radians(max(xs) - min(xs)), my(max(ys)) - my(min(ys))

    page.get_by_test_id("atlas-next").click()
    expect(page.get_by_test_id("atlas-page")).to_contain_text(f"Page 2 of {n_units}")
    expect(page.get_by_test_id("layout-refresh")).to_be_enabled(timeout=60000)
    with page.expect_download(timeout=120000) as d:
        page.get_by_test_id("export-svg").click()
    svg2 = Path(d.value.path()).read_text()
    code2 = feats[1]["properties"]["unit_code"]
    assert f"Unit {code2} — sheet 2 of {n_units}" in svg2.replace("&#8212;", "—")
    hl = re.search(r'<g data-element="atlas-highlight"[^>]*>(.*?)</g>', svg2, re.S)
    assert hl and 'data-role="outline"' in hl.group(1) and 'data-role="dim"' not in hl.group(1)
    sc2 = int(re.search(r"1:(\d+)", page.get_by_test_id("atlas-page").inner_text().replace(",", "")).group(1))
    imgs = [(float(w), float(h)) for w, h in re.findall(r'<image [^>]*width="([\d.]+)" height="([\d.]+)" preserveAspectRatio="none"', svg2)]
    fw, fh = max(imgs)  # the map frame is the largest image on the page
    k, wx, hy = expected_scale(feats[1])
    need = max(wx * k * 1.2 / (fw / 1000), hy * k * 1.2 / (fh / 1000))
    assert need <= sc2 <= need * 2.5, (need, sc2)  # fitted, then rounded up to 1/1.25/2/2.5/5 x 10^n
    page.get_by_test_id("atlas-highlight").select_option("dim")
    with page.expect_download(timeout=120000) as d:
        page.get_by_test_id("export-svg").click()
    assert 'data-role="dim" fill="#ffffff" fill-opacity="0.55" fill-rule="evenodd"' in Path(d.value.path()).read_text()
    with page.expect_download(timeout=300000) as d:
        page.get_by_test_id("export-pdf").click()
    atlas_pdf = Path(d.value.path()).read_bytes()
    n_pages = len(re.findall(rb"/Type\s*/Page(?![a-zA-Z])", atlas_pdf))  # page objects are not compressed by jsPDF
    assert atlas_pdf[:5] == b"%PDF-" and n_pages == n_units, n_pages
    shot(page, "l1e_layout_atlas")

    page.get_by_test_id("layout-save").click()
    page.get_by_test_id("layout-composer").locator("button[title=Close]").click()
    page.get_by_test_id("tb-save").click()
    expect(page.get_by_test_id("toast-success").last).to_contain_text("saved")
    # Layout persists with the project
    open_app(page)
    page.locator(".project-open", has_text=name).click()
    page.get_by_test_id("menu-layout").click()
    expect(page.locator(".menu-item", has_text="Layout 1")).to_be_visible()
    import httpx

    pid = next(p["id"] for p in httpx.get(f"{URL}/api/projects").json() if p["name"] == name)
    stored = httpx.get(f"{URL}/api/projects/{pid}").json()["state"]["layouts"][0]
    assert set(stored["items"]) >= {"legend", "frame"} and stored["annotations"][0]["text"] == "Mapped area: SYNTHETIC block"
    assert stored["atlas"]["enabled"] and stored["atlas"]["layerId"] and stored["atlas"]["sortField"] == "unit_code"


def test_drillholes_workflow(page: Page):
    """Phase 4: drillhole import with explicit conventions, validation, derived layers, strip log, identify link."""
    name = f"E2E drillholes {int(time.time())}"
    page.goto(URL)
    page.get_by_test_id("new-project-name").fill(name)
    pick_crs(page, ".start .crs-picker", "EPSG:31983")
    page.get_by_test_id("create-project").click()
    expect(page.get_by_test_id("project-title")).to_contain_text(name)

    page.get_by_test_id("menu-drillholes").click()
    page.get_by_test_id("menu-bh-import").click()
    page.get_by_test_id("bh-files").set_input_files([str(SAMPLES / f"synthetic_dh_{n}.csv") for n in ("collar", "survey", "lithology", "assay")])
    expect(page.get_by_test_id("bh-run")).to_be_visible(timeout=30000)
    # Convention is never assumed: importing without choosing it is refused
    page.get_by_test_id("bh-run").click()
    expect(page.get_by_test_id("toast-warning").last).to_contain_text("dip convention")
    expect(page.locator(".field-hint", has_text="negative")).to_be_visible()
    page.get_by_test_id("bh-dip").select_option("negative_down")
    page.get_by_test_id("bh-name").fill("Synthetic drillholes")
    page.get_by_test_id("bh-run").click()
    expect(page.get_by_test_id("bh-summary")).to_contain_text("Imported 8 holes", timeout=60000)
    expect(page.get_by_test_id("bh-summary")).to_contain_text("2 validation error(s)")
    page.get_by_test_id("bh-done").click()

    tree = page.get_by_test_id("layer-tree").inner_text()
    for n in ("collars", "traces", "lithology", "assay"):
        assert n in tree, tree
    expect(page.get_by_test_id("bh-holes")).to_contain_text("SYN-DH-08")
    expect(page.get_by_test_id("bh-hole-SYN-DH-03")).to_contain_text("2 err")
    shot(page, "d1_drillholes_map")

    page.get_by_test_id("bh-hole-SYN-DH-03").click()
    expect(page.get_by_test_id("bh-log-svg")).to_be_visible()
    log = page.get_by_test_id("bh-log")
    expect(log).to_contain_text("lithology")
    expect(log).to_contain_text("overlap")
    assert page.locator("[data-testid=bh-log-svg] rect[fill='#c92a2a']").count() >= 1  # overlap marker on the track
    shot(page, "d2_strip_log")
    page.keyboard.press("Escape")

    page.get_by_test_id("bh-qc-tab").click()
    expect(page.get_by_test_id("bh-panel")).to_contain_text("Gap 40-45 m")

    # Identify a collar -> link to its log
    page.get_by_test_id("tb-identify").click()
    pt = page.evaluate("""() => { const m = window.__tfMap; const p = m.project([-43.994846134332626, -19.922322438379414]); return [p.x, p.y]; }""")
    box = page.get_by_test_id("map").bounding_box()
    page.mouse.click(box["x"] + pt[0], box["y"] + pt[1])
    expect(page.get_by_test_id("open-log").first).to_contain_text("SYN-DH-03", timeout=10000)
    page.get_by_test_id("open-log").first.click()
    expect(page.get_by_test_id("bh-log")).to_contain_text("SYN-DH-03")
    page.keyboard.press("Escape")
    page.get_by_test_id("tb-save").click()
    expect(page.get_by_test_id("toast-success").last).to_contain_text("saved")


def _api_seed_section_project(name: str) -> str:
    """Create a project with DEM, geology and drillholes through the API (the UI workflow under test is the section)."""
    import httpx

    c = httpx.Client(base_url=URL, timeout=120)
    pid = c.post("/api/projects", json={"name": name, "crs": "EPSG:31983"}).raise_for_status().json()["id"]

    def up(*paths):
        return c.post("/api/uploads", files=[("files", (p.name, p.read_bytes())) for p in paths]).raise_for_status().json()

    def imp(u, **body):
        return c.post(f"/api/projects/{pid}/datasets/import", params={"upload_id": u["upload_id"]},
                      json={"path": u["items"][0]["path"], **body}).raise_for_status().json()

    g = up(SAMPLES / "synthetic_geology_utm23s.gpkg")
    for layer, sid in (("geological_units", "builtin:geological_unit"), ("faults", "builtin:fault"), ("structural_measurements", "builtin:structural_measurement")):
        d = imp(g, layer=layer, name=f"{layer} (synthetic)")
        c.put(f"/api/datasets/{d['id']}/geology", json={"schema_id": sid}).raise_for_status()
    imp(up(SAMPLES / "synthetic_dem_utm23s.tif"), name="DEM 25 m (synthetic)")
    files = [SAMPLES / f"synthetic_dh_{n}.csv" for n in ("collar", "survey", "lithology")]
    u = up(*files)
    path = {i["file"]: i["path"] for i in u["items"]}
    c.post(f"/api/projects/{pid}/boreholes/import", params={"upload_id": u["upload_id"]}, json={
        "name": "Drillholes (synthetic)", "crs": "EPSG:31983", "dip_convention": "negative_down",
        "collar": {"path": path["synthetic_dh_collar.csv"], "hole_id": "HOLE_ID", "x": "EAST", "y": "NORTH", "z": "RL",
                   "total_depth": "MAX_DEPTH", "azimuth": "AZI", "dip": "DIP"},
        "survey": {"path": path["synthetic_dh_survey.csv"], "hole_id": "HOLE_ID", "depth": "DEPTH", "azimuth": "AZI", "dip": "DIP"},
        "intervals": [{"path": path["synthetic_dh_lithology.csv"], "table": "lithology", "hole_id": "HOLE_ID",
                       "depth_from": "FROM", "depth_to": "TO", "full_coverage": True}]}).raise_for_status()
    return pid


def test_cross_section_workflow(page: Page):
    """Phase 4b: draw a section line, project data, interpret on the section, save, export SVG/PDF/GeoJSON, persist."""
    import json as _json

    import httpx
    from pyproj import Transformer

    name = f"E2E sections {int(time.time())}"
    pid = _api_seed_section_project(name)
    page.goto(URL)
    page.locator(".project-open", has_text=name).click()
    expect(page.get_by_test_id("project-title")).to_contain_text(name)

    # A -> A' through SYN-DH-04 and SYN-DH-03 (same line as the demo)
    h4, h3 = (606300.0, 7795500.0), (605200.0, 7796800.0)
    dx, dy = h3[0] - h4[0], h3[1] - h4[1]
    a = (h4[0] - 0.8 * dx, h4[1] - 0.8 * dy)
    b = (h3[0] + 1.2 * dx, h3[1] + 1.2 * dy)
    tr = Transformer.from_crs("EPSG:31983", "EPSG:4326", always_xy=True)
    la, lb = tr.transform(*a), tr.transform(*b)
    page.get_by_test_id("menu-drillholes").click()
    page.get_by_test_id("menu-section-new").click()
    expect(page.get_by_test_id("sections-panel")).to_be_visible()
    page.wait_for_timeout(500)  # the dock changes the map size
    page.evaluate("() => window.__tfMap.resize()")
    page.evaluate(f"() => window.__tfMap.jumpTo({{center: [{(la[0] + lb[0]) / 2}, {(la[1] + lb[1]) / 2}], zoom: 13}})")
    page.wait_for_timeout(800)
    pa = page.evaluate(f"() => {{ const p = window.__tfMap.project([{la[0]}, {la[1]}]); return [p.x, p.y]; }}")
    pb = page.evaluate(f"() => {{ const p = window.__tfMap.project([{lb[0]}, {lb[1]}]); return [p.x, p.y]; }}")
    box = page.get_by_test_id("map").bounding_box()

    page.mouse.click(box["x"] + pa[0], box["y"] + pa[1])
    page.mouse.dblclick(box["x"] + pb[0], box["y"] + pb[1])
    dlg = page.get_by_test_id("section-new")
    expect(dlg).to_be_visible()
    expect(page.get_by_test_id("section-crs")).to_have_value("EPSG:31983")  # project CRS (projected) — shown, not hidden
    page.get_by_test_id("section-width").fill("600")
    dlg.locator("label.check", has_text="geological_units").locator("input").check()
    dlg.locator("label.check", has_text="faults").locator("input").check()
    dlg.locator("label.check", has_text="structural_measurements").locator("input").check()
    expect(page.get_by_test_id("section-dem")).not_to_have_value("")
    expect(page.get_by_test_id("section-table")).to_have_value("lithology")
    dlg.locator("input[type=number]").nth(1).fill("2")  # VE
    page.get_by_test_id("section-create").click()

    viewer = page.get_by_test_id("section-viewer")
    expect(viewer).to_be_visible(timeout=30000)
    svg = page.get_by_test_id("section-svg")
    expect(page.get_by_test_id("section-ve-label")).to_contain_text("V.E. ×2")
    expect(page.get_by_test_id("sec-hole-SYN-DH-03")).to_be_attached()
    expect(page.get_by_test_id("sec-hole-SYN-DH-04")).to_be_attached()
    expect(svg).to_contain_text("SYNTHETIC DATA")
    secs = httpx.get(f"{URL}/api/projects/{pid}/sections").json()
    assert len(secs) == 1 and abs(secs[0]["length"] - 5109) < 30, secs  # drawn by mouse: a few pixels of tolerance
    sid = secs[0]["id"]
    data = httpx.get(f"{URL}/api/sections/{sid}/data").json()
    assert {h["hole_id"] for h in data["boreholes"]} >= {"SYN-DH-03", "SYN-DH-04"}
    assert data["structures"] and data["surface_units"] and data["topography"]
    shot(page, "s1_section_viewer")

    # Interpret: a fault line (2 vertices) and a unit polygon (3 vertices)
    fr = svg.locator("rect[stroke='#212529']").bounding_box()
    P = lambda fx, fy: (fr["x"] + fx * fr["width"], fr["y"] + fy * fr["height"])  # noqa: E731
    page.get_by_test_id("si-line").click()
    page.get_by_test_id("si-role").select_option("fault")
    page.get_by_test_id("si-label").fill("F-interp")
    page.get_by_test_id("section-viewer").locator("input[type=checkbox]").first.uncheck()  # no snapping for exact clicks
    page.mouse.click(*P(0.55, 0.15))
    page.mouse.dblclick(*P(0.62, 0.85))
    expect(page.get_by_test_id("si-list")).to_contain_text("F-interp")
    page.get_by_test_id("si-polygon").click()
    page.get_by_test_id("si-unit").fill("Pms")
    page.mouse.click(*P(0.70, 0.40))
    page.mouse.click(*P(0.90, 0.40))
    page.mouse.click(*P(0.80, 0.80))
    page.keyboard.press("Enter")
    expect(page.get_by_test_id("si-list")).to_contain_text("Pms")
    page.get_by_test_id("section-save").click()
    expect(page.get_by_test_id("toast-success").last).to_contain_text("version 1")
    s1 = httpx.get(f"{URL}/api/sections/{sid}").json()
    feats = s1["interpretation"]["features"]
    assert [f["kind"] for f in feats] == ["line", "polygon"] and feats[0]["role"] == "fault"
    assert len(feats[0]["coords"]) == 2 and len(feats[1]["coords"]) == 3
    # stored in TRUE metres: the screen slope (VE 2) is twice the stored slope
    (d0, z0), (d1, z1) = feats[0]["coords"]
    hpx = (0.62 - 0.55) * fr["width"]
    vpx = (0.85 - 0.15) * fr["height"]
    assert abs((z0 - z1) / (d1 - d0) * 2 - vpx / hpx) < 0.05 * (vpx / hpx)

    # Edit: drag the first vertex of the fault, save -> version 2
    page.get_by_test_id("si-list").locator("tr", has_text="F-interp").click()
    hb = page.get_by_test_id("si-handle-0").bounding_box()
    page.mouse.move(hb["x"] + 4, hb["y"] + 4)
    page.mouse.down()
    page.mouse.move(hb["x"] + 64, hb["y"] + 4, steps=5)
    page.mouse.up()
    page.get_by_test_id("section-save").click()
    expect(page.get_by_test_id("toast-success").last).to_contain_text("version 2")
    s2 = httpx.get(f"{URL}/api/sections/{sid}").json()
    assert s2["interpretation"]["features"][0]["coords"][0][0] > d0 + 20
    shot(page, "s2_section_interpreted")

    # Exports
    with page.expect_download() as dl:
        page.get_by_test_id("section-export-svg").click()
    svg_txt = Path(dl.value.path()).read_text()
    assert "V.E. ×2" in svg_txt and "SYN-DH-03" in svg_txt
    assert "data-noexport" not in svg_txt and "si-handle" not in svg_txt  # editing handles are not exported
    with page.expect_download(timeout=60000) as dl:
        page.get_by_test_id("section-export-pdf").click()
    pdf = Path(dl.value.path()).read_bytes()
    assert pdf[:4] == b"%PDF" and len(pdf) > 10000
    (OUT / "section.pdf").write_bytes(pdf)
    with page.expect_download() as dl:
        page.get_by_test_id("section-export-geojson").click()
    gj = _json.loads(Path(dl.value.path()).read_text())
    assert len(gj["features"]) == 2 and len(gj["features"][0]["geometry"]["coordinates"][0]) == 3
    assert gj["features"][0]["properties"]["data_status"] == "interpreted"

    # Close; the section line is drawn on the map; reopen the project: section and interpretation persist
    page.locator(".section-viewer .composer-head button[aria-label=Close]").click()
    expect(page.locator(".section-end-label").first).to_be_visible()
    page.get_by_test_id("tb-save").click()

    # A second section B-B' across the middle of A-A' (through the API), and a contact named "Top X" on both:
    # z 400 on A-A', 410 on B-B' -> a 10 m mis-tie at the crossing
    (ax, ay), (bx, by) = s2["line"][0], s2["line"][-1]
    L = s2["length"]
    mx, my = (ax + bx) / 2, (ay + by) / 2
    ux, uy = (bx - ax) / L, (by - ay) / L
    line_b = [[mx + 1000 * uy, my - 1000 * ux], [mx - 1000 * uy, my + 1000 * ux]]
    r = httpx.post(f"{URL}/api/projects/{pid}/sections", json={"name": "B-B'", "crs": "EPSG:31983", "line_crs": "EPSG:31983",
                                                              "line": line_b, "width": 300, "settings": s2["settings"], "display": {"ve": 1}})
    assert r.status_code == 201, r.text
    sec_b = r.json()
    top = {"kind": "line", "role": "contact", "properties": {"label": "Top X"}}
    r = httpx.put(f"{URL}/api/sections/{sid}/interpretation", json={
        "base_version": s2["interpretation_version"],
        "features": s2["interpretation"]["features"] + [{**top, "id": "topx", "coords": [[0, 400], [L, 400]]}]})
    assert r.status_code == 200, r.text
    r = httpx.put(f"{URL}/api/sections/{sec_b['id']}/interpretation", json={"base_version": 0, "features": [{**top, "id": "topx", "coords": [[0, 410], [2000, 410]]}]})
    assert r.status_code == 200, r.text

    page.goto(URL)
    page.locator(".project-open", has_text=name).click()
    page.get_by_test_id("menu-drillholes").click()
    page.get_by_test_id("menu-sections").click()
    expect(page.get_by_test_id("sections-list")).to_contain_text("3 interp.")

    # Compare the two sections: same scale, tie marked on both, the mis-tie flagged
    expect(page.get_by_test_id("section-compare-btn")).to_be_disabled()
    page.get_by_test_id(f"section-cmp-{s2['name']}").check()
    page.get_by_test_id("section-cmp-B-B'").check()
    page.get_by_test_id("section-compare-btn").click()
    cmp = page.get_by_test_id("section-compare")
    expect(cmp).to_be_visible()
    expect(page.get_by_test_id("cmp-tie-0")).to_contain_text("angle 90°", timeout=30000)
    row = page.get_by_test_id("cmp-row-Top X")
    expect(row.locator("td").nth(1)).to_have_text("400")
    expect(row.locator("td").nth(2)).to_have_text("410")
    expect(row.locator("td").nth(3)).to_have_text("10 ⚠")
    expect(row).to_have_class("err-row")
    for nm in (s2["name"], "B-B'"):
        expect(page.get_by_test_id(f"cmp-panel-{nm}").get_by_test_id("sec-tie-0")).to_be_attached()
    # one horizontal scale: B-B' (2000 m) is drawn 2000/L as wide as A-A'
    frames = [page.get_by_test_id(f"cmp-panel-{nm}").locator("rect[stroke='#212529']").bounding_box() for nm in (s2["name"], "B-B'")]
    assert abs(frames[1]["width"] / frames[0]["width"] - 2000 / L) < 0.01, (frames, L)
    assert abs(frames[1]["height"] - frames[0]["height"]) < 1
    # the tie is drawn at the middle of A-A' and the middle of B-B'
    for nm, fr_ in zip((s2["name"], "B-B'"), frames):
        tx = page.get_by_test_id(f"cmp-panel-{nm}").get_by_test_id("sec-tie-0").locator("line").bounding_box()
        assert abs((tx["x"] - fr_["x"]) / fr_["width"] - 0.5) < 0.01, (nm, tx, fr_)
    # a larger tolerance clears the flag; V.E. applies to both drawings
    page.get_by_test_id("cmp-tol").fill("20")
    expect(row).not_to_have_class("err-row")
    page.get_by_test_id("cmp-ve").fill("3")
    for nm in (s2["name"], "B-B'"):
        expect(page.get_by_test_id(f"cmp-panel-{nm}").get_by_test_id("section-ve-label")).to_contain_text("V.E. ×3")
    page.get_by_test_id("cmp-columns").click()
    shot(page, "s3_sections_compared")
    with page.expect_download() as dl:
        page.get_by_test_id("cmp-export-svg").click()
    both = Path(dl.value.path()).read_text()
    assert both.count("Cross-section ") == 2 and "× B-B'" in both and "data-noexport" not in both
    page.get_by_test_id("cmp-close").click()


def test_magnetics_workflow(page: Page):
    """Phase 5: register a magnetic survey, QC (planted spikes/dummy/gap), profile, grid, RTP through the toolbox."""
    import httpx

    name = f"E2E magnetics {int(time.time())}"
    c = httpx.Client(base_url=URL, timeout=120)
    pid = c.post("/api/projects", json={"name": name, "crs": "EPSG:31983"}).raise_for_status().json()["id"]
    f = SAMPLES / "synthetic_mag_survey_utm23s.csv"
    u = c.post("/api/uploads", files=[("files", (f.name, f.read_bytes()))]).raise_for_status().json()
    c.post(f"/api/projects/{pid}/datasets/import", params={"upload_id": u["upload_id"]},
           json={"path": u["items"][0]["path"], "x_field": "X", "y_field": "Y", "assign_crs": "EPSG:31983", "name": "Aeromag (synthetic)"}).raise_for_status()

    page.goto(URL)
    page.locator(".project-open", has_text=name).click()
    expect(page.get_by_test_id("project-title")).to_contain_text(name)
    page.get_by_test_id("menu-geophysics").click()
    page.get_by_test_id("menu-geo-panel").click()
    reg = page.get_by_test_id("geo-register")
    expect(page.get_by_test_id("geo-channel")).to_have_value("TMI")
    expect(page.get_by_test_id("geo-line")).to_have_value("LINE")
    page.get_by_test_id("geo-status").select_option("corrected")
    page.get_by_test_id("geo-spacing").fill("200")
    page.get_by_test_id("geo-has-field").check()
    # IGRF-14 at the layer centre (prefilled from the extent): the form is filled with the computed direction
    expect(page.get_by_test_id("igrf-lat")).not_to_have_value("")
    page.get_by_test_id("igrf-date").fill("2024-08-14")
    page.get_by_test_id("igrf-h").fill("900")
    page.get_by_test_id("igrf-run").click()
    expect(page.get_by_test_id("igrf-result")).to_contain_text("non-definitive")
    lat, lon = float(page.get_by_test_id("igrf-lat").input_value()), float(page.get_by_test_id("igrf-lon").input_value())
    ref = c.post("/api/geomag/igrf", json={"latitude": lat, "longitude": lon, "height_m": 900, "date": "2024-08-14"}).json()
    assert abs(float(page.get_by_test_id("geo-inc").input_value()) - ref["field"]["i"]) < 1e-3
    assert abs(float(page.get_by_test_id("geo-dec").input_value()) - ref["field"]["d"]) < 1e-3
    # typed values replace the computed ones (and the IGRF attribution)
    page.get_by_test_id("geo-inc").fill("-36.5")
    page.get_by_test_id("geo-dec").fill("-22")
    reg.get_by_test_id("geo-register-btn").click()
    expect(page.get_by_test_id("geo-meta")).to_contain_text("I -36.5°")

    page.get_by_test_id("geo-run-qc").click()
    qc = page.get_by_test_id("geo-qc")
    expect(qc).to_contain_text("18332 / 37", timeout=30000)
    expect(qc).to_contain_text("Flagged records4")
    expect(page.get_by_test_id("geo-line-1050")).to_contain_text("1 spike")
    expect(page.get_by_test_id("geo-line-1190")).to_contain_text("1 gap")
    page.get_by_test_id("geo-line-1050").click()
    prof = page.get_by_test_id("geo-profile-svg")
    expect(prof).to_be_visible()
    assert prof.locator("path[fill='#e03131']").count() == 1  # the planted spike, marked
    shot(page, "g1_profile")
    page.keyboard.press("Escape")

    expect(page.get_by_test_id("geo-cell")).to_have_value("50")
    page.get_by_test_id("geo-grid").click()
    expect(page.get_by_test_id("layer-tree")).to_contain_text("TMI grid 50 m", timeout=60000)

    page.get_by_test_id("tb-processing").click()
    page.get_by_test_id("op-magnetics.reduction_to_pole").click()
    sel = page.get_by_test_id("input-grid")
    sel.select_option(label=sel.locator("option", has_text="TMI grid").first.inner_text())
    expect(page.get_by_test_id("run-op")).to_be_enabled(timeout=10000)  # I/D inherited from the survey: valid without parameters
    page.get_by_test_id("run-op").click()
    expect(page.get_by_test_id("layer-tree")).to_contain_text("RTP", timeout=60000)
    ds = c.get(f"/api/projects/{pid}/datasets").json()
    rtp = next(d for d in ds if d["name"].endswith("RTP"))
    g = rtp["metadata"]["geophysics"]
    assert g["quantity"].startswith("RTP (I -36.5") and g["units"] == "nT" and [x["operation"] for x in g["chain"]] == ["magnetics.reduction_to_pole"]
    lin = c.get(f"/api/datasets/{rtp['id']}/lineage").json()
    assert {"geophysics.grid", "magnetics.reduction_to_pole"} <= {r["operation"] for r in lin["runs"]}
    shot(page, "g2_rtp_map")

    # the same survey gridded by minimum curvature with tension
    page.get_by_test_id("grid-method").select_option("minimum_curvature")
    expect(page.get_by_test_id("grid-tension")).to_have_value("0.25")
    page.get_by_test_id("geo-grid").click()
    def mc_grid():
        return next((d for d in c.get(f"/api/projects/{pid}/datasets").json()
                     if (d["metadata"].get("geophysics") or {}).get("gridding", {}).get("method") == "minimum_curvature"), None)

    deadline = time.time() + 120
    while (mcg := mc_grid()) is None and time.time() < deadline:
        page.wait_for_timeout(1000)
    assert mcg is not None, "minimum-curvature grid not created"
    info = mcg["metadata"]["geophysics"]["gridding"]["minimum_curvature"]
    assert info["tension"] == 0.25 and info["max_misfit"] < 1e-6
    cubic = next(d for d in c.get(f"/api/projects/{pid}/datasets").json()
                 if (d["metadata"].get("geophysics") or {}).get("gridding", {}).get("method") == "cubic")
    # QC ran before gridding: both grids must leave out the planted dummy (-99999) and spikes
    assert cubic["metadata"]["geophysics"]["gridding"]["exclude_flagged"] is True
    assert mcg["metadata"]["geophysics"]["gridding"]["exclude_flagged"] is True
    a, b = c.get(f"/api/datasets/{mcg['id']}/stats").json(), c.get(f"/api/datasets/{cubic['id']}/stats").json()
    band = lambda st: st["bands"][0] if "bands" in st else st[0]  # noqa: E731
    for st_ in (a, b):
        assert 23300 < band(st_)["min"] and band(st_)["max"] < 23700  # synthetic TMI around 23 500 nT
    assert abs(band(a)["mean"] - band(b)["mean"]) < 2  # nT: both grids describe the same field
    shot(page, "g3_mincurv_grid")

    # ordinary kriging: fit the variogram in the panel, use the best model, grid with a standard-deviation layer
    page.get_by_test_id("grid-method").select_option("ordinary_kriging")
    expect(page.get_by_test_id("kv-options")).to_be_visible()
    page.get_by_test_id("kv-fit").click()
    expect(page.get_by_test_id("kv-plot")).to_be_visible(timeout=60000)
    assert page.get_by_test_id("kv-point").count() >= 5
    chosen = page.locator("[data-testid^='kv-fit-']", has_text="★")
    expect(chosen).to_have_count(1)
    chosen_type = chosen.get_attribute("data-testid").removeprefix("kv-fit-")
    page.get_by_test_id(f"kv-use-{chosen_type}").click()
    expect(page.get_by_test_id("kv-type")).to_have_value(chosen_type)
    sill = float(page.get_by_test_id("kv-sill").input_value())
    assert sill > 0 and float(page.get_by_test_id("kv-range").input_value()) > 0
    page.get_by_test_id("kv-plot").scroll_into_view_if_needed()
    shot(page, "g3b_kriging_variogram")
    page.get_by_test_id("geo-grid").click()

    def kr_grids():
        return [d for d in c.get(f"/api/projects/{pid}/datasets").json()
                if (d["metadata"].get("geophysics") or {}).get("gridding", {}).get("method") == "ordinary_kriging"]

    deadline = time.time() + 120
    while len(kg := kr_grids()) < 2 and time.time() < deadline:
        page.wait_for_timeout(1000)
    assert len(kg) == 2, "kriging estimate and standard-deviation grids not both created"
    est = next(d for d in kg if d["metadata"]["geophysics"].get("channel_kind") != "kriging_std")
    sd = next(d for d in kg if d["metadata"]["geophysics"].get("channel_kind") == "kriging_std")
    kinfo = est["metadata"]["geophysics"]["gridding"]["kriging"]
    assert kinfo["model_source"] == "entered" and kinfo["model"]["structures"][0]["type"] == chosen_type
    assert abs(kinfo["model"]["structures"][0]["sill"] - sill) <= 1e-3 * sill + 1e-6  # the value shown in the panel
    assert sd["metadata"]["geophysics"]["kriging_estimate"] == est["id"]
    e_st = band(c.get(f"/api/datasets/{est['id']}/stats").json())
    assert 23300 < e_st["min"] and e_st["max"] < 23700 and abs(e_st["mean"] - band(b)["mean"]) < 2
    assert band(c.get(f"/api/datasets/{sd['id']}/stats").json())["min"] >= 0
    expect(page.get_by_test_id("layer-tree")).to_contain_text("kriging std", timeout=30000)
    shot(page, "g3c_kriging_std")
    page.get_by_test_id("tb-save").click()
    expect(page.get_by_test_id("toast-success").last).to_contain_text("saved")


def test_gravity_workflow(page: Page):
    """Phase 5b: register relative gravity readings, drift + full reduction with terrain correction, grid the anomaly."""
    import json as _json

    import httpx

    name = f"E2E gravity {int(time.time())}"
    base = _json.loads((SAMPLES / "synthetic_gravity_base.json").read_text())
    c = httpx.Client(base_url=URL, timeout=120)
    pid = c.post("/api/projects", json={"name": name, "crs": "EPSG:31983"}).raise_for_status().json()["id"]
    for f, body in ((SAMPLES / "synthetic_gravity_stations_utm23s.csv", {"x_field": "X", "y_field": "Y", "assign_crs": "EPSG:31983", "name": "Gravity stations (synthetic)"}),
                    (SAMPLES / "synthetic_dem_utm23s.tif", {"name": "DEM 25 m (synthetic)"})):
        u = c.post("/api/uploads", files=[("files", (f.name, f.read_bytes()))]).raise_for_status().json()
        c.post(f"/api/projects/{pid}/datasets/import", params={"upload_id": u["upload_id"]}, json={"path": u["items"][0]["path"], **body}).raise_for_status()

    page.goto(URL)
    page.locator(".project-open", has_text=name).click()
    page.get_by_test_id("menu-geophysics").click()
    page.get_by_test_id("menu-geo-panel").click()
    expect(page.get_by_test_id("geo-method")).to_have_value("gravity")  # READING column recognised; shown, not silently applied
    expect(page.get_by_test_id("geo-kind")).to_have_value("relative_reading")
    expect(page.get_by_test_id("grav-elev")).to_have_value("ELEV")
    expect(page.get_by_test_id("grav-time")).to_have_value("TIME_H")
    expect(page.get_by_test_id("grav-base")).to_have_value("BASE")
    page.get_by_test_id("grav-htype").select_option("ellipsoidal")
    page.get_by_test_id("grav-base-g").fill(str(base["gravity_mgal"]))
    page.get_by_test_id("grav-cf").fill(str(base["calibration_factor"]))
    page.get_by_test_id("geo-register-btn").click()
    expect(page.get_by_test_id("geo-meta")).to_contain_text("ellipsoidal")
    expect(page.get_by_test_id("grav-dem")).to_contain_text("DEM 25 m")
    page.get_by_test_id("grav-dem").select_option(label="DEM 25 m (synthetic)")
    page.get_by_test_id("grav-reduce").click()
    expect(page.get_by_test_id("layer-tree")).to_contain_text("reduced", timeout=120000)
    ds = c.get(f"/api/projects/{pid}/datasets").json()
    red = next(d for d in ds if "reduced" in d["name"])
    page.get_by_test_id("geo-dataset").select_option(red["id"])
    expect(page.get_by_test_id("grav-summary")).to_contain_text("complete Bouguer anomaly")
    expect(page.get_by_test_id("grav-repeats")).to_contain_text("Repeated stations")
    page.get_by_test_id("geo-grid").click()
    expect(page.get_by_test_id("layer-tree")).to_contain_text("cba_mgal grid", timeout=60000)
    shot(page, "g3_gravity")
    # numerical check of the reduced layer against the synthetic model truth
    import pandas as pd

    feats = c.get(f"/api/datasets/{red['id']}/features", params={"limit": 1000}).json()["features"]
    df = pd.DataFrame([f["properties"] for f in feats])
    truth = pd.read_csv(SAMPLES / "synthetic_gravity_model_truth.csv")
    m = df[df.BASE == 0].merge(truth, on="STATION")
    assert (m.cba_mgal - m.geological_mgal - m.regional_mgal).abs().max() < 0.05

    # the same reduction with the spherical cap (slab + Bullard B)
    page.get_by_test_id("geo-dataset").select_option(next(d["id"] for d in ds if d["name"] == "Gravity stations (synthetic)"))
    page.get_by_test_id("grav-dem").select_option(label="DEM 25 m (synthetic)")
    page.get_by_test_id("grav-bouguer").select_option("spherical_cap")
    page.get_by_test_id("grav-reduce").click()
    for _ in range(240):  # the job runs in the background: poll the project's datasets
        ds2 = c.get(f"/api/projects/{pid}/datasets").json()
        if sum(d["kind"] == "vector" and "reduced" in d["name"] for d in ds2) >= 2:
            break
        time.sleep(0.5)
    cap = next(d for d in ds2 if d["kind"] == "vector" and "reduced" in d["name"] and d["id"] != red["id"])
    expect(page.locator(f'[data-testid="geo-dataset"] option[value="{cap["id"]}"]')).to_have_count(1, timeout=60000)
    page.get_by_test_id("geo-dataset").select_option(cap["id"])
    expect(page.get_by_test_id("grav-summary")).to_contain_text("spherical cap")
    feats2 = c.get(f"/api/datasets/{cap['id']}/features", params={"limit": 1000}).json()["features"]
    d2 = pd.DataFrame([f["properties"] for f in feats2])
    assert d2.bullard_b_mgal.between(0.9, 1.2).all()  # stations at 775-1092 m
    both = df.merge(d2, on=["STATION", "TIME_H"], suffixes=("", "_cap"))
    assert len(both) == len(df)
    assert (both.cba_mgal - both.bullard_b_mgal - both.cba_mgal_cap).abs().max() < 1e-3

    # Earth tide from the panel (the synthetic readings carry none: only the plumbing is checked here)
    page.get_by_test_id("geo-dataset").select_option(next(d["id"] for d in ds if d["name"] == "Gravity stations (synthetic)"))
    page.get_by_test_id("grav-bouguer").select_option("slab")
    page.get_by_test_id("grav-tide").check()
    page.get_by_test_id("grav-tide-date").fill("2026-03-10")
    page.get_by_test_id("grav-tide-utc").fill("-3")
    # ocean loading from a BLQ file (SYNTHETIC gravity coefficients, Onsala layout) at the survey's centre
    import pandas as _pd
    from pyproj import Transformer as _Tr

    _st = _pd.read_csv(SAMPLES / "synthetic_gravity_stations_utm23s.csv")
    _lon, _lat = _Tr.from_crs("EPSG:31983", "EPSG:4326", always_xy=True).transform(_st.X.mean(), _st.Y.mean())
    blq = OUT / "synthetic_ocean_loading.blq"
    blq.write_text(
        "  SYN-1\n$$ Ocean loading gravity+tilt. Gravity is defined positive upwards.\n"
        f"$$ SYN-1, GRAV TILT lon/lat: {_lon:.4f} {_lat:.4f} 900.000\n$$ SYNTHETIC SCF=1.0E+04,1.0E+03,1.0E+03\n"
        "  52.99 27.70 10.08  7.53 37.82 25.05 11.57  5.64  1.93  0.98  0.87\n"
        "  30.99 17.62  5.76  5.09  6.24  4.44  2.06  1.32  0.82  0.35  0.62\n"
        "  19.95 11.06  3.80  3.41  1.82  2.61  0.67  0.87  0.76  0.37  0.42\n"
        " -140.2 -72.1 -171.1 -74.8 -10.4 -17.6 -12.9 -25.3 -168.0 -174.6 161.0\n"
        "   95.6 145.4  82.6 139.8 -20.6 -21.0 -19.1 -52.4 -136.7 174.0 163.4\n"
        "   42.1 101.9  15.5  99.6  80.7  57.3  91.2  35.4  13.6  19.3   7.0\n")
    page.get_by_test_id("grav-blq").set_input_files(str(blq))
    expect(page.get_by_test_id("grav-blq-sign")).to_have_value("positive_up")
    page.get_by_test_id("grav-reduce").click()
    for _ in range(240):
        ds3 = c.get(f"/api/projects/{pid}/datasets").json()
        tid = [d for d in ds3 if d["kind"] == "vector" and "reduced" in d["name"] and d["id"] not in (red["id"], cap["id"])]
        if tid:
            break
        time.sleep(0.5)
    tmeta = c.get(f"/api/datasets/{tid[0]['id']}").json()["metadata"]["geophysics"]["reduction"]["tide"]
    assert tmeta["survey_date"] == "2026-03-10" and tmeta["utc_offset_h"] == -3 and tmeta["gravimetric_factor"] == 1.16
    tfe = c.get(f"/api/datasets/{tid[0]['id']}/features", params={"limit": 5}).json()["features"]
    assert all(abs(f["properties"]["tide_mgal"]) < 0.35 for f in tfe)
    oinfo = c.get(f"/api/datasets/{tid[0]['id']}").json()["metadata"]["geophysics"]["reduction"]["ocean_loading"]
    assert oinfo["sites"][0]["name"] == "SYN-1" and oinfo["max_distance_km"] < 10
    assert all(abs(f["properties"]["ocean_load_mgal"]) < 0.02 for f in tfe)  # a few µGal

    # Orthometric heights without N: the reduction panel offers a geoid model; EGM96 gives h = H + N and the
    # indirect effect (the same stations imported again, registered from the panel)
    f = SAMPLES / "synthetic_gravity_stations_utm23s.csv"
    u = c.post("/api/uploads", files=[("files", (f.name, f.read_bytes()))]).raise_for_status().json()
    ortho = c.post(f"/api/projects/{pid}/datasets/import", params={"upload_id": u["upload_id"]},
                   json={"path": u["items"][0]["path"], "x_field": "X", "y_field": "Y", "assign_crs": "EPSG:31983",
                         "name": "Gravity stations, orthometric (synthetic)"}).raise_for_status().json()
    page.get_by_test_id("tb-save").click()
    expect(page.get_by_test_id("toast-success").last).to_contain_text("saved")
    page.goto(URL)
    page.locator(".project-open", has_text=name).click()
    page.wait_for_timeout(1500)
    if page.get_by_role("button", name="Discard").count():
        page.get_by_role("button", name="Discard").click()
    page.get_by_test_id("menu-geophysics").click()
    page.get_by_test_id("menu-geo-panel").click()
    page.get_by_test_id("geo-dataset").select_option(ortho["id"])
    expect(page.get_by_test_id("grav-htype")).to_have_value("orthometric")
    expect(page.get_by_test_id("grav-survey-type")).to_have_value("ground")
    page.get_by_test_id("grav-base-g").fill(str(base["gravity_mgal"]))
    page.get_by_test_id("grav-cf").fill(str(base["calibration_factor"]))
    page.get_by_test_id("geo-register-btn").click()
    expect(page.get_by_test_id("geo-meta")).to_contain_text("orthometric")
    page.get_by_test_id("grav-geoid").select_option("egm96")
    page.get_by_test_id("grav-reduce").click()
    for _ in range(240):
        geo = [d for d in c.get(f"/api/projects/{pid}/datasets").json() if d["kind"] == "vector" and "reduced" in d["name"]
               and (d["metadata"].get("geophysics") or {}).get("reduction", {}).get("indirect_effect")]
        if geo:
            break
        time.sleep(0.5)
    ie = geo[0]["metadata"]["geophysics"]["reduction"]["indirect_effect"]
    assert "EGM96" in ie["geoid"] and -20 < ie["n_min_m"] <= ie["n_max_m"] < 20  # south-east Brazil
    gf = c.get(f"/api/datasets/{geo[0]['id']}/features", params={"limit": 5}).json()["features"]
    for ft in gf:
        pr = ft["properties"]
        assert abs(pr["h_used_m"] - (pr["ELEV"] + pr["geoid_n_m"])) < 2e-3
        assert abs(pr["ie_faa_mgal"] + 0.3086 * pr["geoid_n_m"]) < 0.01 * abs(pr["geoid_n_m"]) + 1e-3
    page.get_by_test_id("geo-dataset").select_option(geo[0]["id"])
    expect(page.get_by_test_id("grav-indirect")).to_contain_text("EGM96")
    shot(page, "g5_gravity_geoid")
    page.get_by_test_id("tb-save").click()
    expect(page.get_by_test_id("toast-success").last).to_contain_text("saved")


def test_resistivity_ip_workflow(page: Page):
    """Phase 5c: import a resistivity/IP line (unified format), georeference it, QC, pseudosection, SimPEG inversion, model views and CSV."""
    import json as _json

    import httpx

    info = _json.loads((SAMPLES / "synthetic_ert_line.json").read_text())
    name = f"E2E ERT {int(time.time())}"
    c = httpx.Client(base_url=URL, timeout=120)
    pid = c.post("/api/projects", json={"name": name, "crs": "EPSG:31983"}).raise_for_status().json()["id"]
    page.goto(URL)
    page.locator(".project-open", has_text=name).click()
    expect(page.get_by_test_id("project-title")).to_contain_text(name)
    page.get_by_test_id("menu-geophysics").click()
    page.get_by_test_id("menu-ert-import").click()
    page.get_by_test_id("ert-file").set_input_files(str(SAMPLES / "synthetic_ert_line.ohm"))
    dlg = page.get_by_test_id("ert-import")
    expect(dlg).to_contain_text("48 electrodes")
    expect(page.get_by_test_id("ert-elev")).to_have_value("file")  # elevations present in the file
    page.get_by_test_id("ert-name").fill("ERT line (synthetic)")
    page.get_by_test_id("ert-crs").fill(info["crs"])
    page.get_by_test_id("ert-e0").fill(str(info["line_start"][0]))
    page.get_by_test_id("ert-n0").fill(str(info["line_start"][1]))
    page.get_by_test_id("ert-az").fill(str(info["azimuth_grid_deg"]))
    page.get_by_test_id("ert-import-btn").click()
    expect(page.get_by_test_id("ert-meta")).to_contain_text("48 electrodes", timeout=30000)
    expect(page.get_by_test_id("layer-tree")).to_contain_text("electrodes")
    page.get_by_test_id("ert-run-qc").click()
    expect(page.get_by_test_id("ert-qc")).to_contain_text("Flagged5")
    page.get_by_test_id("ert-pseudo-btn").click()
    svg = page.get_by_test_id("ert-svg-pseudo")
    expect(svg).to_be_visible()
    assert svg.locator("rect[stroke='#e03131']").count() == 5  # QC-flagged data outlined
    page.locator("[data-testid=ert-viewer] button[aria-label=Close]").click()
    page.get_by_test_id("ert-invert").click()
    expect(page.get_by_test_id("ert-models")).to_contain_text("inverted model", timeout=300000)
    page.locator("[data-testid^=ert-open-model-]").first.click()
    expect(page.get_by_test_id("ert-svg-model")).to_be_visible(timeout=30000)
    expect(page.get_by_test_id("ert-viewer")).to_contain_text("χ² by iteration")
    shot(page, "e1_ert_model")
    page.get_by_test_id("ert-tab-ip").click()
    expect(page.get_by_test_id("ert-svg-ip")).to_contain_text("chargeability")
    page.get_by_test_id("ert-tab-misfit").click()
    expect(page.get_by_test_id("ert-svg-misfit")).to_contain_text("χ²")
    with page.expect_download() as dl:
        page.get_by_test_id("ert-export-csv").click()
    txt = Path(dl.value.path()).read_text()
    assert "resistivity_ohm_m" in txt and "chargeability_mV_V" in txt and "easting" in txt
    page.locator("[data-testid=ert-viewer] button[aria-label=Close]").click()
    ds = c.get(f"/api/projects/{pid}/datasets").json()
    model = next(d for d in ds if d["kind"] == "ert_model")
    # a second inversion with the depth-of-investigation index (two more inversions)
    expect(page.get_by_test_id("ert-reg")).to_have_value("smooth")
    page.get_by_test_id("ert-doi").check()
    expect(page.get_by_test_id("ert-doi-factor")).to_have_value("10")
    page.get_by_test_id("ert-invert").click()
    expect(page.get_by_test_id("ert-models")).to_contain_text("DOI ≈", timeout=600000)
    page.locator("[data-testid^=ert-open-model-]").last.click()
    expect(page.get_by_test_id("ert-doi-line")).to_be_visible(timeout=30000)
    expect(page.get_by_test_id("ert-svg-model")).to_contain_text("DOI median")
    shot(page, "e1b_ert_doi")
    page.get_by_test_id("ert-tab-doi").click()
    expect(page.get_by_test_id("ert-svg-doi")).to_contain_text("Depth-of-investigation index")
    page.locator("[data-testid=ert-viewer] button[aria-label=Close]").click()
    # time-lapse: a repeat survey of the same line (SYNTHETIC infiltration, −60 % at x 150–185 m, 0–5 m deep)
    page.get_by_test_id("menu-geophysics").click()
    page.get_by_test_id("menu-ert-import").click()
    page.get_by_test_id("ert-file").set_input_files(str(SAMPLES / "synthetic_ert_line_monitor.ohm"))
    expect(page.get_by_test_id("ert-import")).to_contain_text("48 electrodes")
    page.get_by_test_id("ert-name").fill("ERT repeat (synthetic)")
    page.get_by_test_id("ert-crs").fill(info["crs"])
    page.get_by_test_id("ert-e0").fill(str(info["line_start"][0]))
    page.get_by_test_id("ert-n0").fill(str(info["line_start"][1]))
    page.get_by_test_id("ert-az").fill(str(info["azimuth_grid_deg"]))
    page.get_by_test_id("ert-import-btn").click()
    expect(page.get_by_test_id("ert-dataset")).to_contain_text("ERT repeat (synthetic)", timeout=30000)
    page.get_by_test_id("ert-dataset").select_option(label="ERT repeat (synthetic)")
    page.get_by_test_id("ert-run-qc").click()
    expect(page.get_by_test_id("ert-qc")).to_contain_text("Flagged")
    page.get_by_test_id("ert-dataset").select_option(label="ERT line (synthetic)")
    page.get_by_test_id("ert-tl-monitor").select_option(label="ERT repeat (synthetic)")
    expect(page.get_by_test_id("ert-tl-repeat")).to_have_value("1")
    page.get_by_test_id("ert-tl-run").click()
    expect(page.get_by_test_id("ert-models")).to_contain_text("time-lapse (difference)", timeout=600000)
    page.locator("[data-testid^=ert-open-model-]").last.click()
    expect(page.get_by_test_id("ert-svg-change")).to_contain_text("difference inversion", timeout=30000)
    shot(page, "e1c_ert_timelapse")
    page.locator("[data-testid=ert-viewer] button[aria-label=Close]").click()
    assert model["metadata"]["ert_model"]["settings"]["final_chi2"] < 2
    lin = c.get(f"/api/datasets/{model['id']}/lineage").json()
    assert {"import.ert", "ert.qc", "resistivity.invert"} & {r["operation"] for r in lin["runs"]} >= {"resistivity.invert"}
    page.get_by_test_id("tb-save").click()
    expect(page.get_by_test_id("toast-success").last).to_contain_text("saved")


def test_resistivity_3d_workflow(page: Page):
    """3-D inversion of four SYNTHETIC parallel lines (lens + dyke), plan slice and section views, VTK export."""
    import json as _json

    import httpx

    info = _json.loads((SAMPLES / "synthetic_ert3d.json").read_text())
    name = f"E2E ERT3D {int(time.time())}"
    c = httpx.Client(base_url=URL, timeout=120)
    pid = c.post("/api/projects", json={"name": name, "crs": "EPSG:31983"}).raise_for_status().json()["id"]
    for ln in info["lines"]:
        f = SAMPLES / ln["file"]
        up = c.post("/api/uploads", files=[("files", (f.name, f.read_bytes()))]).raise_for_status().json()
        ds = c.post(f"/api/projects/{pid}/ert/import", params={"upload_id": up["upload_id"]}, json={
            "name": ln["file"].replace(".ohm", ""), "path": up["items"][0]["path"], "format": "unified", "crs": info["crs"],
            "line_start": ln["line_start"], "azimuth": ln["azimuth_grid_deg"], "elevation": "file"}).raise_for_status().json()
        c.post(f"/api/datasets/{ds['id']}/ert/qc", json={}).raise_for_status()
    page.goto(URL)
    page.locator(".project-open", has_text=name).click()
    expect(page.get_by_test_id("project-title")).to_contain_text(name)
    page.get_by_test_id("menu-geophysics").click()
    page.get_by_test_id("menu-ert-panel").click()
    for k in range(1, 5):
        page.get_by_test_id(f"ert3d-line-synthetic_ert3d_line{k}").check()
    expect(page.get_by_test_id("ert3d-run")).to_contain_text("4 lines")
    page.get_by_test_id("ert3d-run").click()
    expect(page.get_by_test_id("ert3d-models")).to_contain_text("3-D model", timeout=900000)
    page.locator("[data-testid^=ert3d-open-]").first.click()
    expect(page.get_by_test_id("ert3d-svg-plan")).to_contain_text("Plan slice", timeout=30000)
    shot(page, "e1d_ert3d_plan")
    page.get_by_test_id("ert3d-tab-section").click()
    page.get_by_test_id("ert3d-line").select_option(index=1)
    expect(page.get_by_test_id("ert3d-svg-section")).to_contain_text("synthetic_ert3d_line2")
    shot(page, "e1e_ert3d_section")
    with page.expect_download() as dl:
        page.get_by_test_id("ert3d-export-vti").click()
    assert dl.value.suggested_filename.endswith(".vti")
    page.locator("[data-testid=ert3d-viewer] button[aria-label=Close]").click()


def test_radiometrics_workflow(page: Page):
    """Phase 5d: register a K/eU/eTh survey, per-channel QC and gridding, dose rate/ratios and a ternary K–eTh–eU image."""
    import httpx

    name = f"E2E radiometrics {int(time.time())}"
    c = httpx.Client(base_url=URL, timeout=120)
    pid = c.post("/api/projects", json={"name": name, "crs": "EPSG:31983"}).raise_for_status().json()["id"]
    f = SAMPLES / "synthetic_radiometrics_utm23s.csv"
    u = c.post("/api/uploads", files=[("files", (f.name, f.read_bytes()))]).raise_for_status().json()
    c.post(f"/api/projects/{pid}/datasets/import", params={"upload_id": u["upload_id"]},
           json={"path": u["items"][0]["path"], "x_field": "X", "y_field": "Y", "assign_crs": "EPSG:31983", "name": "Gamma-ray (synthetic)"}).raise_for_status()

    page.goto(URL)
    page.locator(".project-open", has_text=name).click()
    expect(page.get_by_test_id("project-title")).to_contain_text(name)
    page.get_by_test_id("menu-geophysics").click()
    page.get_by_test_id("menu-geo-panel").click()
    expect(page.get_by_test_id("geo-method")).to_have_value("radiometrics")  # K/eU/eTh columns recognised, shown for confirmation
    expect(page.get_by_test_id("rad-k")).to_have_value("K_PCT")
    expect(page.get_by_test_id("rad-u")).to_have_value("EU_PPM")
    expect(page.get_by_test_id("rad-th")).to_have_value("ETH_PPM")
    page.get_by_test_id("geo-spacing").fill("100")
    page.get_by_test_id("geo-register-btn").click()
    expect(page.get_by_test_id("geo-meta")).to_be_visible(timeout=15000)

    page.get_by_test_id("geo-qc-channel").select_option("EU_PPM")
    page.get_by_test_id("geo-run-qc").click()
    expect(page.get_by_test_id("geo-qc")).to_be_visible(timeout=30000)

    for ch in ("K_PCT", "ETH_PPM", "EU_PPM"):
        page.get_by_test_id("geo-grid-channel").select_option(ch)
        page.get_by_test_id("geo-grid").click()
        expect(page.get_by_test_id("layer-tree")).to_contain_text(f"{ch} grid", timeout=60000)
    expect(page.get_by_test_id("rad-tk")).not_to_have_value("", timeout=15000)  # grids matched to channels
    expect(page.get_by_test_id("rad-tth")).not_to_have_value("")
    expect(page.get_by_test_id("rad-tu")).not_to_have_value("")
    page.get_by_test_id("rad-ternary").click()
    expect(page.get_by_test_id("layer-tree")).to_contain_text("Ternary K–eTh–eU", timeout=60000)
    page.get_by_test_id("rad-derived").click()
    expect(page.get_by_test_id("layer-tree")).to_contain_text("dose rate and ratios", timeout=60000)
    shot(page, "r1_ternary")

    ds = c.get(f"/api/projects/{pid}/datasets").json()
    grids = {d["metadata"]["geophysics"]["channel"]: d for d in ds if d["kind"] == "raster" and (d["metadata"].get("geophysics") or {}).get("channel")}
    assert grids["K_PCT"]["metadata"]["geophysics"]["units"] == "%" and grids["EU_PPM"]["metadata"]["geophysics"]["units"] == "ppm"
    tern = next(d for d in ds if "ternary" in d["name"].lower())
    assert tern["metadata"]["count"] == 4 and {"red_K", "blue_eU"} <= set(tern["metadata"]["ternary"])
    derived = next(d for d in ds if d["kind"] == "vector" and "dose" in d["name"].lower())
    props = c.get(f"/api/datasets/{derived['id']}/features", params={"limit": 5}).json()["features"][0]["properties"]
    k, u_, th = props["K_PCT"], props["EU_PPM"], props["ETH_PPM"]
    assert abs(props["dose_ngy_h"] - (13.078 * k + 5.675 * u_ + 2.494 * th)) < 0.01  # IAEA (2003) coefficients
    page.get_by_test_id("tb-save").click()
    expect(page.get_by_test_id("toast-success").last).to_contain_text("saved")


def test_seismic_workflow(page: Page):
    """Phase 5e: import a SEG-Y line (CDP X/Y with scalar), display with band-pass/AGC, spectrum, headers, filter to a new SEG-Y."""
    import httpx

    name = f"E2E seismic {int(time.time())}"
    c = httpx.Client(base_url=URL, timeout=120)
    pid = c.post("/api/projects", json={"name": name, "crs": "EPSG:31983"}).raise_for_status().json()["id"]
    page.goto(URL)
    page.locator(".project-open", has_text=name).click()
    expect(page.get_by_test_id("project-title")).to_contain_text(name)
    page.get_by_test_id("menu-geophysics").click()
    page.get_by_test_id("menu-seis-import").click()
    page.get_by_test_id("seis-file").set_input_files(str(SAMPLES / "synthetic_seismic_line_utm23s.sgy"))
    expect(page.get_by_test_id("seis-inspect")).to_contain_text("409 traces", timeout=30000)
    expect(page.get_by_test_id("seis-coords")).to_have_value("cdp")
    page.get_by_test_id("seis-name").fill("Seismic line A (synthetic)")
    page.get_by_test_id("seis-crs").fill("EPSG:31983")
    page.get_by_test_id("seis-import-btn").click()
    expect(page.get_by_test_id("seis-summary")).to_contain_text("409 traces × 751 samples", timeout=30000)
    expect(page.get_by_test_id("layer-tree")).to_contain_text("Seismic line A")

    page.get_by_test_id("seis-open-view").click()
    expect(page.get_by_test_id("seis-image")).to_be_attached(timeout=30000)
    expect(page.get_by_test_id("seis-svg")).to_contain_text("SYNTHETIC DATA")
    page.get_by_test_id("seis-d-low").fill("8")
    page.get_by_test_id("seis-d-high").fill("60")
    page.get_by_test_id("seis-d-agc").fill("250")
    page.get_by_test_id("seis-apply").click()
    expect(page.get_by_test_id("seis-svg")).to_contain_text("band-pass 8–60 Hz · AGC 250 ms")
    shot(page, "s1_seismic_section")
    page.get_by_test_id("seis-tab-spectrum").click()
    expect(page.get_by_test_id("seis-spectrum")).to_contain_text("with display filter", timeout=30000)
    page.get_by_test_id("seis-tab-header").click()
    expect(page.get_by_test_id("seis-headers")).to_contain_text("-100")  # coordinate scalar reported, not hidden
    page.locator("[data-testid=seis-viewer] button[aria-label=Close]").click()

    page.get_by_test_id("seis-f-agc").fill("250")
    page.get_by_test_id("seis-filter").click()
    expect(page.get_by_test_id("seis-dataset").locator("option")).to_have_count(2, timeout=60000)
    ds = c.get(f"/api/projects/{pid}/datasets").json()
    lines = [d for d in ds if d["kind"] == "seismic"]
    out = next(d for d in lines if d["metadata"]["seismic"]["processing"])
    p = out["metadata"]["seismic"]["processing"][-1]["parameters"]
    assert p["low"] == 8 and p["high"] == 60 and p["agc_ms"] == 250
    with page.expect_download() as dl:
        page.get_by_test_id("seis-download").click()
    assert Path(dl.value.path()).stat().st_size > 409 * 240
    page.get_by_test_id("tb-save").click()
    expect(page.get_by_test_id("toast-success").last).to_contain_text("saved")


def test_electromagnetics_workflow(page: Page):
    """Phase 5f: FDEM (EM34-style HCP) and central-loop TDEM: registration from a system description, apparent
    conductivity/resistivity, profiles and soundings, log-space gridding."""
    import json as _json

    import httpx

    name = f"E2E EM {int(time.time())}"
    c = httpx.Client(base_url=URL, timeout=120)
    pid = c.post("/api/projects", json={"name": name, "crs": "EPSG:31983"}).raise_for_status().json()["id"]
    for f, body in ((SAMPLES / "synthetic_fdem_ground_utm23s.csv", {"name": "FDEM ground (synthetic)"}),
                    (SAMPLES / "synthetic_tdem_soundings_utm23s.csv", {"name": "TDEM soundings (synthetic)"})):
        u = c.post("/api/uploads", files=[("files", (f.name, f.read_bytes()))]).raise_for_status().json()
        c.post(f"/api/projects/{pid}/datasets/import", params={"upload_id": u["upload_id"]},
               json={"path": u["items"][0]["path"], "x_field": "X", "y_field": "Y", "assign_crs": "EPSG:31983", **body}).raise_for_status()
    ds = {d["name"]: d for d in c.get(f"/api/projects/{pid}/datasets").json()}

    page.goto(URL)
    page.locator(".project-open", has_text=name).click()
    expect(page.get_by_test_id("project-title")).to_contain_text(name)
    page.get_by_test_id("menu-geophysics").click()
    page.get_by_test_id("menu-geo-panel").click()
    # FDEM: detected as EM, frequencies unknown until the system description is loaded
    page.get_by_test_id("geo-dataset").select_option(ds["FDEM ground (synthetic)"]["id"])
    expect(page.get_by_test_id("geo-method")).to_have_value("electromagnetics")
    expect(page.get_by_test_id("em-system")).to_have_value("fdem")
    expect(page.get_by_test_id("em-s-2")).to_have_value("40")
    expect(page.get_by_test_id("em-f-0")).to_have_value("")
    page.get_by_test_id("em-json").set_input_files(str(SAMPLES / "synthetic_fdem_system.json"))
    expect(page.get_by_test_id("em-f-0")).to_have_value("6400")
    page.get_by_test_id("geo-register-btn").click()
    expect(page.get_by_test_id("geo-meta")).to_contain_text("HCP 6400 Hz 10 m", timeout=15000)
    page.get_by_test_id("em-sigma-hs").click()
    expect(page.get_by_test_id("layer-tree")).to_contain_text("σa (half-space)", timeout=120000)
    page.get_by_test_id("em-sigma-lin").click()
    expect(page.get_by_test_id("layer-tree")).to_contain_text("σa (LIN)", timeout=120000)
    dd = {d["name"]: d for d in c.get(f"/api/projects/{pid}/datasets").json()}
    hs = dd["FDEM ground (synthetic) — σa (half-space)"]
    page.get_by_test_id("geo-dataset").select_option(hs["id"])
    expect(page.get_by_test_id("em-derived")).to_contain_text("exact HCP/VCP half-space")
    expect(page.get_by_test_id("geo-grid-log")).to_be_checked()
    page.get_by_test_id("geo-grid").click()
    expect(page.get_by_test_id("layer-tree")).to_contain_text("sa_hcp_6400hz_10m grid", timeout=60000)
    page.get_by_test_id("em-open-view").click()
    expect(page.get_by_test_id("em-sounding")).to_be_visible(timeout=30000)
    expect(page.get_by_test_id("em-svg")).to_contain_text("σa (mS/m)")
    shot(page, "m1_fdem_profile")
    page.locator("[data-testid=em-viewer] button[aria-label=Close]").click()
    # truth check on the derived layer (synthetic model)
    import pandas as pd

    truth = pd.read_csv(SAMPLES / "synthetic_fdem_truth.csv").set_index("STATION")
    feats = c.get(f"/api/datasets/{hs['id']}/features", params={"limit": 2000}).json()["features"]
    df = pd.DataFrame([f["properties"] for f in feats]).set_index("STATION")
    assert (df.sa_hcp_6400hz_10m / truth.loc[df.index, "sigma_true_mS_m"]).median() == pytest.approx(1, abs=0.01)

    # TDEM
    page.get_by_test_id("geo-dataset").select_option(ds["TDEM soundings (synthetic)"]["id"])
    expect(page.get_by_test_id("em-system")).to_have_value("tdem")
    page.get_by_test_id("em-json").set_input_files(str(SAMPLES / "synthetic_tdem_system.json"))
    expect(page.get_by_test_id("em-tunits")).to_have_value("pV/(A·m⁴)")
    expect(page.get_by_test_id("em-side")).to_have_value("50")
    page.get_by_test_id("em-ramp").fill("0")
    page.get_by_test_id("geo-register-btn").click()
    expect(page.get_by_test_id("geo-meta")).to_contain_text("20 gates", timeout=15000)
    page.get_by_test_id("em-rho-hs").click()
    expect(page.get_by_test_id("layer-tree")).to_contain_text("ρa (half-space)", timeout=120000)
    dd = {d["name"]: d for d in c.get(f"/api/projects/{pid}/datasets").json()}
    rho = dd["TDEM soundings (synthetic) — ρa (half-space)"]
    assert rho["metadata"]["geophysics"]["derived"]["loop_radius_m"] == pytest.approx(50 / 1.7724538509, rel=1e-6)
    page.get_by_test_id("geo-dataset").select_option(rho["id"])
    page.get_by_test_id("em-open-view").click()
    expect(page.get_by_test_id("em-sounding")).to_contain_text("Station T01", timeout=30000)
    expect(page.get_by_test_id("em-svg")).to_contain_text("ρa (Ω·m)")
    page.get_by_test_id("em-profile-hit").click(position={"x": 400, "y": 100})
    expect(page.get_by_test_id("em-sounding")).not_to_contain_text("Station T01 ")
    shot(page, "m2_tdem_soundings")
    page.locator("[data-testid=em-viewer] button[aria-label=Close]").click()
    # 1-D inversion of the 25 soundings (layered earth), shown as a section
    page.get_by_test_id("geo-dataset").select_option(ds["TDEM soundings (synthetic)"]["id"])
    expect(page.get_by_test_id("em1d-stride")).to_have_value("1")
    page.get_by_test_id("em1d-run").click()
    expect(page.get_by_test_id("em1d-models")).to_contain_text("25/25 soundings", timeout=300000)
    page.locator("[data-testid^=em1d-open-]").first.click()
    expect(page.get_by_test_id("em1d-svg")).to_contain_text("TDEM 1-D models", timeout=30000)
    page.get_by_test_id("em1d-depth").fill("120")
    shot(page, "m3_tdem_1d_models")
    page.locator("[data-testid=em1d-viewer] button[aria-label=Close]").click()
    # the same soundings inverted together with lateral constraints (LCI)
    page.get_by_test_id("em1d-mode").select_option("lci")
    expect(page.get_by_test_id("em1d-lateral")).to_have_value("1")
    page.get_by_test_id("em1d-run").click()
    expect(page.get_by_test_id("em1d-models")).to_contain_text("LCI, 1 segment(s)", timeout=300000)
    page.locator("[data-testid^=em1d-open-]").last.click()
    expect(page.get_by_test_id("em1d-svg")).to_contain_text("line inverted with lateral constraints (LCI)", timeout=30000)
    expect(page.get_by_test_id("em1d-svg")).to_contain_text("laterally constrained (weight 1, 1 segment(s);")
    page.get_by_test_id("em1d-depth").fill("120")
    shot(page, "m3_tdem_lci_models")
    page.locator("[data-testid=em1d-viewer] button[aria-label=Close]").click()
    page.get_by_test_id("tb-save").click()
    expect(page.get_by_test_id("toast-success").last).to_contain_text("saved")


def test_airborne_em_workflow(page: Page):
    """Airborne TDEM: registration of the system geometry (polygonal loop at a height, offset receiver) and a
    piecewise-linear waveform from a system description, form validation, and the 1-D inversion with that geometry."""
    import httpx

    name = f"E2E AEM {int(time.time())}"
    c = httpx.Client(base_url=URL, timeout=120)
    pid = c.post("/api/projects", json={"name": name, "crs": "EPSG:31983"}).raise_for_status().json()["id"]
    f = SAMPLES / "synthetic_aem_line_utm23s.csv"
    u = c.post("/api/uploads", files=[("files", (f.name, f.read_bytes()))]).raise_for_status().json()
    dsid = c.post(f"/api/projects/{pid}/datasets/import", params={"upload_id": u["upload_id"]},
                  json={"path": u["items"][0]["path"], "x_field": "X", "y_field": "Y", "assign_crs": "EPSG:31983",
                        "name": "AEM line (synthetic)"}).raise_for_status().json()["id"]
    page.goto(URL)
    page.locator(".project-open", has_text=name).click()
    expect(page.get_by_test_id("project-title")).to_contain_text(name)
    page.get_by_test_id("menu-geophysics").click()
    page.get_by_test_id("menu-geo-panel").click()
    page.get_by_test_id("geo-dataset").select_option(dsid)
    page.get_by_test_id("geo-method").select_option("electromagnetics")
    page.get_by_test_id("em-system").select_option("tdem")
    page.get_by_test_id("em-json").set_input_files(str(SAMPLES / "synthetic_aem_system.json"))
    expect(page.get_by_test_id("em-config")).to_have_value("airborne")
    geo = page.get_by_test_id("em-geometry")
    expect(geo).to_contain_text("8 vertices, 357 m²")
    expect(geo).to_contain_text("5 points, 4 ms long, turn-off 40 µs")
    expect(page.get_by_test_id("em-rx-x")).to_have_value("-15")
    expect(page.get_by_test_id("em-rx-z")).to_have_value("2")
    # a waveform that does not end at (0, 0) is refused in the form and the previous one is kept
    page.get_by_test_id("em-waveform").fill("-4000, 0\n-40, 1\n-10, 0")
    page.get_by_test_id("em-rx-y").click()
    expect(page.get_by_test_id("toast-warning").last).to_contain_text("0 µs with zero current")
    expect(geo).to_contain_text("5 points, 4 ms long")
    page.get_by_test_id("geo-channel").select_option("Z08")
    page.get_by_test_id("geo-register-btn").click()
    expect(page.get_by_test_id("geo-meta")).to_contain_text("22 gates", timeout=15000)
    expect(page.get_by_test_id("geo-meta")).to_contain_text("airborne")
    em_ = c.get(f"/api/datasets/{dsid}").json()["metadata"]["geophysics"]["em"]
    assert em_["height_field"] == "TX_ALT" and em_["rx_offset_m"] == [-15, 0, 2] and len(em_["tx_loop_vertices_m"]) == 8
    assert em_["waveform"][-1] == {"time_s": 0, "current": 0} and em_["waveform"][2]["time_s"] == pytest.approx(-4e-5)
    page.get_by_test_id("em1d-stride").fill("10")
    page.get_by_test_id("em1d-floor").fill("0.001")  # the noise floor of the sample data
    page.get_by_test_id("em1d-run").click()
    expect(page.get_by_test_id("em1d-models")).to_contain_text("5/5 soundings", timeout=400000)
    mods = [d for d in c.get(f"/api/projects/{pid}/datasets").json() if d["kind"] == "em_model"]
    assert mods[0]["metadata"]["em_model"]["errors"]["floor"] == pytest.approx(0.001)
    assert mods[0]["metadata"]["em_model"]["chi2"]["n_over_2"] == 0
    page.locator("[data-testid^=em1d-open-]").first.click()
    expect(page.get_by_test_id("em1d-svg")).to_contain_text("TDEM 1-D models", timeout=30000)
    expect(page.get_by_test_id("em1d-system")).to_contain_text("8-vertex loop, 357.0 m²")
    expect(page.get_by_test_id("em1d-system")).to_contain_text("Rx offset -15, 0, 2 m")
    expect(page.get_by_test_id("em1d-system")).to_contain_text("heights field TX_ALT")
    page.get_by_test_id("em1d-depth").fill("200")
    shot(page, "m4_aem_1d_models")
    page.locator("[data-testid=em1d-viewer] button[aria-label=Close]").click()


def test_airborne_fdem_susceptibility(page: Page):
    """Airborne FDEM (generic helicopter bird) registered from its system description; the 1-D inversion with one
    uniform susceptibility per sounding and its profile strip above the section."""
    import httpx

    name = f"E2E HEM {int(time.time())}"
    c = httpx.Client(base_url=URL, timeout=120)
    pid = c.post("/api/projects", json={"name": name, "crs": "EPSG:31983"}).raise_for_status().json()["id"]
    f = SAMPLES / "synthetic_hem_line_utm23s.csv"
    u = c.post("/api/uploads", files=[("files", (f.name, f.read_bytes()))]).raise_for_status().json()
    dsid = c.post(f"/api/projects/{pid}/datasets/import", params={"upload_id": u["upload_id"]},
                  json={"path": u["items"][0]["path"], "x_field": "X", "y_field": "Y", "assign_crs": "EPSG:31983",
                        "name": "HEM line (synthetic)"}).raise_for_status().json()["id"]
    hs = json.loads((SAMPLES / "synthetic_hem_system.json").read_text())
    c.put(f"/api/datasets/{dsid}/geophysics", json={
        "method": "electromagnetics", "channel": "Q8200", "channel_kind": "em_response", "units": "ppm", "line_field": "LINE", "order_field": "DIST_M",
        "data_status": "corrected", "survey": {"platform": "airborne"},
        "em": {"system": "fdem", "height_field": hs["height_field"], "station_field": "FID",
               "fdem_channels": [ch | {"coil": "HCP", "units": "ppm"} for ch in hs["channels"]]}}).raise_for_status()
    page.goto(URL)
    page.locator(".project-open", has_text=name).click()
    expect(page.get_by_test_id("project-title")).to_contain_text(name)
    page.get_by_test_id("menu-geophysics").click()
    page.get_by_test_id("menu-geo-panel").click()
    page.get_by_test_id("geo-dataset").select_option(dsid)
    page.get_by_test_id("em1d-chi-mode").select_option("inv")
    expect(page.get_by_test_id("em1d-chi")).to_have_count(0)  # no fixed value while it is inverted
    page.get_by_test_id("em1d-stride").fill("10")
    page.get_by_test_id("em1d-rel").fill("2")
    page.get_by_test_id("em1d-floor").fill("5")  # the noise of the sample data: 2 % + 5 ppm
    page.get_by_test_id("em1d-run").click()
    expect(page.get_by_test_id("em1d-models")).to_contain_text("11/11 soundings", timeout=400000)
    expect(page.get_by_test_id("em1d-models")).to_contain_text("susceptibility inverted")
    mods = [d for d in c.get(f"/api/projects/{pid}/datasets").json() if d["kind"] == "em_model"]
    assert mods[0]["metadata"]["em_model"]["susceptibility_SI"]["max"] > 0.02
    page.locator("[data-testid^=em1d-open-]").first.click()
    expect(page.get_by_test_id("em1d-svg")).to_contain_text("FDEM 1-D models", timeout=30000)
    expect(page.get_by_test_id("em1d-chi-strip")).to_contain_text("uniform (apparent) susceptibility per sounding")
    expect(page.locator("[data-testid=em1d-chi-strip] circle")).to_have_count(11)
    shot(page, "m4_hem_susceptibility")
    page.locator("[data-testid=em1d-viewer] button[aria-label=Close]").click()


def test_gamma_spectral_processing(page: Page):
    """256-channel gamma-ray spectra → system file → NASVD + IAEA corrections → K/eU/eTh survey; the spectra viewer."""
    import httpx

    name = f"E2E gamma {int(time.time())}"
    c = httpx.Client(base_url=URL, timeout=120)
    pid = c.post("/api/projects", json={"name": name, "crs": "EPSG:31983"}).raise_for_status().json()["id"]
    f = SAMPLES / "synthetic_gamma_spectra_utm23s.csv"
    u = c.post("/api/uploads", files=[("files", (f.name, f.read_bytes()))]).raise_for_status().json()
    c.post(f"/api/projects/{pid}/datasets/import", params={"upload_id": u["upload_id"]},
           json={"path": u["items"][0]["path"], "x_field": "X", "y_field": "Y", "assign_crs": "EPSG:31983", "name": "Gamma spectra (synthetic)"}).raise_for_status()
    page.goto(URL)
    page.locator(".project-open", has_text=name).click()
    expect(page.get_by_test_id("project-title")).to_contain_text(name)
    page.get_by_test_id("menu-geophysics").click()
    page.get_by_test_id("menu-gamma").click()
    expect(page.get_by_test_id("gamma-prefix")).to_contain_text("CH0 … CH255 (256 channels)")
    expect(page.get_by_test_id("gamma-run")).to_be_disabled()  # no system file yet
    page.get_by_test_id("gamma-system-file").set_input_files(str(SAMPLES / "synthetic_gamma_system.json"))
    expect(page.get_by_test_id("gamma-system-name")).to_have_text("synthetic_gamma_system.json")
    expect(page.get_by_test_id("gamma-calibration")).to_contain_text("cps/ppm")
    expect(page.get_by_test_id("gamma-height")).to_have_value("RADALT_M")  # fields taken from the system file
    expect(page.get_by_test_id("gamma-cosmic")).to_have_value("COSMIC")
    page.get_by_test_id("gamma-nasvd").fill("4")
    page.get_by_test_id("gamma-run").click()
    expect(page.get_by_test_id("gamma-outputs")).to_contain_text("744/744 spectra · NASVD 4", timeout=180000)
    page.locator("[data-testid^=gamma-open-]").first.click()
    expect(page.get_by_test_id("gamma-viewer")).to_contain_text("256 channels")
    expect(page.get_by_test_id("gamma-scree")).to_contain_text("kept: 4")
    expect(page.get_by_test_id("gamma-mean")).to_contain_text("after NASVD (4)")
    expect(page.get_by_test_id("gamma-chain")).to_contain_text("stripping at STP height")
    first = page.get_by_test_id("gamma-sample-label").inner_text()
    page.get_by_test_id("gamma-sample").fill("10")
    expect(page.get_by_test_id("gamma-sample-label")).not_to_have_text(first)
    shot(page, "m4_gamma_spectra")
    page.locator("[data-testid=gamma-viewer] button[aria-label=Close]").click()
    # the output is a radiometric survey (K %, eU ppm, eTh ppm)
    out = [d for d in c.get(f"/api/projects/{pid}/datasets").json() if d["metadata"].get("gamma_spectral")][0]
    assert out["metadata"]["geophysics"]["radiometrics"]["k_units"] == "%"


def test_seismic_horizon_picking(page: Page):
    """Horizon on the synthetic line: seeds by click on either side of the fault, best-first tracking, erase a range,
    retrack, export as points (two-way time)."""
    import httpx
    import pandas as pd

    truth = pd.read_csv(SAMPLES / "synthetic_seismic_horizons_truth.csv", comment="#")
    name = f"E2E horizons {int(time.time())}"
    c = httpx.Client(base_url=URL, timeout=120)
    pid = c.post("/api/projects", json={"name": name, "crs": "EPSG:31983"}).raise_for_status().json()["id"]
    page.goto(URL)
    page.locator(".project-open", has_text=name).click()
    expect(page.get_by_test_id("project-title")).to_contain_text(name)
    page.get_by_test_id("menu-geophysics").click()
    page.get_by_test_id("menu-seis-import").click()
    page.get_by_test_id("seis-file").set_input_files(str(SAMPLES / "synthetic_seismic_line_utm23s.sgy"))
    expect(page.get_by_test_id("seis-inspect")).to_contain_text("409 traces", timeout=30000)
    page.get_by_test_id("seis-crs").fill("EPSG:31983")
    page.get_by_test_id("seis-import-btn").click()
    expect(page.get_by_test_id("seis-summary")).to_contain_text("409 traces", timeout=30000)
    page.get_by_test_id("seis-open-view").click()
    expect(page.get_by_test_id("seis-image")).to_be_attached(timeout=30000)
    page.get_by_test_id("hz-new").click()
    page.get_by_test_id("hz-new-name").fill("R3 top")
    page.get_by_test_id("hz-new-event").select_option("peak")
    page.get_by_test_id("hz-create").click()
    expect(page.get_by_test_id("hz-select")).to_contain_text("R3 top (peak, 0 picks)")

    def click_at(trace: int, t_ms: float):  # viewBox coordinates → screen, as the viewer draws them
        xy = page.evaluate("""([tr, t]) => { const s = document.querySelector('[data-testid=seis-svg]'); const ML = 70, W = 1180 - 70 - 30, top = 64, H = 560;
            const p = new DOMPoint(ML + tr / 408 * W, top + t / 1500 * H).matrixTransform(s.getScreenCTM()); return [p.x, p.y]; }""", [trace, t_ms])
        page.mouse.click(xy[0], xy[1])

    click_at(20, float(truth.R3_TWT_MS[20]) + 4)  # seeds a little off the peak: snapped
    click_at(380, float(truth.R3_TWT_MS[380]) - 4)
    expect(page.get_by_test_id("hz-track")).to_contain_text("Track (2 new seeds)")
    page.get_by_test_id("hz-track").click()
    expect(page.get_by_test_id("hz-status")).to_contain_text("409/409 traces · 2 seeds · 0 manual", timeout=60000)
    h = c.get(f"/api/datasets/{c.get(f'/api/projects/{pid}/datasets').json()[0]['id']}/seismic/horizons").json()
    if not h:
        h = [x for d in c.get(f"/api/projects/{pid}/datasets").json() if d["kind"] == "seismic" for x in c.get(f"/api/datasets/{d['id']}/seismic/horizons").json()]
    t = pd.Series(h[0]["picks"]["t_ms"], index=h[0]["picks"]["trace"])
    err = (t - truth.set_index("TRACE").R3_TWT_MS).abs().drop([234, 235, 236, 237])
    assert err.max() < 6, err.max()
    # erase a range of auto picks, then retrack fills it again
    page.get_by_test_id("hz-mode-erase").click()
    click_at(100, 800)
    click_at(150, 800)
    expect(page.get_by_test_id("hz-status")).to_contain_text("358/409 traces", timeout=30000)
    expect(page.get_by_test_id("hz-status")).to_contain_text("1 gap")
    shot(page, "s2_seismic_horizon_gap")
    page.get_by_test_id("hz-retrack").click()
    expect(page.get_by_test_id("hz-status")).to_contain_text("409/409 traces", timeout=60000)
    expect(page.get_by_test_id("hz-legend")).to_have_text("1 horizon (interpreted) · ◆ seed  □ manual")
    expect(page.get_by_test_id("seis-horizons")).to_contain_text("R3 top")
    shot(page, "s2_seismic_horizon")
    page.get_by_test_id("hz-export").click()
    for _ in range(60):
        pts = [d for d in c.get(f"/api/projects/{pid}/datasets").json() if d["metadata"].get("seismic_horizon")]
        if pts:
            break
        time.sleep(1)
    assert pts and pts[0]["data_status"] == "interpreted" and pts[0]["feature_count"] == 409
    # to depth with the synthetic checkshot of well SYN-S1, from the toolbox opened on this line
    cs = pd.read_csv(SAMPLES / "synthetic_seismic_checkshot_syn_s1.csv", comment="#")
    page.get_by_test_id("hz-depth").click()
    expect(page.get_by_test_id("param-table")).to_be_visible(timeout=10000)
    page.get_by_test_id("param-table").fill(", ".join(f"{t}:{z}" for t, z in zip(cs.TWT_MS, cs.DEPTH_M)))
    expect(page.get_by_test_id("run-op")).to_be_enabled(timeout=10000)
    page.get_by_test_id("run-op").click()
    for _ in range(90):
        dep = [d for d in c.get(f"/api/projects/{pid}/datasets").json() if d["metadata"].get("time_depth")]
        if dep:
            break
        time.sleep(1)
    assert dep and dep[0]["feature_count"] == 409 and dep[0]["metadata"]["time_depth"]["model"] == "table"
    shot(page, "s2_seismic_horizon_depth")


def test_geomodel_workflow(page: Page):
    """Phase 6: build a 3-D model in the UI from mapped contacts and structural data, check constraints, compute (GemPy),
    view it in 3-D (surfaces, slice, legend) and get the modelled geological map as a layer."""
    import httpx

    name = f"E2E 3D model {int(time.time())}"
    c = httpx.Client(base_url=URL, timeout=120)
    pid = c.post("/api/projects", json={"name": name, "crs": "EPSG:31983"}).raise_for_status().json()["id"]
    gpkg = SAMPLES / "synthetic_geology_utm23s.gpkg"
    for f, body in ((SAMPLES / "synthetic_dem_utm23s.tif", {"name": "DEM 25 m (synthetic)"}),
                    (gpkg, {"layer": "geological_units", "name": "Geological units (synthetic)"}),
                    (gpkg, {"layer": "structural_measurements", "name": "Structures (synthetic)"})):
        u = c.post("/api/uploads", files=[("files", (f.name, f.read_bytes()))]).raise_for_status().json()
        c.post(f"/api/projects/{pid}/datasets/import", params={"upload_id": u["upload_id"]}, json={"path": u["items"][0]["path"], **body}).raise_for_status()
    ds = {d["name"]: d for d in c.get(f"/api/projects/{pid}/datasets").json()}

    page.goto(URL)
    page.locator(".project-open", has_text=name).click()
    expect(page.get_by_test_id("project-title")).to_contain_text(name)
    page.get_by_test_id("menu-geology").click()
    page.get_by_test_id("menu-gm-builder").click()
    expect(page.get_by_test_id("gm-ext-4")).to_have_value("-240", timeout=15000)  # z range from the DEM statistics
    page.get_by_test_id("gm-name").fill("Model A (synthetic)")
    for i, v in enumerate(("32", "24", "20")):
        page.get_by_test_id(f"gm-res-{i}").fill(v)
    page.get_by_test_id("gm-series-name-0").fill("Metamorphic pile")
    page.get_by_test_id("gm-series-units-0").fill("Pmv, Pms")
    page.get_by_test_id("gm-basement").fill("Pmq")
    page.get_by_test_id("gm-add-map_units").click()
    page.get_by_test_id("gm-src-0-ds").select_option(ds["Geological units (synthetic)"]["id"])
    page.get_by_test_id("gm-src-0-field").select_option("unit_code")
    page.get_by_test_id("gm-src-0-colours").click()
    page.get_by_test_id("gm-add-orientations").click()
    page.get_by_test_id("gm-src-1-ds").select_option(ds["Structures (synthetic)"]["id"])
    page.get_by_test_id("gm-src-1-unit").select_option("Pms")
    page.get_by_test_id("gm-src-1-az").select_option("dip_direction")
    page.get_by_test_id("gm-src-1-dip").select_option("dip")
    page.get_by_test_id("gm-src-1-ff").select_option("structure_type")
    page.get_by_test_id("gm-src-1-fv").fill("foliation, bedding")
    expect(page.get_by_test_id("gm-run")).to_be_disabled()  # constraints must be checked first
    page.get_by_test_id("gm-preview").click()
    res = page.get_by_test_id("gm-preview-result")
    expect(res).to_contain_text("sufficient", timeout=60000)
    expect(res).to_contain_text("Ng")  # granite not in the pile: stated
    shot(page, "d1_model_builder")
    page.get_by_test_id("gm-run").click()
    expect(page.get_by_test_id("layer-tree")).to_contain_text("geological map (model)", timeout=300000)
    expect(page.get_by_test_id("gm-panel")).to_contain_text("Model A (synthetic)")
    page.get_by_test_id("gm-open-view").click()
    expect(page.get_by_test_id("gm-canvas").locator("canvas")).to_be_visible(timeout=30000)
    expect(page.get_by_test_id("gm-legend")).to_contain_text("Pmq")
    page.get_by_test_id("gm-show-slice").check()
    page.get_by_test_id("gm-slice-axis").select_option("x")
    page.wait_for_timeout(2500)
    shot(page, "d2_model_3d")
    # the canvas really renders (not a blank clear colour)
    png = page.get_by_test_id("gm-canvas").screenshot()
    from io import BytesIO

    from PIL import Image

    im = Image.open(BytesIO(png)).convert("RGB")
    assert len(set(im.getdata())) > 50
    with page.expect_download() as dl:
        page.get_by_test_id("gm-png").click()
    assert Path(dl.value.path()).stat().st_size > 10000
    page.locator("[data-testid=gm-viewer] button[aria-label=Close]").click()
    model = next(d for d in c.get(f"/api/projects/{pid}/datasets").json() if d["kind"] == "geomodel")
    g = model["metadata"]["geomodel"]
    assert g["colors"]["Pms"] == "#b8c9a1" and g["constraints"]["orientations"]["Pms"] > 30

    # Monte Carlo uncertainty: sigma per source, information entropy slice
    page.get_by_test_id("gm-unc-open").click()
    expect(page.get_by_test_id("gm-unc-points")).to_be_visible(timeout=15000)
    page.get_by_test_id("gm-unc-n").fill("6")
    expect(page.get_by_test_id("gm-unc-estimate")).to_contain_text("model computations", timeout=15000)
    page.get_by_test_id("gm-unc-run").click()
    expect(page.locator("[data-testid^=gm-unc-Model]")).to_be_visible(timeout=600000)
    expect(page.get_by_test_id("gm-unc-mean-entropy")).to_contain_text("bits")
    expect(page.get_by_test_id("layer-tree")).to_contain_text("surface entropy")
    page.get_by_test_id("gm-unc-view").click()
    expect(page.get_by_test_id("gm-unc-legend")).to_contain_text("Entropy (bits)", timeout=30000)
    page.get_by_test_id("gm-slice-axis").select_option("y")
    page.wait_for_timeout(2500)
    shot(page, "d3_model_entropy")
    page.get_by_test_id("gm-colour-by").select_option(label="P(Pmv)")
    expect(page.get_by_test_id("gm-unc-legend")).to_contain_text("P(Pmv)")
    page.locator("[data-testid=gm-viewer] button[aria-label=Close]").click()
    unc = next(d for d in c.get(f"/api/projects/{pid}/datasets").json() if d["kind"] == "geomodel_uncertainty")
    assert unc["metadata"]["uncertainty"]["stats"]["realizations"] == 6
    page.get_by_test_id("tb-save").click()
    expect(page.get_by_test_id("toast-success").last).to_contain_text("saved")


def test_pointcloud_workflow(page: Page):
    """Phase 7: import a LAZ through the wizard (CRS from the file), statistics, 3-D view, ground classification,
    DTM and height-above-ground rasters on the map."""
    import httpx

    name = f"E2E lidar {int(time.time())}"
    c = httpx.Client(base_url=URL, timeout=120)
    pid = c.post("/api/projects", json={"name": name, "crs": "EPSG:31983"}).raise_for_status().json()["id"]
    page.goto(URL)
    page.locator(".project-open", has_text=name).click()
    expect(page.get_by_test_id("project-title")).to_contain_text(name)
    page.get_by_test_id("tb-import").click()
    page.get_by_test_id("file-input").set_input_files(str(SAMPLES / "synthetic_lidar_unclassified_utm23s.laz"))
    expect(page.get_by_test_id("import-pc-note")).to_contain_text("480,000 points", timeout=60000)
    page.get_by_test_id("do-import").click()
    expect(page.get_by_test_id("import-summary")).to_be_visible(timeout=120000)
    page.get_by_test_id("import-close").click()
    expect(page.get_by_test_id("layer-tree")).to_contain_text("footprint")
    expect(page.get_by_test_id("pc-summary")).to_contain_text("480,000")
    expect(page.get_by_test_id("pc-classes")).to_contain_text("unclassified")
    page.get_by_test_id("pc-classify").click()
    expect(page.get_by_test_id("pc-dataset").locator("option")).to_have_count(2, timeout=120000)
    page.get_by_test_id("pc-dataset").select_option(label="synthetic_lidar_unclassified_utm23s — ground classified")
    expect(page.get_by_test_id("pc-classes")).to_contain_text("low noise")
    expect(page.get_by_test_id("pc-summary")).to_contain_text("60 low noise")
    page.get_by_test_id("pc-rasterize").click()
    expect(page.get_by_test_id("layer-tree")).to_contain_text("DTM 2 m", timeout=120000)
    page.get_by_test_id("pc-product").select_option("chm")
    page.get_by_test_id("pc-rasterize").click()
    expect(page.get_by_test_id("layer-tree")).to_contain_text("CHM 2 m", timeout=120000)
    page.get_by_test_id("pc-open-view").click()
    expect(page.get_by_test_id("pc-canvas").locator("canvas")).to_be_visible(timeout=30000)
    expect(page.get_by_test_id("pc-viewer")).to_contain_text("points shown", timeout=30000)
    page.get_by_test_id("pc-colour").select_option("class")
    page.wait_for_timeout(2500)
    shot(page, "l1_pointcloud_classes")
    from io import BytesIO

    from PIL import Image

    im = Image.open(BytesIO(page.get_by_test_id("pc-canvas").screenshot())).convert("RGB")
    cols = set(im.getdata())
    assert {(160, 82, 45), (189, 189, 189)} <= cols  # ground (#a0522d) and class-1 (#bdbdbd) points actually drawn
    page.get_by_test_id("pc-class-2").uncheck()  # hide ground: buildings and trees remain
    page.wait_for_timeout(1500)
    shot(page, "l2_pointcloud_nonground")
    page.locator("[data-testid=pc-viewer] button[aria-label=Close]").click()
    ds = c.get(f"/api/projects/{pid}/datasets").json()
    dtm = next(d for d in ds if d["name"].endswith("DTM 2 m"))
    assert dtm["metadata"]["pointcloud_product"]["n_points_used"] > 450000
    page.get_by_test_id("tb-save").click()
    expect(page.get_by_test_id("toast-success").last).to_contain_text("saved")


def test_raster_tools_workflow(page: Page):
    """Phase 7: raster calculator (safe expression), contours, zonal and focal statistics, polygonise and mosaic from the Processing menu."""
    import httpx

    name = f"E2E raster tools {int(time.time())}"
    c = httpx.Client(base_url=URL, timeout=120)
    pid = c.post("/api/projects", json={"name": name, "crs": "EPSG:31983"}).raise_for_status().json()["id"]
    gpkg = SAMPLES / "synthetic_geology_utm23s.gpkg"
    for f, body in ((SAMPLES / "synthetic_dem_utm23s.tif", {"name": "DEM 25 m (synthetic)"}),
                    (gpkg, {"layer": "geological_units", "name": "Geological units (synthetic)"})):
        u = c.post("/api/uploads", files=[("files", (f.name, f.read_bytes()))]).raise_for_status().json()
        c.post(f"/api/projects/{pid}/datasets/import", params={"upload_id": u["upload_id"]}, json={"path": u["items"][0]["path"], **body}).raise_for_status()
    ds = {d["name"]: d for d in c.get(f"/api/projects/{pid}/datasets").json()}
    page.goto(URL)
    page.locator(".project-open", has_text=name).click()
    expect(page.get_by_test_id("project-title")).to_contain_text(name)
    page.get_by_test_id("menu-processing").click()
    page.get_by_test_id("menu-op-calculator").click()
    page.get_by_test_id("input-A").select_option(ds["DEM 25 m (synthetic)"]["id"])
    expect(page.get_by_test_id("input-B")).to_have_value("")  # optional inputs are not pre-filled
    page.get_by_test_id("param-expression").fill("__import__('os')")
    expect(page.locator(".err-box")).to_contain_text("not allowed", timeout=10000)
    expect(page.get_by_test_id("run-op")).to_be_disabled()
    page.get_by_test_id("param-expression").fill("where(A > 900, A - 900, 0)")
    expect(page.get_by_test_id("run-op")).to_be_enabled(timeout=10000)
    page.get_by_test_id("run-op").click()
    expect(page.get_by_test_id("layer-tree")).to_contain_text("Calc: where(A > 900", timeout=60000)
    page.get_by_test_id("menu-processing").click()
    page.get_by_test_id("menu-op-contours").click()
    page.get_by_test_id("input-raster").select_option(ds["DEM 25 m (synthetic)"]["id"])
    page.get_by_test_id("param-interval").fill("50")
    expect(page.locator(".warn-box", has_text="contour level")).to_be_visible(timeout=10000)
    page.get_by_test_id("run-op").click()
    expect(page.get_by_test_id("layer-tree")).to_contain_text("contours 50", timeout=60000)
    page.get_by_test_id("menu-processing").click()
    page.get_by_test_id("menu-op-zonal").click()
    page.get_by_test_id("input-raster").select_option(ds["DEM 25 m (synthetic)"]["id"])
    page.get_by_test_id("input-zones").select_option(ds["Geological units (synthetic)"]["id"])
    page.get_by_test_id("run-op").click()
    expect(page.get_by_test_id("layer-tree")).to_contain_text("zonal statistics", timeout=60000)
    shot(page, "r2_raster_tools")
    out = {d["name"]: d for d in c.get(f"/api/projects/{pid}/datasets").json()}
    zs = next(d for n, d in out.items() if "zonal statistics" in n)
    props = c.get(f"/api/datasets/{zs['id']}/features", params={"limit": 50}).json()["features"]
    assert all(p["properties"]["zs_count"] > 0 and 500 < p["properties"]["zs_mean"] < 1500 for p in props)
    calc = next(d for n, d in out.items() if n.startswith("Calc:"))
    assert calc["metadata"]["calculator"]["variables"] == {"A": "DEM 25 m (synthetic)"}

    # Focal statistics, polygonise (of elevation classes made with the calculator) and mosaic, from the menu
    dem_id = ds["DEM 25 m (synthetic)"]["id"]
    page.get_by_test_id("menu-processing").click()
    page.get_by_test_id("menu-op-focal").click()
    page.get_by_test_id("input-raster").select_option(dem_id)
    page.get_by_test_id("param-statistic").select_option("std")
    page.get_by_test_id("param-radius").fill("2")
    page.get_by_test_id("run-op").click()
    expect(page.get_by_test_id("layer-tree")).to_contain_text("focal std square 5×5", timeout=60000)
    r = c.post(f"/api/projects/{pid}/jobs", json={"operation": "raster.calculator", "inputs": {"A": dem_id},
                                                  "parameters": {"expression": "floor(A / 100)", "output_name": "Elevation classes (100 m)"}}).raise_for_status()
    for _ in range(60):
        if c.get(f"/api/jobs/{r.json()['id']}").json()["status"] == "succeeded":
            break
        time.sleep(1)
    classes_id = next(d["id"] for d in c.get(f"/api/projects/{pid}/datasets").json() if d["name"] == "Elevation classes (100 m)")
    page.get_by_test_id("tb-save").click()
    expect(page.get_by_test_id("toast-success").last).to_contain_text("saved")
    page.goto(URL)  # reopen so that the dataset made through the API is listed
    page.locator(".project-open", has_text=name).click()
    expect(page.get_by_test_id("project-title")).to_contain_text(name)
    page.wait_for_timeout(1500)
    if page.get_by_role("button", name="Discard").count():  # autosave recovery prompt
        page.get_by_role("button", name="Discard").click()
    page.get_by_test_id("menu-processing").click()
    page.get_by_test_id("menu-op-polygonise").click()
    page.get_by_test_id("input-raster").select_option(classes_id)
    page.get_by_test_id("run-op").click()
    expect(page.get_by_test_id("layer-tree")).to_contain_text("Elevation classes (100 m) — polygons", timeout=60000)
    page.get_by_test_id("menu-processing").click()
    page.get_by_test_id("menu-op-mosaic").click()
    page.get_by_test_id("input-A").select_option(dem_id)
    page.get_by_test_id("input-B").select_option(classes_id)
    page.get_by_test_id("param-rule").select_option("max")
    page.get_by_test_id("run-op").click()
    expect(page.get_by_test_id("layer-tree")).to_contain_text("Mosaic (max) of 2 rasters", timeout=60000)
    out = {d["name"]: d for d in c.get(f"/api/projects/{pid}/datasets").json()}
    poly = out["Elevation classes (100 m) — polygons"]
    feats = c.get(f"/api/datasets/{poly['id']}/features", params={"limit": 5000}).json()["features"]
    dem_meta = ds["DEM 25 m (synthetic)"]["metadata"]
    cell = abs(dem_meta["transform"][0] * dem_meta["transform"][4])
    import rasterio as _rio

    with _rio.open(SAMPLES / "synthetic_dem_utm23s.tif") as _d:
        n_valid = int((~_d.read(1, masked=True).mask).sum())  # the synthetic DEM has a few NoData cells
    assert sum(f["properties"]["n_cells"] for f in feats) == n_valid  # every valid cell in exactly one polygon
    assert all(abs(f["properties"]["area"] - f["properties"]["n_cells"] * cell) < 1e-3 for f in feats)
    mos = out["Mosaic (max) of 2 rasters"]
    assert mos["metadata"]["mosaic"]["inputs"] == {"A": "DEM 25 m (synthetic)", "B": "Elevation classes (100 m)"}
    assert (mos["metadata"]["width"], mos["metadata"]["height"]) == (dem_meta["width"], dem_meta["height"])
    shot(page, "r3_focal_polygonise_mosaic")

    # Histogram matching and viewshed (two observers given as a GeoJSON point layer)
    page.get_by_test_id("menu-processing").click()
    page.get_by_test_id("menu-op-histmatch").click()
    page.get_by_test_id("input-raster").select_option(classes_id)
    page.get_by_test_id("input-reference").select_option(dem_id)
    expect(page.locator(".warn-box", has_text="reference's distribution")).to_be_visible(timeout=10000)
    page.get_by_test_id("run-op").click()
    expect(page.get_by_test_id("layer-tree")).to_contain_text("matched to DEM 25 m", timeout=60000)
    tr = dem_meta["transform"]
    cx, cy = tr[2] + tr[0] * dem_meta["width"] / 2, tr[5] + tr[4] * dem_meta["height"] / 2
    import json as _json

    gj = {"type": "FeatureCollection", "crs": {"type": "name", "properties": {"name": "urn:ogc:def:crs:EPSG::31983"}},
          "features": [{"type": "Feature", "properties": {"name": n}, "geometry": {"type": "Point", "coordinates": [cx + dx, cy]}}
                       for n, dx in (("P1", -1000.0), ("P2", 1000.0))]}
    u = c.post("/api/uploads", files=[("files", ("observers.geojson", _json.dumps(gj).encode()))]).raise_for_status().json()
    obs_id = c.post(f"/api/projects/{pid}/datasets/import", params={"upload_id": u["upload_id"]},
                    json={"path": u["items"][0]["path"], "name": "Observers"}).raise_for_status().json()["id"]
    page.get_by_test_id("tb-save").click()
    expect(page.get_by_test_id("toast-success").last).to_contain_text("saved")
    page.goto(URL)
    page.locator(".project-open", has_text=name).click()
    expect(page.get_by_test_id("project-title")).to_contain_text(name)
    page.wait_for_timeout(1500)
    if page.get_by_role("button", name="Discard").count():
        page.get_by_role("button", name="Discard").click()
    page.get_by_test_id("menu-processing").click()
    page.get_by_test_id("menu-op-viewshed").click()
    page.get_by_test_id("input-dem").select_option(dem_id)
    page.get_by_test_id("input-observers").select_option(obs_id)
    page.get_by_test_id("param-max_distance").fill("3000")
    page.get_by_test_id("run-op").click()
    expect(page.get_by_test_id("layer-tree")).to_contain_text("viewshed (2 observers)", timeout=120000)
    vs = next(d for d in c.get(f"/api/projects/{pid}/datasets").json() if "viewshed" in d["name"])
    obs_meta = vs["metadata"]["viewshed"]["observers"]
    assert len(obs_meta) == 2 and all(o["visible_cells"] > 0 for o in obs_meta)
    st_ = vs["metadata"]["stats"][0]
    assert st_["min"] == 0 and st_["max"] == 2  # hidden, seen by one, seen by both
    shot(page, "r4_viewshed")
    page.get_by_test_id("tb-save").click()
    expect(page.get_by_test_id("toast-success").last).to_contain_text("saved")


def test_downhole_logs_workflow(page: Page):
    """LAS downhole logs: explicit depth unit and reference, import, log tracks, curves beside holes in a section."""
    import httpx

    name = f"E2E LAS logs {int(time.time())}"
    pid = _api_seed_section_project(name)
    c = httpx.Client(base_url=URL, timeout=60)
    ds = c.get(f"/api/projects/{pid}").json()["datasets"]
    dem = next(d for d in ds if d["kind"] == "raster")["id"]
    bh = next(d for d in ds if d["kind"] == "boreholes")["id"]
    h4, h3 = (606300.0, 7795500.0), (605200.0, 7796800.0)
    dx, dy = h3[0] - h4[0], h3[1] - h4[1]
    c.post(f"/api/projects/{pid}/sections", json={
        "name": "Logs A-A'", "crs": "EPSG:31983", "line_crs": "EPSG:31983", "width": 600,
        "line": [[h4[0] - 0.8 * dx, h4[1] - 0.8 * dy], [h3[0] + 1.2 * dx, h3[1] + 1.2 * dy]],
        "settings": {"dem_id": dem, "borehole_dataset_ids": [bh], "interval_table": "lithology", "interval_field": "LITH", "log_curve": "GR"},
        "display": {"ve": 1}}).raise_for_status()

    page.goto(URL)
    page.locator(".project-open", has_text=name).click()
    expect(page.get_by_test_id("project-title")).to_contain_text(name)
    page.get_by_test_id("menu-drillholes").click()
    page.get_by_test_id("menu-las-import").click()
    page.get_by_test_id("las-file-input").set_input_files([str(SAMPLES / f"synthetic_log_syn_dh_{h}.las") for h in ("01", "03", "04", "06")])
    expect(page.get_by_test_id("las-files")).to_be_visible(timeout=30000)
    expect(page.get_by_test_id("las-unit-synthetic_log_syn_dh_04.las")).to_have_text("ft")
    expect(page.get_by_test_id("las-hole-synthetic_log_syn_dh_04.las")).to_have_value("SYN-DH-04")  # 'SYN DH 04' matched
    # the rig-floor datum is reported, never applied silently; the user takes the header value explicitly
    expect(page.get_by_test_id("las-offset-synthetic_log_syn_dh_06.las")).to_have_value("0")
    page.get_by_test_id("las-use-hint-synthetic_log_syn_dh_06.las").click()
    expect(page.get_by_test_id("las-offset-synthetic_log_syn_dh_06.las")).to_have_value("0.8")
    page.get_by_test_id("las-set").fill("WL-2026-synthetic")
    shot(page, "l1_las_import")
    page.get_by_test_id("las-do-import").click()
    summary = page.get_by_test_id("las-summary")
    expect(summary).to_contain_text("WL-2026-synthetic", timeout=60000)
    expect(summary).to_contain_text("SYN-DH-06")
    expect(summary).to_contain_text("ft / 0 m")
    page.get_by_test_id("las-close").click()

    page.get_by_test_id("menu-drillholes").click()
    page.get_by_test_id("menu-bh-panel").click()
    expect(page.get_by_test_id("bh-logset-WL-2026-synthetic")).to_contain_text("DEN, GR, MAGSUS, RES")
    page.get_by_test_id("bh-hole-SYN-DH-06").click()
    for mn in ("GR", "RES", "DEN", "MAGSUS"):
        expect(page.get_by_test_id(f"bh-curve-{mn}")).to_be_visible(timeout=15000)
    assert page.locator("[data-testid=bh-curve-GR] path").count() >= 1
    expect(page.get_by_test_id("bh-log")).to_contain_text("(log)")  # resistivity spans > 2 decades: log scale
    shot(page, "l2_log_tracks")
    page.keyboard.press("Escape")

    page.get_by_test_id("menu-drillholes").click()
    page.get_by_test_id("menu-sections").click()
    page.get_by_test_id("section-open-Logs A-A'").click()
    expect(page.get_by_test_id("section-viewer")).to_be_visible(timeout=30000)
    expect(page.get_by_test_id("sec-log-SYN-DH-04")).to_be_attached(timeout=30000)
    expect(page.get_by_test_id("sec-log-SYN-DH-03")).to_be_attached()
    expect(page.get_by_test_id("section-viewer")).to_contain_text("GR (API)")
    shot(page, "l3_section_logs")
    page.keyboard.press("Escape")


def test_las3_and_dlis_logs_workflow(page: Page):
    """LAS 3.0 and DLIS: one row per data set, refused data sets greyed out, DLIS depth in 0.1 in shown in metres,
    the rig-floor offset taken explicitly, curves in the strip log."""
    name = f"E2E LAS3 DLIS {int(time.time())}"
    _api_seed_section_project(name)
    page.goto(URL)
    page.locator(".project-open", has_text=name).click()
    expect(page.get_by_test_id("project-title")).to_contain_text(name)
    page.get_by_test_id("menu-drillholes").click()
    page.get_by_test_id("menu-las-import").click()
    page.get_by_test_id("las-file-input").set_input_files([str(SAMPLES / "synthetic_log_syn_dh_02_las3.las"), str(SAMPLES / "synthetic_log_syn_dh_05.dlis")])
    expect(page.get_by_test_id("las-files")).to_be_visible(timeout=30000)
    l3, dl = "synthetic_log_syn_dh_02_las3.las", "synthetic_log_syn_dh_05.dlis"
    expect(page.get_by_test_id(f"las-refused-{l3}#Tops")).to_contain_text("not a measured-depth index")
    expect(page.get_by_test_id(f"las-refused-{dl}#1:TENSION")).to_contain_text("TIME")
    expect(page.get_by_test_id(f"las-include-{dl}#1:TENSION")).to_be_disabled()
    expect(page.get_by_test_id(f"las-hole-{l3}#Core")).to_have_value("SYN-DH-02")
    expect(page.get_by_test_id(f"las-unit-{dl}#1:MAIN")).to_have_text("0.1 in")
    expect(page.get_by_test_id(f"las-metres-{dl}#1:MAIN")).to_contain_text("2.2")  # 866.14 × 0.00254 m
    expect(page.get_by_test_id(f"las-offset-{dl}#1:MAIN")).to_have_value("0")
    page.get_by_test_id(f"las-use-hint-{dl}#1:MAIN").click()
    expect(page.get_by_test_id(f"las-offset-{dl}#1:MAIN")).to_have_value("1.2")
    page.get_by_test_id("las-set").fill("WL-LAS3-DLIS")
    expect(page.get_by_test_id("las-do-import")).to_contain_text("Import 3 data set(s)")
    shot(page, "l4_las3_dlis_import")
    page.get_by_test_id("las-do-import").click()
    summary = page.get_by_test_id("las-summary")
    expect(summary).to_contain_text("[1:MAIN]", timeout=60000)
    expect(summary).to_contain_text("[Core]")
    expect(summary).to_contain_text("CPOR")
    page.get_by_test_id("las-close").click()

    page.get_by_test_id("menu-drillholes").click()
    page.get_by_test_id("menu-bh-panel").click()
    page.get_by_test_id("bh-hole-SYN-DH-05").click()
    for mn in ("GR", "RES", "DEN", "MAGSUS"):
        expect(page.get_by_test_id(f"bh-curve-{mn}")).to_be_visible(timeout=15000)
    page.keyboard.press("Escape")


def test_drillhole_editing_workflow(page: Page):
    """Correct a collar and fill an unlogged gap; the hole is revalidated, layers updated, history kept."""
    name = f"E2E drillhole edit {int(time.time())}"
    _api_seed_section_project(name)
    page.goto(URL)
    page.locator(".project-open", has_text=name).click()
    expect(page.get_by_test_id("project-title")).to_contain_text(name)
    page.get_by_test_id("menu-drillholes").click()
    page.get_by_test_id("menu-bh-panel").click()
    page.get_by_test_id("bh-qc-tab").click()
    expect(page.get_by_test_id("bh-panel")).to_contain_text("Gap 40-45 m")

    page.locator("button.tab", has_text="Holes").click()
    page.get_by_test_id("bh-hole-SYN-DH-05").click()
    page.get_by_test_id("bh-edit-open").click()
    ed = page.get_by_test_id("hole-editor")
    expect(ed).to_contain_text("positive downward")
    expect(page.get_by_test_id("he-collar-z")).not_to_have_value("", timeout=15000)
    z0 = float(page.get_by_test_id("he-collar-z").input_value())
    page.get_by_test_id("he-collar-z").fill(f"{z0 + 1.5:.2f}")
    page.get_by_test_id("he-save").click()
    expect(page.get_by_test_id("he-error")).to_contain_text("reason")  # a reason is mandatory
    page.get_by_test_id("he-reason").fill("RL re-surveyed with DGPS")
    page.get_by_test_id("he-save").click()
    expect(page.get_by_test_id("he-result")).to_contain_text("Saved revision 1", timeout=30000)
    expect(ed).to_contain_text("revision 1")

    # fill the unlogged 40-45 m gap of the lithology log
    ed.locator("button.tab", has_text="lithology").click()
    tbl = page.get_by_test_id("he-iv-lithology")
    n = tbl.locator("tbody tr").count()
    page.get_by_test_id("he-iv-lithology-add").click()
    page.get_by_test_id(f"he-iv-lithology-{n}-from").fill("40")
    page.get_by_test_id(f"he-iv-lithology-{n}-to").fill("45")
    page.get_by_test_id(f"he-iv-lithology-{n}-LITH").fill("quartzite")
    page.get_by_test_id(f"he-iv-lithology-{n}-UNIT").fill("Pms")
    page.get_by_test_id("he-reason").fill("Core box 40-45 m relogged")
    page.get_by_test_id("he-save").click()
    expect(page.get_by_test_id("he-result")).to_contain_text("Saved revision 2", timeout=30000)
    expect(page.get_by_test_id("he-result")).not_to_contain_text("Gap")
    ed.locator("button.tab", has_text="History").click()
    hist = page.get_by_test_id("he-history")
    expect(hist).to_contain_text("Core box 40-45 m relogged")
    expect(hist).to_contain_text("RL re-surveyed with DGPS")
    shot(page, "e1_hole_editor")
    page.keyboard.press("Escape")

    expect(page.get_by_test_id("bh-corrected")).to_contain_text("2 edit(s)")
    page.get_by_test_id("bh-qc-tab").click()
    expect(page.get_by_test_id("bh-panel")).not_to_contain_text("Gap 40-45 m")


def _api_seed_assay_project(name: str) -> str:
    """Project with the synthetic drillholes including the assay table (API; the UI workflow under test is compositing)."""
    import httpx

    c = httpx.Client(base_url=URL, timeout=120)
    pid = c.post("/api/projects", json={"name": name, "crs": "EPSG:31983"}).raise_for_status().json()["id"]
    files = [SAMPLES / f"synthetic_dh_{n}.csv" for n in ("collar", "survey", "lithology", "assay")]
    u = c.post("/api/uploads", files=[("files", (p.name, p.read_bytes())) for p in files]).raise_for_status().json()
    path = {i["file"]: i["path"] for i in u["items"]}
    c.post(f"/api/projects/{pid}/boreholes/import", params={"upload_id": u["upload_id"]}, json={
        "name": "Drillholes (synthetic)", "crs": "EPSG:31983", "dip_convention": "negative_down",
        "collar": {"path": path["synthetic_dh_collar.csv"], "hole_id": "HOLE_ID", "x": "EAST", "y": "NORTH", "z": "RL",
                   "total_depth": "MAX_DEPTH", "azimuth": "AZI", "dip": "DIP"},
        "survey": {"path": path["synthetic_dh_survey.csv"], "hole_id": "HOLE_ID", "depth": "DEPTH", "azimuth": "AZI", "dip": "DIP"},
        "intervals": [{"path": path["synthetic_dh_lithology.csv"], "table": "lithology", "hole_id": "HOLE_ID",
                       "depth_from": "FROM", "depth_to": "TO", "full_coverage": True},
                      {"path": path["synthetic_dh_assay.csv"], "table": "assay", "hole_id": "HOLE_ID", "depth_from": "FROM",
                       "depth_to": "TO", "units": {"Au_ppm": "ppm", "Cu_ppm": "ppm"}}]}).raise_for_status()
    return pid


def test_compositing_workflow(page: Page):
    """Composite assays to 4 m inside lithological units with a Cu top-cut; summary, strip log, map layer, rerun."""
    import httpx

    name = f"E2E compositing {int(time.time())}"
    pid = _api_seed_assay_project(name)
    open_app(page)
    page.locator(".project-open", has_text=name).click()
    expect(page.get_by_test_id("project-title")).to_contain_text(name)
    page.get_by_test_id("menu-drillholes").click()
    page.get_by_test_id("menu-bh-panel").click()
    page.get_by_test_id("bh-composite").click()
    dlg = page.get_by_test_id("comp-dialog")
    expect(dlg).to_contain_text("Sample table")
    page.get_by_test_id("comp-table").select_option("assay")
    expect(page.get_by_test_id("comp-f-Au_ppm")).to_be_checked()  # fields with units are proposed
    expect(page.get_by_test_id("comp-f-SAMPLE")).not_to_be_checked()
    page.get_by_test_id("comp-out").fill("comp_4m")
    page.get_by_test_id("comp-length").fill("4")
    page.get_by_test_id("comp-cap-Cu_ppm").fill("100")
    page.get_by_test_id("comp-domtable").select_option("lithology")
    page.get_by_test_id("comp-domfield").select_option("UNIT")
    expect(page.get_by_test_id("comp-domvals")).to_contain_text("Pms")
    page.get_by_test_id("comp-unsampled").select_option("zero")
    expect(page.get_by_test_id("comp-check")).to_contain_text("zero grade")
    page.get_by_test_id("comp-unsampled").select_option("missing")
    expect(page.get_by_test_id("comp-run")).to_be_enabled(timeout=10000)
    page.get_by_test_id("comp-run").click()

    card = page.get_by_test_id("comp-comp_4m")
    expect(card).to_contain_text("composites in 7 holes", timeout=60000)
    expect(card).to_contain_text("SYN-DH-03: overlapping samples")  # the seeded QC overlap is reported, not composited
    expect(page.get_by_test_id("comp-sum-comp_4m-Cu_ppm")).to_be_visible()
    expect(page.get_by_test_id("layer-tree")).to_contain_text("comp_4m")
    shot(page, "e2_composites_panel")

    # strip log shows the composite table next to the samples
    page.get_by_test_id("bh-hole-SYN-DH-01").click()
    expect(page.get_by_test_id("bh-log-svg")).to_contain_text("comp_4m", timeout=15000)
    shot(page, "e3_composites_striplog")
    page.keyboard.press("Escape")

    # accumulation balance and capping through the API
    c = httpx.Client(base_url=URL, timeout=60)
    bh = next(d for d in c.get(f"/api/projects/{pid}/datasets").json() if d["kind"] == "boreholes")
    summ = bh["metadata"]["composites"]["comp_4m"]["summary"]
    assert summ["Cu_ppm"]["capped"] >= 1
    assert all(abs(s["accumulation_balance_relative"]) < 0.05 for s in summ.values())
    layer_id = bh["metadata"]["derived"]["intervals"]["comp_4m"]

    # run again with other parameters: same table and layer, replaced in place
    page.get_by_test_id("comp-rerun-comp_4m").click()
    expect(page.get_by_test_id("comp-out")).to_have_value("comp_4m")
    page.get_by_test_id("comp-residual").select_option("best_fit")
    expect(page.get_by_test_id("comp-check")).to_contain_text("will be replaced")
    page.get_by_test_id("comp-run").click()
    expect(page.get_by_test_id("comp-comp_4m")).to_contain_text("best fit", timeout=60000)
    expect(page.get_by_test_id("layer-tree").get_by_text("comp_4m")).to_have_count(1)
    bh = c.get(f"/api/datasets/{bh['id']}").json()
    assert bh["metadata"]["derived"]["intervals"]["comp_4m"] == layer_id
    assert bh["metadata"]["tables"]["comp_4m"]["derived"]["parameters"]["residual"] == "best_fit"
    page.get_by_test_id("tb-save").click()  # the new layer made the project dirty; leaving would prompt
    expect(page.get_by_test_id("toast-success").last).to_contain_text("saved", timeout=15000)


def test_grade_statistics_workflow(page: Page):
    """Grade statistics by domain: summary, histogram, log-probability, variogram, deciles, top-cut into compositing."""
    import httpx

    name = f"E2E grade statistics {int(time.time())}"
    pid = _api_seed_assay_project(name)
    open_app(page)
    page.locator(".project-open", has_text=name).click()
    expect(page.get_by_test_id("project-title")).to_contain_text(name)
    page.get_by_test_id("menu-drillholes").click()
    page.get_by_test_id("menu-bh-panel").click()
    page.get_by_test_id("bh-stats").click()
    expect(page.get_by_test_id("gs-dialog")).to_be_visible()
    page.get_by_test_id("gs-table").select_option("assay")
    expect(page.get_by_test_id("gs-field")).to_have_value("Au_ppm")
    page.get_by_test_id("gs-domtable").select_option("lithology")
    page.get_by_test_id("gs-domfield").select_option("UNIT")
    expect(page.get_by_test_id("gs-row-Pms")).to_be_visible(timeout=20000)
    expect(page.get_by_test_id("gs-counts")).to_contain_text("773 intervals")
    expect(page.get_by_test_id("gs-counts")).to_contain_text("without domain")
    page.get_by_test_id("gs-row-Pms").click()
    expect(page.get_by_test_id("gs-group")).to_contain_text("Pms: Au_ppm (ppm)")
    for t in ("gs-hist", "gs-prob", "gs-vario"):
        expect(page.get_by_test_id(t)).to_be_visible()
    assert page.get_by_test_id("gs-prob").locator("circle").count() > 100
    expect(page.get_by_test_id("gs-nugget")).to_contain_text("of variance")
    expect(page.get_by_test_id("gs-deciles")).to_contain_text("90–100 %")

    # the table shows the same numbers as the API
    c = httpx.Client(base_url=URL, timeout=60)
    bh = next(d for d in c.get(f"/api/projects/{pid}/datasets").json() if d["kind"] == "boreholes")
    s = c.get(f"/api/datasets/{bh['id']}/boreholes/stats", params={"table": "assay", "field": "Au_ppm", "domain_table": "lithology",
                                                                    "domain_field": "UNIT"}).json()
    allrow = page.get_by_test_id("gs-row-All")
    expect(allrow).to_contain_text(f"{s['groups']['All']['describe']['cv']:.2f}")
    prop = s["groups"]["Pms"]["top_cut"]["proposed"]
    shot(page, "e4_grade_statistics")
    if prop is not None:
        expect(page.get_by_test_id("gs-proposal")).to_contain_text("Proposal")
        page.get_by_test_id("gs-use-cap").click()
        expect(page.get_by_test_id("comp-dialog")).to_be_visible()
        expect(page.get_by_test_id("comp-cap-Au_ppm")).to_have_value(f"{float(f'{prop:.4g}'):g}")
        expect(page.get_by_test_id("comp-f-Au_ppm")).to_be_checked()
    else:
        expect(page.get_by_test_id("gs-proposal")).to_contain_text("no cap indicated")


def test_variography_workflow(page: Page):
    """Directional variograms of composites in one domain, model fit, variogram map, versioned save."""
    import httpx

    name = f"E2E variography {int(time.time())}"
    pid = _api_seed_assay_project(name)
    c = httpx.Client(base_url=URL, timeout=120)
    bh = next(d for d in c.get(f"/api/projects/{pid}/datasets").json() if d["kind"] == "boreholes")
    job = c.post(f"/api/projects/{pid}/jobs", json={"operation": "borehole.composite", "inputs": {"boreholes": bh["id"]}, "parameters": {
        "table": "assay", "output_table": "comp_4m", "fields": [{"name": "Au_ppm"}], "length": 4,
        "domain_table": "lithology", "domain_field": "UNIT"}}).raise_for_status().json()
    for _ in range(120):
        if c.get(f"/api/jobs/{job['id']}").json()["status"] in ("succeeded", "failed"):
            break
        time.sleep(0.5)
    open_app(page)
    page.locator(".project-open", has_text=name).click()
    expect(page.get_by_test_id("project-title")).to_contain_text(name)
    page.get_by_test_id("menu-drillholes").click()
    page.get_by_test_id("menu-bh-panel").click()
    page.get_by_test_id("bh-vario").click()
    expect(page.get_by_test_id("vg-dialog")).to_be_visible()
    expect(page.get_by_test_id("vg-table")).to_have_value("comp_4m")  # composites are proposed first, with their domain
    expect(page.get_by_test_id("vg-domvalue")).to_be_visible(timeout=10000)
    page.get_by_test_id("vg-domvalue").select_option("Pms")
    # orient the model along the holes (≈ 300°/60°) and use its axes as directions
    page.get_by_test_id("vg-az").fill("300")
    page.get_by_test_id("vg-dip").fill("60")
    expect(page.get_by_test_id("vg-axes")).to_contain_text("major 300.0°/60.0°")
    page.get_by_test_id("vg-use-axes").click()
    page.get_by_test_id("vg-dir-1-angle_tol").fill("45")
    page.get_by_test_id("vg-dir-2-angle_tol").fill("45")
    page.get_by_test_id("vg-compute").click()
    expect(page.get_by_test_id("vg-data")).to_contain_text("values in", timeout=20000)
    expect(page.get_by_test_id("vg-plot-major")).to_be_visible()
    assert page.get_by_test_id("vg-plot-major").locator("circle").count() >= 5
    page.get_by_test_id("vg-fit").click()
    expect(page.get_by_test_id("vg-fit-info")).to_contain_text("weighted RMSE", timeout=20000)
    # two Pms holes about a kilometre apart: no pairs across holes at these lags, so only the down-hole range is fitted
    expect(page.get_by_test_id("vg-fit-info")).to_contain_text("Ranges fitted: major")
    expect(page.get_by_test_id("vg-fit-warning").first).to_contain_text("not fitted")
    page.get_by_test_id("vg-plane").select_option("vertical_ew")
    page.get_by_test_id("vg-map-compute").click()
    expect(page.get_by_test_id("vg-map")).to_be_visible(timeout=20000)
    page.get_by_test_id("vg-name").fill("Au Pms composites")
    page.get_by_test_id("vg-save").click()
    expect(page.get_by_test_id("vg-saved")).to_contain_text("v1", timeout=10000)
    page.get_by_test_id("vg-save").click()
    expect(page.get_by_test_id("vg-saved")).to_contain_text("v2 of 2", timeout=10000)
    shot(page, "e5_variography")
    saved = c.get(f"/api/projects/{pid}/variograms").json()
    assert saved[0]["name"] == "Au Pms composites" and saved[0]["source"]["domain_value"] == "Pms"
    assert saved[0]["model"]["axes"]["major"]["azimuth"] == pytest.approx(300) and saved[0]["fit"]["weighted_rmse"] >= 0
    page.keyboard.press("Escape")


def test_block_model_workflow(page: Page):
    """Kriging composites into a block model with a saved variogram; 3-D blocks, cut-off, swath plot, downloads."""
    import httpx

    name = f"E2E block model {int(time.time())}"
    pid = _api_seed_assay_project(name)
    c = httpx.Client(base_url=URL, timeout=120)
    bh = next(d for d in c.get(f"/api/projects/{pid}/datasets").json() if d["kind"] == "boreholes")
    job = c.post(f"/api/projects/{pid}/jobs", json={"operation": "borehole.composite", "inputs": {"boreholes": bh["id"]}, "parameters": {
        "table": "assay", "output_table": "comp_4m", "fields": [{"name": "Au_ppm"}], "length": 4}}).raise_for_status().json()
    for _ in range(120):
        if c.get(f"/api/jobs/{job['id']}").json()["status"] in ("succeeded", "failed"):
            break
        time.sleep(0.5)
    c.post(f"/api/projects/{pid}/variograms", json={
        "name": "Au all composites", "dataset_id": bh["id"], "source": {"table": "comp_4m", "field": "Au_ppm"},
        "model": {"nugget": 0.0002, "structures": [{"type": "spherical", "sill": 0.0008, "ranges": [300, 300, 60]}], "azimuth": 0, "dip": 0, "rake": 0},
        "experimental": {}, "fit": None}).raise_for_status()
    open_app(page)
    page.locator(".project-open", has_text=name).click()
    expect(page.get_by_test_id("project-title")).to_contain_text(name)
    page.get_by_test_id("menu-drillholes").click()
    page.get_by_test_id("menu-bh-panel").click()
    page.get_by_test_id("bh-krige").click()
    expect(page.get_by_test_id("bm-source")).to_contain_text("comp_4m.Au_ppm")
    expect(page.get_by_test_id("bm-range-0")).to_have_value("300")  # search defaults to the variogram ranges
    for i, v in enumerate(("50", "50", "20")):
        page.get_by_test_id(f"bm-bs-{i}").fill(v)
    page.get_by_test_id("bm-min").fill("3")
    # global change of support at this block size, before kriging (the made-up model's sill as point variance)
    page.get_by_test_id("cos").locator("select").select_option("sill")
    page.get_by_test_id("cos-run").click()
    expect(page.get_by_test_id("cos-result")).to_contain_text("support coefficient", timeout=60000)
    r_val = float(page.get_by_test_id("cos-r").inner_text())
    assert 0 < r_val < 1
    assert page.get_by_test_id("cos-table").locator("tbody tr").count() >= 5
    expect(page.get_by_test_id("cos-tonnage")).to_be_visible()
    shot(page, "21b_change_of_support")
    page.get_by_test_id("bm-per-octant").fill("4")
    expect(page.get_by_test_id("bm-run")).to_be_enabled(timeout=10000)
    page.get_by_test_id("bm-run").click()
    stats = page.get_by_test_id("bm-stats").first
    expect(stats).to_contain_text("blocks estimated", timeout=120000)
    expect(page.get_by_test_id("bm-cv").first).to_contain_text("mean squared standardised error")
    page.get_by_test_id("bm-open-view").first.click()
    expect(page.get_by_test_id("bm-viewer")).to_be_visible()
    expect(page.get_by_test_id("bm-count")).to_contain_text("blocks shown", timeout=20000)
    expect(page.get_by_test_id("bm-swath")).to_be_visible()
    expect(page.get_by_test_id("bm-cutoff")).to_be_visible()
    before = int(page.get_by_test_id("bm-count").inner_text().split()[0].replace(",", ""))
    page.get_by_test_id("bm-cut").press("End")  # only the richest blocks
    expect(page.get_by_test_id("bm-cut-value")).to_contain_text("ppm")
    # the count is updated when the 3-D scene has been rebuilt: wait for it instead of reading it immediately
    expect(page.get_by_test_id("bm-count")).not_to_contain_text(f"{before:,} blocks shown", timeout=15000)
    after = int(page.get_by_test_id("bm-count").inner_text().split()[0].replace(",", ""))
    assert 0 < after < before
    page.get_by_test_id("bm-cut").press("Home")  # back to all blocks for the screenshot
    expect(page.get_by_test_id("bm-count")).to_contain_text(f"{before:,} blocks shown")
    box = page.get_by_test_id("bm-canvas").bounding_box()
    assert box["height"] > 200 and box["width"] > 300  # the 3-D canvas fills its panel
    shot(page, "e6_block_model")
    bm = next(d for d in c.get(f"/api/projects/{pid}/datasets").json() if d["kind"] == "block_model")
    assert before == bm["metadata"]["block_model"]["stats"]["blocks_estimated"]
    csv = c.get(f"/api/datasets/{bm['id']}/blockmodel/download/blocks.csv").text.splitlines()
    assert len(csv) == 2 + before
    page.keyboard.press("Escape")

    # uniform conditioning needs large panels kriged from many samples (the 50 m blocks above, estimated from 3 samples
    # each, vary like the samples and are refused): krige 100 × 100 × 20 m panels through the API, then condition them
    page.get_by_test_id("bm-viewer").get_by_role("button", name="Close").click()
    expect(page.get_by_test_id("bm-viewer")).to_be_hidden()
    vid = next(v["id"] for v in c.get(f"/api/projects/{pid}/variograms").json() if v["name"] == "Au all composites")
    job = c.post(f"/api/projects/{pid}/jobs", json={"operation": "blockmodel.krige", "inputs": {"boreholes": bh["id"]}, "parameters": {
        "name": "Au panels", "variogram_id": vid, "block_size": [100, 100, 20], "padding": 0, "cross_validation": False,
        "search": {"min_samples": 3, "max_samples": 24, "max_per_hole": 6}, "discretisation": [3, 3, 2]}}).raise_for_status().json()
    for _ in range(240):
        if c.get(f"/api/jobs/{job['id']}").json()["status"] in ("succeeded", "failed"):
            break
        time.sleep(0.5)
    assert c.get(f"/api/jobs/{job['id']}").json()["status"] == "succeeded"
    open_app(page)
    page.locator(".project-open", has_text=name).click()
    page.get_by_test_id("menu-drillholes").click()
    page.get_by_test_id("menu-bh-panel").click()
    page.get_by_test_id("bm-Au panels").get_by_test_id("bm-open-uc").click()
    expect(page.get_by_test_id("uc-dialog")).to_be_visible()
    for i, v in enumerate(("10", "10", "5")):
        page.get_by_test_id(f"uc-smu-{i}").fill(v)
    expect(page.get_by_test_id("uc-smu-summary")).to_contain_text("400 SMUs per panel")
    page.get_by_test_id("uc-smu-0").fill("120")
    expect(page.get_by_test_id("uc-smu-summary")).to_contain_text("larger than the panel along X")
    expect(page.get_by_test_id("uc-run")).to_be_disabled()
    page.get_by_test_id("uc-smu-0").fill("10")
    page.get_by_test_id("uc-cutoffs").fill("0.01, 0.03, 0.05")
    expect(page.get_by_test_id("uc-run")).to_be_enabled(timeout=10000)
    shot(page, "e6c_uniform_conditioning")
    page.get_by_test_id("uc-run").click()
    curve = page.get_by_test_id("bm-uc-curve")
    expect(curve).to_be_visible(timeout=120000)
    assert curve.locator("tbody tr").count() == 3
    ucm = next(d for d in c.get(f"/api/projects/{pid}/datasets").json() if d["kind"] == "block_model"
               and d["metadata"]["block_model"].get("uc"))["metadata"]["block_model"]["uc"]
    assert ucm["smu_per_panel"] == 400 and 0 < ucm["s"] <= ucm["r"] <= 1
    t = [r["tonnage"] for r in ucm["curve"]]
    assert t[0] >= t[1] >= t[2]
    # collocated co-kriging with a secondary variable known at every block: here the Au panels field, through the UI
    page.get_by_test_id("bh-krige").click()
    page.get_by_test_id("bm-secondary").select_option(label="Block model: Au panels")
    expect(page.get_by_test_id("bm-sec-field")).to_have_value("estimate")
    expect(page.get_by_test_id("bm-bs-0")).to_have_value("100")  # the blocks of the secondary model
    expect(page.get_by_test_id("bm-bs-0")).to_be_disabled()
    page.get_by_test_id("bm-name").fill("Au collocated")
    page.get_by_test_id("bm-min").fill("3")
    expect(page.get_by_test_id("bm-run")).to_contain_text("Co-krige")
    expect(page.get_by_test_id("bm-run")).to_be_enabled(timeout=10000)
    shot(page, "e6d_collocated_cokriging")
    page.get_by_test_id("bm-run").click()
    card = page.get_by_test_id("bm-Au collocated")
    expect(card.get_by_test_id("bm-stats")).to_contain_text("ρ =", timeout=120000)
    co = next(d for d in c.get(f"/api/projects/{pid}/datasets").json() if d["name"] == "Au collocated")["metadata"]["block_model"]
    assert co["collocated"]["support"] == "block" and co["block_size"] == [100.0, 100.0, 20.0] and 0 < co["collocated"]["rho"] < 1


def test_indicator_kriging_workflow(page: Page):
    """An indicator variogram made in the variography dialog, then multiple-indicator kriging into a block model."""
    import httpx

    name = f"E2E indicator kriging {int(time.time())}"
    pid = _api_seed_assay_project(name)
    c = httpx.Client(base_url=URL, timeout=120)
    bh = next(d for d in c.get(f"/api/projects/{pid}/datasets").json() if d["kind"] == "boreholes")
    job = c.post(f"/api/projects/{pid}/jobs", json={"operation": "borehole.composite", "inputs": {"boreholes": bh["id"]}, "parameters": {
        "table": "assay", "output_table": "comp_4m", "fields": [{"name": "Au_ppm"}], "length": 4}}).raise_for_status().json()
    for _ in range(120):
        if c.get(f"/api/jobs/{job['id']}").json()["status"] in ("succeeded", "failed"):
            break
        time.sleep(0.5)
    src = {"table": "comp_4m", "field": "Au_ppm"}
    d = c.get(f"/api/datasets/{bh['id']}/boreholes/stats", params=src).json()["groups"]["All"]["describe"]
    t25, t50, t75 = (float(f"{d[k]:.3g}") for k in ("p25", "p50", "p75"))
    for t in (t25, t75):  # two thresholds through the API; the median one is made in the dialog
        p_ = 0.25 if t == t25 else 0.75
        c.post(f"/api/projects/{pid}/variograms", json={
            "name": f"Au ≤ {t:g} indicator", "dataset_id": bh["id"], "source": {**src, "indicator_threshold": t},
            "model": {"nugget": 0.3 * p_ * (1 - p_), "structures": [{"type": "spherical", "sill": 0.7 * p_ * (1 - p_), "ranges": [300, 300, 60]}],
                      "azimuth": 0, "dip": 0, "rake": 0}, "experimental": {}, "fit": None}).raise_for_status()
    open_app(page)
    page.locator(".project-open", has_text=name).click()
    expect(page.get_by_test_id("project-title")).to_contain_text(name)
    page.get_by_test_id("menu-drillholes").click()
    page.get_by_test_id("menu-bh-panel").click()
    page.get_by_test_id("bh-vario").click()
    expect(page.get_by_test_id("vg-table")).to_have_value("comp_4m")
    page.get_by_test_id("vg-domtable").select_option("")  # all composites, like the two saved through the API
    page.get_by_test_id("vg-indicator").fill(f"{t50:g}")
    expect(page.get_by_test_id("vg-name")).to_have_value(f"Au_ppm ≤ {t50:g} indicator")
    page.get_by_test_id("vg-dir-2-angle_tol").fill("45")  # down-hole pairs: enough per lag to fit
    page.get_by_test_id("vg-compute").click()
    expect(page.get_by_test_id("vg-indicator-note")).to_contain_text("proportion below 0.", timeout=20000)
    expect(page.locator("[data-testid='vg-plot-minor'] text", has_text="(ppm")).to_have_count(0)  # indicators: no unit
    page.get_by_test_id("vg-fit").click()
    expect(page.get_by_test_id("vg-fit-info")).to_contain_text("weighted RMSE", timeout=20000)
    page.get_by_test_id("vg-save").click()
    expect(page.get_by_test_id("vg-saved")).to_contain_text("v1", timeout=10000)
    saved = {v["name"]: v for v in c.get(f"/api/projects/{pid}/variograms").json()}
    assert saved[f"Au_ppm ≤ {t50:g} indicator"]["source"]["indicator_threshold"] == pytest.approx(t50)
    page.get_by_test_id("vg-dialog").locator("button[aria-label='Close']").first.click()
    # multiple-indicator kriging: the three indicator variograms of the same data are picked
    page.get_by_test_id("bh-ik").click()
    expect(page.get_by_test_id("ik-dialog")).to_be_visible()
    expect(page.get_by_test_id("ik-summary")).to_contain_text("3 thresholds", timeout=10000)
    assert page.get_by_test_id("ik-variograms").locator("input:checked").count() == 3
    for i, v in enumerate(("50", "50", "20")):
        page.get_by_test_id(f"ik-bs-{i}").fill(v)
    page.get_by_test_id("ik-name").fill("Au MIK")
    expect(page.get_by_test_id("ik-run")).to_be_enabled(timeout=10000)
    shot(page, "21c_indicator_kriging_dialog")
    page.get_by_test_id("ik-run").click()
    card = page.get_by_test_id("bm-Au MIK")
    expect(card.get_by_test_id("bm-stats")).to_contain_text("E-type mean", timeout=120000)
    expect(card.get_by_test_id("bm-ik-curve")).to_contain_text(f"Above {t25:g}")
    card.get_by_test_id("bm-open-view").click()
    expect(page.get_by_test_id("bm-count")).to_contain_text("blocks shown", timeout=20000)
    page.get_by_test_id("bm-field").select_option("p_above_3")
    expect(page.get_by_test_id("bm-legend")).to_contain_text(f"Proportion of the block above {t75:g}")
    expect(page.get_by_test_id("bm-cutoff")).to_contain_text("indicator kriging")
    shot(page, "e6b_indicator_block_model")
    bm = next(d for d in c.get(f"/api/projects/{pid}/datasets").json() if d["kind"] == "block_model")
    meta = bm["metadata"]["block_model"]
    assert meta["indicator"]["thresholds"] == [t25, t50, t75] and meta["indicator"]["variant"] == "multiple"
    # change of support of the local distributions: 10 × 10 × 5 m SMUs, with a variogram of the grades
    page.get_by_test_id("bm-viewer").get_by_role("button", name="Close").click()
    c.post(f"/api/projects/{pid}/variograms", json={
        "name": "Au grade", "dataset_id": bh["id"], "source": src, "experimental": {}, "fit": None,
        "model": {"nugget": 0.0002, "structures": [{"type": "spherical", "sill": 0.0008, "ranges": [300, 300, 60]}],
                  "azimuth": 0, "dip": 0, "rake": 0}}).raise_for_status()
    card.get_by_test_id("bm-open-iks").click()
    expect(page.get_by_test_id("iks-dialog")).to_be_visible()
    expect(page.get_by_test_id("iks-variogram")).to_contain_text("Au grade v1")
    assert page.get_by_test_id("iks-variogram").locator("option").count() == 1  # the indicator variograms are not offered
    for i, v in enumerate(("10", "10", "5")):
        page.get_by_test_id(f"iks-smu-{i}").fill(v)
    expect(page.get_by_test_id("iks-smu-summary")).to_contain_text("100 SMUs per panel")
    expect(page.get_by_test_id("iks-cutoffs")).to_have_value(f"{t25:g}, {t50:g}, {t75:g}")
    expect(page.get_by_test_id("iks-run")).to_be_enabled(timeout=10000)
    shot(page, "e6d_indicator_smu_support")
    page.get_by_test_id("iks-run").click()
    smu = page.get_by_test_id("bm-Au MIK — SMU support").get_by_test_id("bm-smu-curve")
    expect(smu).to_be_visible(timeout=120000)
    assert smu.locator("tbody tr").count() == 3
    sm = next(d for d in c.get(f"/api/projects/{pid}/datasets").json() if d["kind"] == "block_model"
              and d["metadata"]["block_model"].get("smu_support"))["metadata"]["block_model"]["smu_support"]
    assert 0 < sm["f"] < 1 and sm["cutoffs"] == [t25, t50, t75]


def test_cokriging_workflow(page: Page):
    """Direct and cross variograms of Au and Cu, Goulard–Voltz fit, save, then co-kriging into a block model."""
    import httpx

    name = f"E2E co-kriging {int(time.time())}"
    pid = _api_seed_assay_project(name)
    c = httpx.Client(base_url=URL, timeout=120)
    bh = next(d for d in c.get(f"/api/projects/{pid}/datasets").json() if d["kind"] == "boreholes")
    job = c.post(f"/api/projects/{pid}/jobs", json={"operation": "borehole.composite", "inputs": {"boreholes": bh["id"]}, "parameters": {
        "table": "assay", "output_table": "comp_4m", "fields": [{"name": "Au_ppm"}, {"name": "Cu_ppm"}], "length": 4}}).raise_for_status().json()
    for _ in range(120):
        if c.get(f"/api/jobs/{job['id']}").json()["status"] in ("succeeded", "failed"):
            break
        time.sleep(0.5)
    open_app(page)
    page.locator(".project-open", has_text=name).click()
    expect(page.get_by_test_id("project-title")).to_contain_text(name)
    page.get_by_test_id("menu-drillholes").click()
    page.get_by_test_id("menu-bh-panel").click()
    page.get_by_test_id("bh-coreg").click()
    expect(page.get_by_test_id("coreg-table")).to_have_value("comp_4m")
    page.get_by_test_id("coreg-f1").select_option("Au_ppm")
    page.get_by_test_id("coreg-f2").select_option("Cu_ppm")
    page.get_by_test_id("coreg-lag").fill("8")
    page.get_by_test_id("coreg-compute").click()
    expect(page.get_by_test_id("coreg-data")).to_contain_text("intervals with both", timeout=30000)
    expect(page.get_by_test_id("coreg-plot-0,1-0")).to_be_visible()
    for k, v in enumerate(("150", "150", "30")):
        page.get_by_test_id(f"coreg-s0-r{k}").fill(v)
    page.get_by_test_id("coreg-fit").click()
    expect(page.get_by_test_id("coreg-fit-info")).to_contain_text("positive semi-definite", timeout=20000)
    assert page.get_by_test_id("coreg-plot-0,1-0").locator("polyline").count() == 1  # the fitted cross model is drawn
    shot(page, "21d_coregionalisation")
    page.get_by_test_id("coreg-save").click()
    expect(page.get_by_test_id("coreg-saved")).to_contain_text("v1", timeout=10000)
    lm = [v for v in c.get(f"/api/projects/{pid}/variograms").json() if v["model"].get("kind") == "lmc"]
    assert len(lm) == 1 and lm[0]["source"]["secondary_field"] == "Cu_ppm"
    page.get_by_test_id("coreg-dialog").locator("button[aria-label='Close']").first.click()
    # the variography dialog does not list the coregionalisation among single-variable models
    page.get_by_test_id("bh-cok").click()
    expect(page.get_by_test_id("cok-summary")).to_contain_text("Estimates Au_ppm", timeout=10000)
    for i, v in enumerate(("50", "50", "20")):
        page.get_by_test_id(f"cok-bs-{i}").fill(v)
    page.get_by_test_id("cok-name").fill("Au CoK")
    expect(page.get_by_test_id("cok-run")).to_be_enabled(timeout=10000)
    page.get_by_test_id("cok-run").click()
    card = page.get_by_test_id("bm-Au CoK")
    expect(card.get_by_test_id("bm-stats")).to_contain_text("variance reduced by", timeout=120000)
    card.get_by_test_id("bm-open-view").click()
    expect(page.get_by_test_id("bm-count")).to_contain_text("blocks shown", timeout=20000)
    page.get_by_test_id("bm-field").select_option("variance_reduction")
    expect(page.get_by_test_id("bm-legend")).to_contain_text("Variance reduction from the secondary")
    shot(page, "e6c_cokriging_block_model")
    bm = next(d for d in c.get(f"/api/projects/{pid}/datasets").json() if d["kind"] == "block_model")
    meta = bm["metadata"]["block_model"]
    assert meta["cokriging"]["secondary_field"] == "Cu_ppm" and meta["method"] == "ock"
    page.keyboard.press("Escape")


def test_bulk_edit_and_revert_workflow(page: Page):
    """Replace a lithology code in every hole (preview, reason, apply), then undo it for one hole from the history."""
    import httpx

    name = f"E2E bulk edit {int(time.time())}"
    pid = _api_seed_assay_project(name)
    c = httpx.Client(base_url=URL, timeout=120)
    bh = next(d for d in c.get(f"/api/projects/{pid}/datasets").json() if d["kind"] == "boreholes")

    def lith(hole):
        return [r["properties"].get("LITH") for r in c.get(f"/api/datasets/{bh['id']}/boreholes/holes/{hole}").json()["intervals"]["lithology"]]

    before = lith("SYN-DH-01")
    before2 = lith("SYN-DH-02")
    assert "mica schist" in before
    open_app(page)
    page.locator(".project-open", has_text=name).click()
    expect(page.get_by_test_id("project-title")).to_contain_text(name)
    page.get_by_test_id("menu-drillholes").click()
    page.get_by_test_id("menu-bh-panel").click()
    page.get_by_test_id("bh-bulk").click()
    page.get_by_test_id("bulk-table").select_option("lithology")
    page.get_by_test_id("bulk-kind").select_option("replace")
    page.get_by_test_id("bulk-field").select_option("LITH")
    page.get_by_test_id("bulk-old").fill("mica schist")
    page.get_by_test_id("bulk-value").fill("mica-schist")
    page.get_by_test_id("bulk-preview").click()
    expect(page.get_by_test_id("bulk-result")).to_contain_text("rows would change", timeout=20000)
    expect(page.get_by_test_id("bulk-holes-table")).to_contain_text("SYN-DH-01")
    expect(page.get_by_test_id("bulk-apply")).to_be_disabled()  # a reason is required
    page.get_by_test_id("bulk-reason").fill("Codes harmonised with the logging dictionary")
    shot(page, "e7_bulk_edit_preview")
    page.get_by_test_id("bulk-apply").click()
    expect(page.get_by_test_id("bulk-done")).to_contain_text("rows changed", timeout=60000)
    after = lith("SYN-DH-01")
    assert "mica schist" not in after and after.count("mica-schist") == before.count("mica schist")
    page.get_by_test_id("bulk-dialog").locator("button[aria-label='Close']").first.click()
    # undo it for one hole from the dataset's edit history
    page.get_by_test_id("bh-history").click()
    page.get_by_test_id("bhh-hole").select_option("SYN-DH-01")
    page.get_by_test_id("bhh-undo-SYN-DH-01-1").click()
    expect(page.get_by_test_id("bhh-confirm")).to_contain_text("revision 0")
    page.get_by_test_id("bhh-reason").fill("Keep the original code in this hole")
    page.get_by_test_id("bhh-revert").click()
    expect(page.get_by_test_id("bhh-msg")).to_contain_text("back to revision 0", timeout=60000)
    expect(page.get_by_test_id("bhh-table")).to_contain_text("Reverted to revision 0")
    shot(page, "e7b_edit_history_revert")
    assert lith("SYN-DH-01") == before
    assert lith("SYN-DH-02") == ["mica-schist" if x == "mica schist" else x for x in before2]  # the other holes keep the bulk edit
    page.keyboard.press("Escape")


def _synthetic_ogc_server():
    """A SYNTHETIC WMS + WFS on 127.0.0.1 (the desktop / single-user backend may reach local servers)."""
    import json as _json
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from typing import ClassVar
    from urllib.parse import parse_qs, urlsplit

    wms = """<?xml version="1.0"?><WMS_Capabilities version="1.3.0" xmlns="http://www.opengis.net/wms"
 xmlns:xlink="http://www.w3.org/1999/xlink"><Service><Name>WMS</Name><Title>Synthetic E2E service</Title></Service>
 <Capability><Request><GetMap><Format>image/png</Format><DCPType><HTTP><Get><OnlineResource xlink:href="{b}/ows?"/></Get>
 </HTTP></DCPType></GetMap><GetFeatureInfo><Format>text/html</Format><Format>application/json</Format><DCPType><HTTP><Get>
 <OnlineResource xlink:href="{b}/ows?"/></Get></HTTP></DCPType></GetFeatureInfo></Request><Layer><Title>Root</Title><CRS>EPSG:3857</CRS>
 <Layer queryable="1"><Name>geo:units</Name><Title>Synthetic geological units</Title>
 <EX_GeographicBoundingBox><westBoundLongitude>-45.2</westBoundLongitude><eastBoundLongitude>-44.8</eastBoundLongitude>
 <southBoundLatitude>-23.2</southBoundLatitude><northBoundLatitude>-22.8</northBoundLatitude></EX_GeographicBoundingBox>
 </Layer></Layer></Capability></WMS_Capabilities>"""
    wfs = """<?xml version="1.0"?><wfs:WFS_Capabilities version="2.0.0" xmlns:wfs="http://www.opengis.net/wfs/2.0"
 xmlns:ows="http://www.opengis.net/ows/1.1" xmlns:xlink="http://www.w3.org/1999/xlink">
 <ows:ServiceIdentification><ows:Title>Synthetic E2E WFS</ows:Title></ows:ServiceIdentification>
 <ows:OperationsMetadata><ows:Operation name="GetFeature"><ows:DCP><ows:HTTP><ows:Get xlink:href="{b}/ows?"/></ows:HTTP>
 </ows:DCP><ows:Parameter name="outputFormat"><ows:AllowedValues><ows:Value>application/json</ows:Value></ows:AllowedValues>
 </ows:Parameter></ows:Operation></ows:OperationsMetadata><wfs:FeatureTypeList><wfs:FeatureType><wfs:Name>geo:outcrops</wfs:Name>
 <wfs:Title>Synthetic outcrops</wfs:Title><wfs:DefaultCRS>urn:ogc:def:crs:EPSG::4326</wfs:DefaultCRS></wfs:FeatureType>
 </wfs:FeatureTypeList></wfs:WFS_Capabilities>"""
    feats = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "id": i, "geometry": {"type": "Point", "coordinates": [-45 + 0.01 * i, -23 + 0.01 * i]},
         "properties": {"station": f"OC-{i:02d}", "lith": "granite"}} for i in range(12)]}
    png = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                        "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")

    class H(BaseHTTPRequestHandler):
        info: ClassVar[list[dict]] = []

        def log_message(self, *a):
            pass

        def do_GET(self):  # noqa: N802
            q = {k.lower(): v[0] for k, v in parse_qs(urlsplit(self.path).query).items()}
            b = f"http://127.0.0.1:{srv.server_port}"
            if q.get("request") == "GetCapabilities":
                body, ctype = (wfs if q.get("service", "").upper() == "WFS" else wms).replace("{b}", b).encode(), "text/xml"
            elif q.get("request") == "GetFeature":
                body, ctype = _json.dumps(feats).encode(), "application/json"
            elif q.get("request") == "GetMap":
                body, ctype = png, "image/png"
            elif q.get("request") == "GetFeatureInfo":
                H.info.append(q)
                body = _json.dumps({"type": "FeatureCollection", "features": [{"type": "Feature", "id": "units.7",
                                    "geometry": None, "properties": {"UNIT": "Granito sintético", "AGE_MA": 612.5}}]})
                body, ctype = body.encode(), "application/json"
            else:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    srv.info = H.info
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_port}/ows"


def test_ogc_services_workflow(page: Page):
    """Connect to a (synthetic) WMS, add a layer from its capabilities, save the connection; connect to a WFS and
    import features; the connection and the service layer survive save and reload."""
    srv, base = _synthetic_ogc_server()
    try:
        name = f"E2E OGC {int(time.time())}"
        open_app(page)
        page.get_by_test_id("new-project-name").fill(name)
        pick_crs(page, ".start .crs-picker", "EPSG:31983")
        page.get_by_test_id("create-project").click()
        expect(page.get_by_test_id("project-title")).to_contain_text(name)

        page.get_by_test_id("menu-layer").click()
        page.get_by_test_id("menu-ogc").click()
        dlg = page.get_by_test_id("ogc-dialog")
        page.get_by_test_id("ogc-url").fill(base + "?SERVICE=WMS")
        page.get_by_test_id("ogc-connect").click()
        expect(dlg).to_contain_text("Synthetic E2E service")
        expect(page.get_by_test_id("ogc-detail")).to_contain_text("Synthetic geological units")  # single layer: selected
        expect(page.get_by_test_id("ogc-detail")).to_contain_text("-45.200, -23.200, -44.800, -22.800")
        dlg.get_by_role("button", name="Save").click()
        expect(dlg).to_contain_text("Saved:")
        page.get_by_test_id("ogc-add").click()
        expect(page.get_by_test_id("layer-tree")).to_contain_text("Synthetic geological units")

        # Identify on the WMS layer: GetFeatureInfo at the clicked point
        page.keyboard.press("Escape")
        page.evaluate("() => window.__tfMap.jumpTo({ center: [-45, -23], zoom: 12, bearing: 30 })")
        page.get_by_test_id("tb-identify").click()
        pt = page.evaluate("() => { const p = window.__tfMap.project([-45, -23]); return [p.x, p.y]; }")
        box = page.get_by_test_id("map").bounding_box()
        page.mouse.click(box["x"] + pt[0], box["y"] + pt[1])
        expect(page.get_by_test_id("identify-wms")).to_contain_text("Granito sintético")
        expect(page.get_by_test_id("identify-wms")).to_contain_text("application/json")
        q = srv.info[-1]
        assert q["query_layers"] == "geo:units" and q["crs"] == "EPSG:3857" and q["info_format"] == "application/json"
        bb = [float(v) for v in q["bbox"].split(",")]
        res = (bb[2] - bb[0]) / int(q["width"])
        cx, cy = bb[0] + (int(q["i"]) + 0.5) * res, bb[3] - (int(q["j"]) + 0.5) * res
        # the queried pixel centre is the clicked point (-45, -23) in EPSG:3857, to within a map pixel
        assert abs(cx - -5009377.0857) < 2 * res and abs(cy - -2632018.6376) < 2 * res, (cx, cy, res)
        shot(page, "18b_wms_identify")

        page.get_by_test_id("menu-layer").click()
        page.get_by_test_id("menu-ogc").click()
        page.get_by_test_id("ogc-url").fill(base + "?SERVICE=WFS")
        page.get_by_test_id("ogc-connect").click()
        expect(page.get_by_test_id("ogc-detail")).to_contain_text("Synthetic outcrops")
        page.get_by_test_id("ogc-dialog").get_by_role("checkbox").first.uncheck()  # whole layer, not the view
        page.get_by_test_id("ogc-import").click()
        expect(page.get_by_test_id("layer-tree")).to_contain_text("Synthetic outcrops", timeout=60000)
        shot(page, "18_ogc_services")
        page.keyboard.press("Escape")

        page.get_by_test_id("tb-save").click()
        page.wait_for_timeout(800)
        open_app(page)
        page.locator(".project-open", has_text=name).click()
        expect(page.get_by_test_id("layer-tree")).to_contain_text("Synthetic geological units")
        expect(page.get_by_test_id("layer-tree")).to_contain_text("Synthetic outcrops")
        page.get_by_test_id("menu-layer").click()
        page.get_by_test_id("menu-ogc").click()
        expect(page.get_by_test_id("ogc-dialog")).to_contain_text("Synthetic E2E service (WMS)")  # saved connection
    finally:
        srv.shutdown()


def _protected_and_vector_server(tmp: Path):
    """SYNTHETIC services: a WMTS on a UTM zone 23S grid behind HTTP Basic authentication (user geo, password
    e2e-secret-77), and an OGC API with vector tiles written by GDAL's MVT driver (two made-up units and a fault)."""
    import base64 as _b64
    import io
    import json as _json
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from typing import ClassVar

    import geopandas as gpd
    import numpy as np
    import pyogrio
    from PIL import Image
    from shapely.geometry import LineString, Polygon

    opts = {"MINZOOM": "6", "MAXZOOM": "6", "COMPRESS": "NO", "FORMAT": "DIRECTORY"}
    units = gpd.GeoDataFrame({"unit": ["Granite (synthetic)", "Schist (synthetic)"]}, crs=4326, geometry=[
        Polygon([(-45.2, -23.2), (-44.9, -23.2), (-44.9, -22.9), (-45.2, -22.9)]),
        Polygon([(-44.9, -23.2), (-44.8, -23.2), (-44.8, -22.9), (-44.9, -22.9)])])
    faults = gpd.GeoDataFrame({"name": ["F1"]}, crs=4326, geometry=[LineString([(-45.1, -23.1), (-44.85, -22.95)])])
    pyogrio.write_dataframe(units, tmp / "u", driver="MVT", layer="units", dataset_options=opts)
    pyogrio.write_dataframe(faults, tmp / "f", driver="MVT", layer="faults", dataset_options=opts)
    mvt = {}
    for f in (tmp / "u").rglob("*.pbf"):
        other = tmp / "f" / f.relative_to(tmp / "u")
        mvt[str(f.relative_to(tmp / "u"))] = f.read_bytes() + (other.read_bytes() if other.exists() else b"")

    auth_ok = "Basic " + _b64.b64encode(b"geo:e2e-secret-77").decode()
    res = [512.0, 128.0, 32.0, 8.0]
    caps = ("""<?xml version="1.0"?><Capabilities xmlns="http://www.opengis.net/wmts/1.0" xmlns:ows="http://www.opengis.net/ows/1.1"
 version="1.0.0"><ows:ServiceIdentification><ows:Title>Protected UTM WMTS (synthetic)</ows:Title></ows:ServiceIdentification>
 <Contents><Layer><ows:Title>Survey grid UTM 23S</ows:Title><ows:Identifier>survey</ows:Identifier>
 <ows:WGS84BoundingBox><ows:LowerCorner>-46 -24</ows:LowerCorner><ows:UpperCorner>-44 -22</ows:UpperCorner></ows:WGS84BoundingBox>
 <Style isDefault="true"><ows:Identifier>default</ows:Identifier></Style><Format>image/png</Format>
 <TileMatrixSetLink><TileMatrixSet>utm23s</TileMatrixSet></TileMatrixSetLink>
 <ResourceURL format="image/png" resourceType="tile" template="{b}/wmts/t/{TileMatrix}/{TileRow}/{TileCol}.png"/></Layer>
 <TileMatrixSet><ows:Identifier>utm23s</ows:Identifier><ows:SupportedCRS>urn:ogc:def:crs:EPSG::31983</ows:SupportedCRS>"""
            + "".join(f"""<TileMatrix><ows:Identifier>{i}</ows:Identifier><ScaleDenominator>{r / 0.00028!r}</ScaleDenominator>
 <TopLeftCorner>100000 7600000</TopLeftCorner><TileWidth>256</TileWidth><TileHeight>256</TileHeight>
 <MatrixWidth>{4 ** (i + 1)}</MatrixWidth><MatrixHeight>{4 ** (i + 1)}</MatrixHeight></TileMatrix>""" for i, r in enumerate(res))
            + "</TileMatrixSet></Contents></Capabilities>")

    def utm_tile(lvl: int, row: int, col: int) -> bytes:
        r = res[lvl]
        j, i = np.mgrid[0:256, 0:256]
        e = 100000 + (col * 256 + i + 0.5) * r
        n = 7600000 - (row * 256 + j + 0.5) * r
        grid = ((np.floor(e / 10000) + np.floor(n / 10000)) % 2).astype(bool)  # 10 km UTM checkerboard
        img = np.zeros((256, 256, 4), np.uint8)
        img[...] = (230, 196, 120, 170)
        img[grid] = (150, 110, 60, 170)
        buf = io.BytesIO()
        Image.fromarray(img, "RGBA").save(buf, "PNG")
        return buf.getvalue()

    class H(BaseHTTPRequestHandler):
        seen: ClassVar[list[tuple[str, bool]]] = []

        def log_message(self, *a):
            pass

        def _send(self, body: bytes, ctype: str, status: int = 200, extra: dict | None = None):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):  # noqa: N802
            from urllib.parse import urlsplit
            path = urlsplit(self.path).path
            b = f"http://127.0.0.1:{srv.server_port}"
            if path.startswith("/wmts"):
                ok = self.headers.get("Authorization") == auth_ok
                H.seen.append((path, ok))
                if not ok:
                    return self._send(b"Unauthorized", "text/plain", 401, {"WWW-Authenticate": 'Basic realm="survey"'})
                if path == "/wmts":
                    return self._send(caps.replace("{b}", b).encode(), "application/xml")
                lvl, row, col = path[len("/wmts/t/"):-4].split("/")
                return self._send(utm_tile(int(lvl), int(row), int(col)), "image/png")
            tms = "http://www.opengis.net/def/tilematrixset/OGC/1.0/WebMercatorQuad"
            if path == "/api":
                return self._send(_json.dumps({"title": "Synthetic vector tiles", "links": [
                    {"rel": "data", "href": f"{b}/api/collections"}]}).encode(), "application/json")
            if path == "/api/collections":
                return self._send(_json.dumps({"collections": [{"id": "geology", "title": "Geology vector tiles (synthetic)",
                    "extent": {"spatial": {"bbox": [[-45.2, -23.2, -44.8, -22.9]]}}, "links": [
                    {"rel": "http://www.opengis.net/def/rel/ogc/1.0/tilesets-vector", "href": f"{b}/api/collections/geology/tiles"}]}]}).encode(),
                    "application/json")
            if path == "/api/collections/geology/tiles":
                return self._send(_json.dumps({"tilesets": [{"dataType": "vector", "tileMatrixSetURI": tms,
                    "tileMatrixSetLimits": [{"tileMatrix": "6"}], "links": [{"rel": "item", "type": "application/vnd.mapbox-vector-tile",
                    "href": f"{b}/mvt/{{tileMatrix}}/{{tileRow}}/{{tileCol}}"}]}]}).encode(), "application/json")
            if path.startswith("/mvt/"):
                z, row, col = path.split("/")[2:5]
                data = mvt.get(f"{z}/{col}/{row}.pbf")
                if data is None:
                    return self._send(b"", "application/vnd.mapbox-vector-tile", 404)
                return self._send(data, "application/vnd.mapbox-vector-tile", 200, {"Access-Control-Allow-Origin": "*"})
            self._send(b"", "text/plain", 404)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    srv.seen = H.seen
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_port}"


def test_authenticated_reprojected_and_vector_services(page: Page, tmp_path):
    """A WMTS behind HTTP Basic on a UTM grid: refused without a credential; with one saved (encrypted on the server)
    its tiles are reprojected to Web Mercator by the server, and the browser never contacts the service nor sees the
    password. An OGC API collection served as vector tiles is drawn per source layer and identified."""
    srv, base = _protected_and_vector_server(tmp_path)
    browser_hits: list[str] = []
    page.on("request", lambda r: browser_hits.append(r.url) if r.url.startswith(base) else None)
    try:
        name = f"E2E services {int(time.time())}"
        open_app(page)
        page.get_by_test_id("new-project-name").fill(name)
        pick_crs(page, ".start .crs-picker", "EPSG:31983")
        page.get_by_test_id("create-project").click()
        expect(page.get_by_test_id("project-title")).to_contain_text(name)

        page.get_by_test_id("menu-layer").click()
        page.get_by_test_id("menu-ogc").click()
        dlg = page.get_by_test_id("ogc-dialog")
        page.get_by_test_id("ogc-url").fill(base + "/wmts")
        page.get_by_test_id("ogc-connect").click()
        expect(page.get_by_test_id("ogc-error")).to_contain_text("requires authentication")

        page.get_by_test_id("ogc-credential").select_option("+")
        form = page.get_by_test_id("ogc-credential-form")
        expect(form).to_contain_text(base)  # sent only to this origin
        form.get_by_role("textbox").first.fill("Survey server")
        page.get_by_test_id("ogc-cred-user").fill("geo")
        page.get_by_test_id("ogc-cred-secret").fill("e2e-secret-77")
        page.get_by_test_id("ogc-cred-save").click()
        expect(page.get_by_test_id("ogc-credential")).to_contain_text("Survey server")
        page.get_by_test_id("ogc-connect").click()
        expect(page.get_by_test_id("ogc-detail")).to_contain_text("Survey grid UTM 23S")
        expect(page.get_by_test_id("ogc-detail")).to_contain_text("reprojected to Web Mercator")
        dlg.get_by_role("button", name="Save").click()
        shot(page, "18c_ogc_credential")
        page.get_by_test_id("ogc-add").click()
        expect(page.get_by_test_id("layer-tree")).to_contain_text("Survey grid UTM 23S")
        page.keyboard.press("Escape")
        page.evaluate("() => window.__tfMap.jumpTo({ center: [-45.0, -23.05], zoom: 10, bearing: 0 })")
        page.wait_for_function("() => window.__tfMap.areTilesLoaded()", timeout=60000)
        tiles = [p for p, ok in srv.seen if p.startswith("/wmts/t/")]
        assert tiles and all(ok for p, ok in srv.seen if p.startswith("/wmts/t/")), srv.seen[-5:]

        # Vector tiles from an OGC API collection
        page.get_by_test_id("menu-layer").click()
        page.get_by_test_id("menu-ogc").click()
        page.get_by_test_id("ogc-credential").select_option("")
        page.get_by_test_id("ogc-url").fill(base + "/api")
        page.get_by_test_id("ogc-connect").click()
        expect(page.get_by_test_id("ogc-detail")).to_contain_text("Geology vector tiles (synthetic)")
        page.get_by_test_id("ogc-add-vector").click()
        expect(page.get_by_test_id("layer-tree")).to_contain_text("Geology vector tiles (synthetic)")
        page.keyboard.press("Escape")
        page.evaluate("() => window.__tfMap.jumpTo({ center: [-45.0, -23.05], zoom: 10, bearing: 0 })")
        page.wait_for_function("() => window.__tfMap.areTilesLoaded()", timeout=60000)
        shot(page, "18d_reprojected_and_vector_tiles")
        page.get_by_test_id("tb-identify").click()
        pt = page.evaluate("() => { const p = window.__tfMap.project([-45.1, -23.15]); return [p.x, p.y]; }")
        box = page.get_by_test_id("map").bounding_box()
        page.mouse.click(box["x"] + pt[0], box["y"] + pt[1])
        ident = page.get_by_test_id("identify-wms").filter(has_text="Vector tiles")
        expect(ident).to_contain_text("Granite (synthetic)")
        expect(ident).to_contain_text("units")
        page.keyboard.press("Escape")

        # The protected service was reached only by the server; the password never reached the page.
        assert not [u for u in browser_hits if "/wmts" in u], browser_hits[:5]
        html = page.content()
        assert "e2e-secret-77" not in html
        page.get_by_test_id("tb-save").click()
        page.wait_for_timeout(800)
        state = page.evaluate("async () => (await (await fetch('/api/projects')).json())")
        pid = next(p["id"] for p in state if p["name"] == name)
        doc = page.evaluate(f"async () => JSON.stringify(await (await fetch('/api/projects/{pid}')).json())")
        assert "e2e-secret-77" not in doc and "credential_id" in doc
    finally:
        srv.shutdown()


def test_levelling_workflow(page: Page):
    """Base-station record imported as an attribute table (wizard), diurnal correction and tie-line levelling from the
    Processing toolbox, results compared with the known synthetic field."""
    import json as _json

    import httpx
    import numpy as np
    import pandas as pd

    name = f"E2E levelling {int(time.time())}"
    c = httpx.Client(base_url=URL, timeout=120)
    pid = c.post("/api/projects", json={"name": name, "crs": "EPSG:31983"}).raise_for_status().json()["id"]
    f = SAMPLES / "synthetic_mag_levelling_utm23s.csv"
    u = c.post("/api/uploads", files=[("files", (f.name, f.read_bytes()))]).raise_for_status().json()
    sid = c.post(f"/api/projects/{pid}/datasets/import", params={"upload_id": u["upload_id"]},
                 json={"path": u["items"][0]["path"], "x_field": "X", "y_field": "Y", "assign_crs": "EPSG:31983",
                       "name": "Levelling lines (synthetic)"}).raise_for_status().json()["id"]
    c.put(f"/api/datasets/{sid}/geophysics", json={
        "method": "magnetics", "channel": "TMI", "channel_kind": "total_field", "units": "nT", "line_field": "LINE",
        "order_field": "TIME", "data_status": "raw",
        "survey": {"platform": "airborne", "line_spacing_m": 200, "line_direction_deg": 90}}).raise_for_status()
    c.post(f"/api/datasets/{sid}/geophysics/qc", json={}).raise_for_status()

    open_app(page)
    page.locator(".project-open", has_text=name).click()
    expect(page.get_by_test_id("project-title")).to_contain_text(name)

    def base_cfg():
        page.get_by_test_id("no-coords").check()
        expect(page.get_by_test_id("col-x")).to_have_count(0)  # no coordinate columns, no CRS to choose

    summary = import_files(page, [SAMPLES / "synthetic_mag_base_station.csv"], base_cfg)
    assert "synthetic_mag_base_station" in summary
    base = next(d for d in c.get(f"/api/projects/{pid}/datasets").json() if d["name"] == "synthetic_mag_base_station")
    assert base["geometry_type"] == "None" and base["crs"]["origin"] == "attribute_table"

    page.get_by_test_id("tb-processing").click()
    page.get_by_test_id("op-magnetics.diurnal").click()
    page.get_by_test_id("input-survey").select_option(label=page.get_by_test_id("input-survey").locator(
        "option", has_text="Levelling lines").first.inner_text())
    page.get_by_test_id("input-base").select_option(label=page.get_by_test_id("input-base").locator(
        "option", has_text="synthetic_mag_base_station").first.inner_text())
    page.get_by_test_id("param-survey_time_field").fill("TIME")
    page.get_by_test_id("param-base_time_field").fill("TIME")
    page.get_by_test_id("param-base_value_field").fill("BASEMAG")
    page.get_by_test_id("param-max_base_gap").fill("5")
    expect(page.get_by_test_id("run-op")).to_be_enabled(timeout=10000)
    page.get_by_test_id("run-op").click()
    expect(page.get_by_test_id("layer-tree")).to_contain_text("diurnal corrected", timeout=120000)

    page.get_by_text("← all operations").click()
    page.get_by_test_id("op-geophysics.tie_line_levelling").click()
    sel = page.get_by_test_id("input-survey")
    sel.select_option(label=sel.locator("option", has_text="diurnal corrected").first.inner_text())
    expect(page.get_by_test_id("run-op")).to_be_enabled(timeout=10000)
    page.get_by_test_id("run-op").click()
    expect(page.get_by_test_id("layer-tree")).to_contain_text("tie-line crossings", timeout=120000)
    shot(page, "g4_levelling")

    ds = c.get(f"/api/projects/{pid}/datasets").json()
    lev = next(d for d in ds if d["name"].endswith("— levelled"))
    g = lev["metadata"]["geophysics"]
    rec = g["corrections"][-1]
    assert [x["operation"] for x in g["corrections"]] == ["magnetics.diurnal", "geophysics.tie_line_levelling"]
    assert g["corrections"][0]["time_kind"] == "datetime"
    assert rec["tie_lines"] == ["9000", "9010", "9020", "9030"]
    assert rec["crossings"]["after"]["rms"] < rec["crossings"]["before"]["rms"] / 20
    # compare with the known field (formula in the truth file)
    truth = _json.loads((SAMPLES / "synthetic_mag_levelling_truth.json").read_text())
    x0, y0 = truth["x0"], truth["y0"]
    rows, off = [], 0
    while True:
        page_ = c.get(f"/api/datasets/{lev['id']}/features", params={"offset": off, "limit": 5000, "geometry": True}).json()
        rows += page_["features"]
        off += 5000
        if off >= page_["total"]:
            break
    df = pd.DataFrame([{"v": r["properties"]["TMI_DC_LEV"], "X": r["properties"]["X"], "Y": r["properties"]["Y"]} for r in rows]).dropna()
    field = 23500 + 60 * np.exp(-((df.X - x0 - 2200) ** 2 + (df.Y - y0 - 1500) ** 2) / (2 * 450.0**2)) + 0.003 * (df.X - x0)
    raw = pd.DataFrame([{"v": r["properties"]["TMI"], "X": r["properties"]["X"], "Y": r["properties"]["Y"]} for r in rows])
    raw_field = 23500 + 60 * np.exp(-((raw.X - x0 - 2200) ** 2 + (raw.Y - y0 - 1500) ** 2) / (2 * 450.0**2)) + 0.003 * (raw.X - x0)
    assert np.std(raw.v - raw_field) > 3  # nT: the raw data carry diurnal, offsets and drift
    # Exact up to a constant and a gradient along the traverse lines (the documented gauge: the ties keep their
    # regional gradient, which the crossings cannot observe); the gradient left is the tie offsets' own.
    e = (df.v - field).to_numpy()
    a = np.column_stack([np.ones(len(e)), (df.X - x0).to_numpy()])
    coef, *_ = np.linalg.lstsq(a, e, rcond=None)
    assert np.std(e - a @ coef) < 0.05  # noise is 0.02 nT
    ties = truth["lines"]["tie"]
    tie_x = np.array([500.0, 1500.0, 2500.0, 3500.0])
    tie_off = np.array([ties[k]["offset_nT"] for k in ("9000", "9010", "9020", "9030")])
    assert coef[1] == pytest.approx(np.polyfit(tie_x, tie_off, 1)[0], abs=2e-5)

    # IGRF-14 removal from the toolbox, dates per record (ISO date-times), constant height above the ellipsoid
    page.get_by_text("← all operations").click()
    page.get_by_test_id("op-magnetics.igrf_anomaly").click()
    sel = page.get_by_test_id("input-survey")
    sel.select_option(label=sel.locator("option", has_text="— levelled").first.inner_text())
    page.get_by_test_id("param-date_source").select_option("field")
    page.get_by_test_id("param-date_field").fill("TIME")
    page.get_by_test_id("param-height_m").fill("350")
    expect(page.get_by_test_id("run-op")).to_be_enabled(timeout=10000)
    page.get_by_test_id("run-op").click()
    expect(page.get_by_test_id("layer-tree")).to_contain_text("IGRF removed", timeout=120000)
    out = next(d for d in c.get(f"/api/projects/{pid}/datasets").json() if d["name"].endswith("IGRF removed"))
    g = out["metadata"]["geophysics"]
    assert g["channel"] == "TMI_DC_LEV_IGRF" and g["channel_kind"] == "anomaly" and g["field"]["model"].startswith("IGRF-14")
    feats = c.get(f"/api/datasets/{out['id']}/features", params={"offset": 0, "limit": 3, "geometry": True}).json()["features"]
    for ft in feats:
        p_ = ft["properties"]
        lon, lat = ft["geometry"]["coordinates"] if ft["geometry"]["type"] == "Point" else (None, None)
        ref = c.post("/api/geomag/igrf", json={"latitude": lat, "longitude": lon, "height_m": 350,
                                                "date": p_["TIME"]}).json()["field"]["f"]
        assert abs(p_["IGRF_F"] - ref) < 0.01 and abs(p_["TMI_DC_LEV_IGRF"] - (p_["TMI_DC_LEV"] - ref)) < 0.01

    # Micro-levelling of the gridded, levelled survey from the toolbox; line geometry from the registration
    lev_id = lev["id"]
    gj = c.post(f"/api/projects/{pid}/jobs", json={"operation": "geophysics.grid", "inputs": {"survey": lev_id},
                "parameters": {"cell_size": 50, "method": "minimum_curvature"}}).raise_for_status().json()
    for _ in range(240):
        if c.get(f"/api/jobs/{gj['id']}").json()["status"] in ("succeeded", "failed"):
            break
        time.sleep(0.5)
    grid = c.get(f"/api/jobs/{gj['id']}").json()
    assert grid["status"] == "succeeded", grid
    gname = c.get(f"/api/datasets/{grid['output_dataset_ids'][0]}").json()["name"]
    open_app(page)
    page.locator(".project-open", has_text=name).click()
    expect(page.get_by_test_id("project-title")).to_contain_text(name)
    page.wait_for_timeout(1500)
    if page.get_by_role("button", name="Discard").count():  # autosaved layer state from the earlier session
        page.get_by_role("button", name="Discard").click()
    page.get_by_test_id("tb-processing").click()
    page.get_by_test_id("op-geophysics.micro_level").click()
    sel = page.get_by_test_id("input-grid")
    sel.select_option(label=sel.locator("option", has_text=gname).first.inner_text())
    page.get_by_test_id("param-max_correction").fill("5")
    expect(page.get_by_test_id("run-op")).to_be_enabled(timeout=10000)
    page.get_by_test_id("run-op").click()
    expect(page.get_by_test_id("layer-tree")).to_contain_text("micro-levelled (correction)", timeout=120000)
    out = [d for d in c.get(f"/api/projects/{pid}/datasets").json() if "micro-levelled" in d["name"]]
    assert len(out) == 2
    link = next(d for d in out if not d["name"].endswith("(correction)"))["metadata"]["geophysics"]["chain"][-1]
    assert link["parameters"]["line_spacing"] == 200 and link["parameters"]["line_azimuth"] == 90
    assert 0 < link["statistics"]["correction_max_abs"] <= 5

    # ... and back onto the line data
    page.get_by_text("← all operations").click()
    page.get_by_test_id("op-geophysics.micro_level_lines").click()
    page.get_by_test_id("input-survey").select_option(value=lev["id"])
    sel = page.get_by_test_id("input-correction")
    sel.select_option(label=sel.locator("option", has_text="(correction)").first.inner_text())
    expect(page.get_by_test_id("run-op")).to_be_enabled(timeout=10000)
    page.get_by_test_id("run-op").click()
    expect(page.get_by_test_id("layer-tree")).to_contain_text("diurnal corrected — levelled — micro-levelled", timeout=120000)
    mlv = next(d for d in c.get(f"/api/projects/{pid}/datasets").json()
               if d["name"].endswith("diurnal corrected — levelled — micro-levelled"))
    gm = mlv["metadata"]["geophysics"]
    assert gm["channel"] == "TMI_DC_LEV_ML"
    assert [x["operation"] for x in gm["corrections"]][-1] == "geophysics.micro_level_lines"

    # Heading (cloverleaf offsets) and lag corrections from the toolbox, on the diurnal-corrected lines
    dc = next(d for d in c.get(f"/api/projects/{pid}/datasets").json() if d["name"].endswith("diurnal corrected"))
    page.get_by_text("← all operations").click()
    page.get_by_test_id("op-magnetics.heading_correction").click()
    page.get_by_test_id("input-survey").select_option(value=dc["id"])
    page.get_by_test_id("param-headings").fill("0, 90, 180, 270")
    page.get_by_test_id("param-offsets").fill("0.5, 1.5, 0.5, -1.5")
    expect(page.get_by_test_id("run-op")).to_be_enabled(timeout=10000)
    page.get_by_test_id("run-op").click()
    expect(page.get_by_test_id("layer-tree")).to_contain_text("diurnal corrected — heading corrected", timeout=120000)
    hc = next(d for d in c.get(f"/api/projects/{pid}/datasets").json() if d["name"].endswith("heading corrected"))
    hrec = hc["metadata"]["geophysics"]["corrections"][-1]
    assert hc["metadata"]["geophysics"]["channel"] == "TMI_DC_HC" and len(hrec["lines"]) >= 10
    hs, os_ = [0, 90, 180, 270, 360], [0.5, 1.5, 0.5, -1.5, 0.5]
    for ln in hrec["lines"].values():
        assert ln["offset"] == pytest.approx(float(np.interp(ln["heading_deg"], hs, os_)), abs=1e-4)
    page.get_by_text("← all operations").click()
    page.get_by_test_id("op-geophysics.lag_correction").click()
    page.get_by_test_id("input-survey").select_option(value=hc["id"])
    page.get_by_test_id("param-lag_m").fill("20")
    expect(page.get_by_test_id("run-op")).to_be_enabled(timeout=10000)
    page.get_by_test_id("run-op").click()
    expect(page.get_by_test_id("layer-tree")).to_contain_text("heading corrected — lag corrected", timeout=120000)
    lg = next(d for d in c.get(f"/api/projects/{pid}/datasets").json() if d["name"].endswith("lag corrected"))
    lrec = lg["metadata"]["geophysics"]["corrections"][-1]
    assert lg["metadata"]["geophysics"]["channel"] == "TMI_DC_HC_LAG" and lrec["lag_m"] == 20 and lrec["n_blank_at_ends"] > 0



def test_multiple_map_views(page: Page):
    """Additional map views: own layer list, linked / same-centre / independent synchronisation, cursor
    cross-hair, saved with the project."""
    name = f"E2E map views {int(time.time())}"
    page.goto(URL)
    page.get_by_test_id("new-project-name").fill(name)
    pick_crs(page, ".start .crs-picker", "EPSG:31983")
    page.get_by_test_id("create-project").click()
    expect(page.get_by_test_id("project-title")).to_contain_text(name)
    def all_layers():
        for n in ("geological_units", "structural_measurements", "faults"):
            page.get_by_test_id(f"layer-check-{n}").check()

    import_files(page, [SAMPLES / "synthetic_geology_utm23s.gpkg"], all_layers)
    for n in ("geological_units", "structural_measurements", "faults"):
        expect(page.get_by_test_id(f"layer-{n}")).to_be_visible()

    page.get_by_test_id("menu-view").click()
    page.get_by_test_id("menu-add-map-view").click()
    pane = page.get_by_test_id("map-pane-Map 2")
    expect(pane).to_be_visible()
    expect(pane.get_by_test_id("pane-layers-btn")).to_have_text("Layers (3)")
    page.wait_for_function("() => window.__tfPanes && Object.keys(window.__tfPanes).length === 1 && Object.values(window.__tfPanes)[0].loaded()")

    visible_sources = """(m) => [...new Set(m.getStyle().layers.filter((l) => l.id.startsWith('lyr-')
        && (!l.layout || l.layout.visibility !== 'none')).map((l) => l.source))].length"""
    pane_js = "Object.values(window.__tfPanes)[0]"

    # own layer list: only the geological units in the second view; the main map is unchanged
    pane.get_by_test_id("pane-layers-btn").click()
    pane.get_by_test_id("pane-layer-structural_measurements").uncheck()
    pane.get_by_test_id("pane-layer-faults").uncheck()
    expect(pane.get_by_test_id("pane-layers-btn")).to_have_text("Layers (1)")
    pane.get_by_test_id("pane-layers-btn").click()
    page.wait_for_function(f"() => ({visible_sources})({pane_js}) === 1")
    assert page.evaluate(f"() => ({visible_sources})(window.__tfMap)") == 3

    page.get_by_test_id("tb-full-extent").click()
    page.wait_for_timeout(500)

    def cams():
        return page.evaluate(f"""() => {{ const f = (m) => ({{ x: m.getCenter().lng, y: m.getCenter().lat, z: m.getZoom(), b: m.getBearing() }});
            return [f(window.__tfMap), f({pane_js})]; }}""")

    # linked (default): both ways, centre + zoom + rotation
    page.evaluate("() => window.__tfMap.jumpTo({ zoom: window.__tfMap.getZoom() + 0.7, bearing: 15 })")
    m, p = cams()
    assert abs(m["x"] - p["x"]) < 1e-9 and abs(m["y"] - p["y"]) < 1e-9 and abs(m["z"] - p["z"]) < 1e-9 and abs(p["b"] - 15) < 1e-9
    box = pane.get_by_test_id("pane-map").bounding_box()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.mouse.down()
    page.mouse.move(box["x"] + box["width"] / 2 + 80, box["y"] + box["height"] / 2 + 40, steps=8)
    page.mouse.up()
    page.wait_for_timeout(800)  # inertia
    m2, p2 = cams()
    assert abs(m2["x"] - m["x"]) > 1e-6, "dragging the second view did not move the main map"
    assert abs(m2["x"] - p2["x"]) < 1e-9 and abs(m2["y"] - p2["y"]) < 1e-9 and abs(m2["z"] - p2["z"]) < 1e-9

    # cursor cross-hair: the main map's cursor position is shown in the other view
    mb = page.get_by_test_id("map").bounding_box()
    page.mouse.move(mb["x"] + mb["width"] / 2 + 20, mb["y"] + mb["height"] / 2 - 10)
    expect(pane.get_by_test_id("pane-cursor")).to_be_visible()
    shot(page, "mv1_linked_views")

    # same centre: the second view keeps its own scale
    pane.get_by_test_id("pane-sync").select_option("center")
    page.evaluate("() => window.__tfMap.jumpTo({ zoom: window.__tfMap.getZoom() - 1, center: [window.__tfMap.getCenter().lng + 0.002, window.__tfMap.getCenter().lat] })")
    m3, p3 = cams()
    assert abs(m3["x"] - p3["x"]) < 1e-9 and abs(m3["y"] - p3["y"]) < 1e-9
    assert abs((p3["z"] - m3["z"]) - 1) < 1e-6

    # independent: nothing follows
    pane.get_by_test_id("pane-sync").select_option("independent")
    page.evaluate("() => window.__tfMap.jumpTo({ center: [window.__tfMap.getCenter().lng + 0.003, window.__tfMap.getCenter().lat], zoom: window.__tfMap.getZoom() + 0.5 })")
    m4, p4 = cams()
    assert abs(p4["x"] - p3["x"]) < 1e-9 and abs(p4["z"] - p3["z"]) < 1e-9 and abs(m4["x"] - p4["x"]) > 1e-4
    page.evaluate(f"() => {pane_js}.jumpTo({{ zoom: {p4['z']} + 0.25 }})")
    page.wait_for_timeout(300)
    assert abs(cams()[0]["z"] - m4["z"]) < 1e-9

    # saved with the project
    pane.get_by_test_id("pane-name").fill("Units only")
    page.get_by_test_id("tb-save").click()
    expect(page.get_by_test_id("toast-success").last).to_contain_text("saved")
    open_app(page)
    page.locator(".project-open", has_text=name).click()
    pane = page.get_by_test_id("map-pane-Units only")
    expect(pane).to_be_visible()
    expect(pane.get_by_test_id("pane-sync")).to_have_value("independent")
    expect(pane.get_by_test_id("pane-layers-btn")).to_have_text("Layers (1)")
    page.wait_for_function("() => window.__tfPanes && Object.values(window.__tfPanes).length === 1 && Object.values(window.__tfPanes)[0].loaded()")
    assert abs(page.evaluate(f"() => {pane_js}.getZoom()") - (p4["z"] + 0.25)) < 1e-6
    page.wait_for_function(f"() => ({visible_sources})({pane_js}) === 1")
    pane.get_by_test_id("pane-close").click()
    expect(page.locator("[data-testid^='map-pane-']")).to_have_count(0)


def test_demo_project_and_tour(page: Page):
    """The demo project is built from the start screen (the server runs every processing step), opens with its
    guided tour, and every step of the tour shows what it describes."""
    import httpx

    c = httpx.Client(base_url=URL, timeout=60)
    for pr in c.get("/api/projects").json():  # a clean start: the card offers "Build demo project"
        if pr["name"].startswith("DEMO"):
            c.delete(f"/api/projects/{pr['id']}")
    open_app(page)
    card = page.get_by_test_id("demo-card")
    expect(card).to_contain_text("synthetic")
    page.get_by_test_id("demo-build").click()
    expect(page.get_by_test_id("demo-progress")).to_be_visible(timeout=15000)
    shot(page, "t1_demo_building")
    # the demo runs every processing step (with the ERT depth of investigation): ~5 min locally, longer on CI runners
    expect(page.get_by_test_id("project-title")).to_contain_text("DEMO", timeout=1200000)
    if page.get_by_role("button", name="Discard").count():
        page.get_by_role("button", name="Discard").click()
    tour = page.get_by_test_id("tour-panel")
    expect(tour).to_be_visible(timeout=20000)
    expect(page.get_by_test_id("tour-synthetic")).to_contain_text("synthetic")
    st = c.get("/api/demo").json()
    assert st["state"] == "succeeded" and st["step"] == len(st["steps"])

    expects = {  # what each step must open (None: only layers change)
        "map": None, "stereonet": "structural-panel", "drillholes": "bh-panel", "variogram": "vg-dialog", "declustering": "gs-dialog", "indicators": "ik-dialog", "cokriging": "cok-dialog",
        "section": "section-viewer", "fence": "fence-viewer", "model3d": "gm-viewer", "magnetics": "geo-panel", "kriging": "geo-panel",
        "levelling": None, "gravity": None, "ert": "ert-viewer", "radiometrics": None, "seismic": "seis-viewer", "horizons": "seis-viewer",
        "em": "em-viewer", "em1d": "em1d-viewer", "lci": "em1d-viewer", "aem": "em1d-viewer", "hem": "em1d-viewer", "gamma": "gamma-viewer", "lidar": "pc-viewer", "layout": "layout-composer", "history": "layer-props",
    }
    steps = page.locator("[data-testid^='tour-step-']")
    assert steps.count() == len(expects)
    for sid, target in expects.items():
        page.get_by_test_id(f"tour-step-{sid}").click()
        expect(page.get_by_test_id("tour-unavailable")).to_have_count(0)  # every step is available in a fresh demo
        page.get_by_test_id("tour-show").click()
        if target:
            expect(page.get_by_test_id(target)).to_be_visible(timeout=30000)
        page.wait_for_timeout(1500)
        if sid == "declustering":
            expect(page.get_by_test_id("gs-declus-summary")).to_contain_text(re.compile(r"Cell 2[,.\u202f ]?000 m"), timeout=60000)
        if sid == "fence":
            expect(page.get_by_test_id("fence-legend")).to_contain_text("tie between sections", timeout=60000)
            page.wait_for_timeout(1500)
            names = page.evaluate("() => { const n = []; window.__tfFence.traverse((o) => n.push(o.name)); return n; }")
            assert {"panel:A–A′", "panel:B–B′", "terrain-surface"} <= set(names), names[:20]
            assert any(n.startswith("line:A–A′:") for n in names) and any(n.startswith("interval:") for n in names)
            px = page.evaluate("""() => { const c = document.querySelector('[data-testid=fence-canvas] canvas');
                const g = c.getContext('webgl2') || c.getContext('webgl'); const a = new Uint8Array(4 * 64);
                g.readPixels(Math.floor(c.width / 2) - 32, Math.floor(c.height / 2), 64, 1, g.RGBA, g.UNSIGNED_BYTE, a);
                return new Set(Array.from(a)).size; }""")
            assert px > 4, "the fence canvas is blank"
        shot(page, f"t2_tour_{sid}")
        if sid == "indicators":
            expect(page.get_by_test_id("ik-summary")).to_contain_text("3 thresholds", timeout=30000)
        if sid == "cokriging":
            expect(page.get_by_test_id("cok-summary")).to_contain_text("Estimates Au_ppm", timeout=30000)
        if target in ("vg-dialog", "gs-dialog", "ik-dialog", "cok-dialog", "section-viewer", "fence-viewer", "gm-viewer", "ert-viewer", "seis-viewer", "em-viewer", "em1d-viewer", "gamma-viewer", "pc-viewer",
                      "layout-composer", "layer-props"):
            # each window's own close button (some viewers keep Escape for their editing tools)
            page.get_by_test_id(target).locator("button[aria-label='Close'], button[title='Close']").first.click()
            expect(page.get_by_test_id(target)).to_have_count(0, timeout=10000)
    pid = st["project_id"]
    names = {d["name"] for d in c.get(f"/api/projects/{pid}/datasets").json()}
    assert {"TMI kriged 50 m (synthetic)", "Levelled TMI, minimum curvature 50 m (synthetic)", "Lidar DTM 2 m (synthetic)"} <= names
    # Help ▸ Demo tour reopens a closed tour
    page.locator("[data-testid='tour-panel'] .panel-head .icon-btn").click()
    expect(tour).to_have_count(0)
    page.get_by_test_id("menu-help").click()
    page.get_by_test_id("menu-demo-tour").click()
    expect(page.get_by_test_id("tour-panel")).to_be_visible()
