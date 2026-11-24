"""Browser end-to-end test of the main GIS workflow (Playwright + real backend).

Prerequisites: backend running at TERRAFORGE_E2E_URL (default http://127.0.0.1:8000)
serving the built frontend (TERRAFORGE_FRONTEND_DIST). Uses only SYNTHETIC sample data.

Run:  python -m pytest e2e/test_e2e.py -s
"""

from __future__ import annotations

import os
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
        pg.on("dialog", lambda d: d.dismiss())
        yield pg
        assert not errors, f"Uncaught page errors: {errors}"
        browser.close()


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
    page.mouse.click(cx - 120, cy - 80)
    page.mouse.click(cx - 20, cy - 30)
    page.mouse.dblclick(cx + 80, cy - 60)
    expect(page.get_by_test_id("feature-form")).to_be_visible(timeout=10000)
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
    page.reload()
    page.locator(".project-open", has_text=name).click()
    expect(page.get_by_test_id("layer-tree")).to_contain_text("hillshade")
    tree2 = page.get_by_test_id("layer-tree").inner_text()
    assert tree2 == page.get_by_test_id("layer-tree").inner_text()
    for n in ("geological_units", "faults", "hillshade"):
        assert n in tree2
    assert page.locator("[data-testid='layer-geological_units'] .swatch.multi").count() == 1
    shot(page, "08_reopened_project")
