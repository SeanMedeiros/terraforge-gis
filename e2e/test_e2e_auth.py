"""Browser end-to-end test of multi-user mode (TERRAFORGE_AUTH_MODE=local).

Starts its own server on TERRAFORGE_E2E_AUTH_PORT (default 8011) against a separate database
(TERRAFORGE_E2E_AUTH_DATABASE_URL, default .../terraforge_e2e_auth, already migrated) so the single-user E2E
server is not affected. The database's accounts, projects and audit events are wiped at the start.
Run:  python -m pytest e2e/test_e2e_auth.py -s
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "e2e-artifacts"
CHROME = os.environ.get("CHROME_PATH", "/usr/bin/google-chrome")
PORT = int(os.environ.get("TERRAFORGE_E2E_AUTH_PORT", "8011"))
URL = f"http://127.0.0.1:{PORT}"
DB = os.environ.get("TERRAFORGE_E2E_AUTH_DATABASE_URL",
                    "postgresql+psycopg://terraforge:terraforge@localhost:5432/terraforge_e2e_auth")
ADMIN = ("admin@example.org", "e2e-admin-pass-1")
EVE = ("eve@example.org", "e2e-eve-pass-12")


@pytest.fixture(scope="module")
def server():
    from sqlalchemy import create_engine, text

    eng = create_engine(DB)
    with eng.begin() as c:
        c.execute(text("TRUNCATE features, feature_edits, datasets, processing_runs, projects, project_members, "
                       "auth_sessions, users, audit_events CASCADE"))
    eng.dispose()
    env = {**os.environ, "TERRAFORGE_DATABASE_URL": DB, "TERRAFORGE_AUTH_MODE": "local",
           "TERRAFORGE_ADMIN_EMAIL": ADMIN[0], "TERRAFORGE_ADMIN_PASSWORD": ADMIN[1],
           "TERRAFORGE_DATA_DIR": tempfile.mkdtemp(prefix="tf-e2e-auth-"),
           "TERRAFORGE_FRONTEND_DIST": str(ROOT / "frontend" / "dist")}
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "terraforge.main:app", "--host", "127.0.0.1", "--port", str(PORT)],
                            cwd=ROOT / "backend", env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(120):
            try:
                if urllib.request.urlopen(f"{URL}/api/system/health", timeout=2).status == 200:
                    break
            except OSError:
                time.sleep(0.5)
        else:
            raise RuntimeError("auth E2E server did not start")
        yield URL
    finally:
        proc.terminate()
        proc.wait(timeout=20)


@pytest.fixture(scope="module")
def page(server):
    OUT.mkdir(exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME if Path(CHROME).exists() else None, headless=True)
        ctx = browser.new_context(viewport={"width": 1500, "height": 900})
        pg = ctx.new_page()
        errors: list[str] = []
        pg.on("pageerror", lambda e: errors.append(str(e)))
        # the server sends a strict Content-Security-Policy; any violation is a bug
        pg.on("console", lambda m: errors.append(m.text) if "Content Security Policy" in m.text else None)
        pg.on("dialog", lambda d: d.accept())
        yield pg
        assert not errors, f"Uncaught page errors: {errors}"
        browser.close()


def shot(page: Page, name: str):
    page.wait_for_timeout(600)
    page.screenshot(path=str(OUT / f"{name}.png"))


def login(page: Page, email: str, password: str):
    page.get_by_test_id("login-email").fill(email)
    page.get_by_test_id("login-password").fill(password)
    page.get_by_test_id("login-submit").click()


def sign_out(page: Page):
    page.get_by_test_id("user-menu").click()
    page.get_by_test_id("menu-logout").click()
    expect(page.get_by_test_id("login-form")).to_be_visible()
    page.wait_for_timeout(500)
    expect(page.get_by_test_id("toast-error")).to_have_count(0)  # nothing keeps calling the API after sign-out


def test_multi_user_workflow(page: Page, server: str):
    page.goto(server)
    expect(page.get_by_test_id("login-form")).to_be_visible(timeout=15000)
    shot(page, "auth-01-login")

    # wrong password is refused without revealing whether the account exists
    login(page, ADMIN[0], "not-the-password")
    expect(page.get_by_test_id("login-error")).to_contain_text("Invalid e-mail or password")

    # administrator signs in and creates an account
    login(page, *ADMIN)
    expect(page.get_by_test_id("health")).to_contain_text("PostGIS", timeout=15000)
    page.get_by_test_id("user-menu").click()
    page.get_by_test_id("menu-admin").click()
    expect(page.get_by_test_id("users-table")).to_contain_text(ADMIN[0])
    page.get_by_test_id("new-user-email").fill(EVE[0])
    page.get_by_test_id("new-user-name").fill("Eve Geologist")
    page.get_by_test_id("new-user-password").fill(EVE[1])
    page.get_by_test_id("new-user-create").click()
    expect(page.get_by_test_id("users-table")).to_contain_text(EVE[0])
    page.get_by_role("tab", name="Audit log").click()
    audit = page.get_by_test_id("audit-table")
    expect(audit).to_contain_text("user.created")
    expect(audit).to_contain_text("auth.login_failed")
    shot(page, "auth-02-admin-audit")
    page.keyboard.press("Escape")

    # administrator creates a project and shares it read-only with Eve
    page.get_by_test_id("new-project-name").fill("Shared survey (synthetic)")
    page.get_by_test_id("create-project").click()
    expect(page.get_by_test_id("project-title")).to_contain_text("Shared survey")
    page.get_by_test_id("user-menu").click()
    page.get_by_test_id("menu-members").click()
    expect(page.get_by_test_id("members-your-role")).to_have_text("owner")
    page.get_by_test_id("member-email").fill(EVE[0])
    page.get_by_test_id("member-role").select_option("viewer")
    page.get_by_test_id("member-add").click()
    expect(page.get_by_test_id("members-table")).to_contain_text(EVE[0])
    shot(page, "auth-03-members")
    page.keyboard.press("Escape")
    sign_out(page)

    # Eve sees only the shared project, as viewer, and cannot delete it
    login(page, *EVE)
    row = page.locator(".project-row", has_text="Shared survey")
    expect(row).to_be_visible(timeout=15000)
    expect(page.locator(".project-row")).to_have_count(1)
    expect(row.get_by_test_id("project-role")).to_have_text("viewer")
    expect(row.locator("button.icon-btn")).to_be_disabled()
    shot(page, "auth-04-viewer-start")
    row.locator(".project-open").click()
    expect(page.get_by_test_id("project-title")).to_contain_text("Shared survey")
    page.get_by_test_id("user-menu").click()
    expect(page.get_by_test_id("menu-admin")).to_have_count(0)  # not an administrator
    page.get_by_test_id("menu-members").click()
    expect(page.get_by_test_id("members-your-role")).to_have_text("viewer")
    expect(page.get_by_test_id("member-add")).to_have_count(0)
    page.keyboard.press("Escape")

    # Eve changes her password; the session survives, the old password no longer works
    page.get_by_test_id("user-menu").click()
    page.get_by_test_id("menu-password").click()
    page.locator("[data-testid=password-dialog] input[autocomplete=current-password]").fill(EVE[1])
    page.get_by_test_id("password-new").fill("eve-new-passphrase")
    page.get_by_test_id("password-new2").fill("eve-new-passphrase")
    page.get_by_test_id("password-save").click()
    expect(page.get_by_test_id("toast-success").last).to_contain_text("Password changed")
    sign_out(page)
    login(page, *EVE)
    expect(page.get_by_test_id("login-error")).to_be_visible()
    login(page, EVE[0], "eve-new-passphrase")
    expect(page.locator(".project-row")).to_have_count(1, timeout=15000)

    # an expired/revoked session falls back to the sign-in screen
    page.context.clear_cookies()
    page.reload()
    expect(page.get_by_test_id("login-form")).to_be_visible(timeout=15000)
