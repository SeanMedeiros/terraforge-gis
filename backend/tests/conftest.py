import atexit
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TEST_DB = os.environ.get(
    "TERRAFORGE_TEST_DATABASE_URL", "postgresql+psycopg://terraforge:terraforge@localhost:5432/terraforge_test"
)
_DATA = tempfile.mkdtemp(prefix="tf-test-data-")
atexit.register(shutil.rmtree, _DATA, ignore_errors=True)  # ~250 MB per run otherwise left in /tmp
os.environ["TERRAFORGE_DATABASE_URL"] = TEST_DB
os.environ["TERRAFORGE_DATA_DIR"] = _DATA

from sqlalchemy import text  # noqa: E402

from terraforge.db import get_engine, init_engine  # noqa: E402

SAMPLES = ROOT / "sample-data"


@pytest.fixture(scope="session", autouse=True)
def _db():
    if not (SAMPLES / "synthetic_dem_utm23s.tif").exists():
        subprocess.check_call([sys.executable, str(ROOT / "scripts" / "make_sample_data.py")])
    subprocess.check_call(
        [sys.executable, "-m", "alembic", "upgrade", "head"], cwd=ROOT / "backend", env={**os.environ}
    )
    init_engine(TEST_DB)
    yield


def _wait_for_jobs(timeout: float = 300.0) -> None:
    """Let processing jobs submitted by the previous test finish: a job still reading or writing while the tables are
    emptied can deadlock the TRUNCATE (seen once, 2026-12-21, after a test that submitted a job without waiting)."""
    from terraforge.processing import jobs as J

    r = J._runner
    if r is None:
        return
    with r._lock:
        futures = list(r._futures.values())
    for f in futures:
        try:
            f.result(timeout=timeout)
        except Exception:  # noqa: BLE001 — the job's own outcome is not this fixture's business
            pass


@pytest.fixture(autouse=True)
def _clean():
    _wait_for_jobs()
    with get_engine().begin() as c:
        c.execute(text("TRUNCATE features, feature_edits, datasets, processing_runs, projects, project_members, auth_sessions, users, audit_events CASCADE"))
    yield


@pytest.fixture
def client():
    from fastapi.testclient import TestClient

    from terraforge.main import create_app

    with TestClient(create_app()) as c:
        yield c


@pytest.fixture
def project(client):
    r = client.post("/api/projects", json={"name": "Test project", "crs": "EPSG:31983"})
    assert r.status_code == 201, r.text
    return r.json()


def upload(client, *paths):
    files = [("files", (p.name, p.read_bytes())) for p in paths]
    r = client.post("/api/uploads", files=files)
    assert r.status_code == 201, r.text
    return r.json()


def wait_job(client, run_id, timeout=60):
    t0 = time.time()
    while time.time() - t0 < timeout:
        j = client.get(f"/api/jobs/{run_id}").json()
        if j["status"] in ("succeeded", "failed", "interrupted"):
            return j
        time.sleep(0.2)
    raise TimeoutError(run_id)
