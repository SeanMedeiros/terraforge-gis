"""In-app construction of the SYNTHETIC demonstration project (start screen / Project menu ▸ Open demo project).

``POST /api/demo`` starts :func:`terraforge.demo.build_demo` in a background thread. The builder calls this server's
own API in-process (Starlette's in-process client: no network), with the caller's session token and, in the desktop
application, the per-session desktop token, so every step runs with the caller's permissions and is recorded in the
audit trail and the processing history exactly as if the user had done it. ``GET /api/demo`` reports whether the
sample data are available, the progress of a running build and the caller's existing demo projects.

One build at a time per account; builds of different accounts may run concurrently.
"""

from __future__ import annotations

import logging
import threading
import time

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from ..auth import _token_from, principal_of
from ..config import get_settings
from ..demo import DEMO_PREFIX, STEPS, DemoError, build_demo, find_sample_data

router = APIRouter(tags=["demo"])
log = logging.getLogger(__name__)

_lock = threading.Lock()
_builds: dict[str, dict] = {}  # account key -> progress record


def _key(request: Request) -> str:
    p = principal_of(request)
    return str(p.user_id) if p.user_id is not None else "local"


class DemoIn(BaseModel):
    replace: bool = False  # delete the caller's existing demo projects first


def _client(token: str | None):
    from starlette.testclient import TestClient  # in-process ASGI client (httpx-based)

    from ..main import app

    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if (dt := get_settings().desktop_token):
        headers["X-TerraForge-Desktop-Token"] = dt
    return TestClient(app, base_url="http://terraforge.internal", headers=headers, raise_server_exceptions=False)


class _Checked:
    """Wraps the in-process client so that a rejected request raises with the server's message."""

    def __init__(self, c):
        self._c = c

    def __getattr__(self, name):
        fn = getattr(self._c, name)
        if name not in ("get", "post", "put", "delete", "patch"):
            return fn

        def call(*a, **kw):
            r = fn(*a, **kw)
            if r.status_code == 401:
                raise DemoError("The session ended while the demo was being built; sign in and try again.")
            return r
        return call


def _run(key: str, token: str | None, replace: bool, samples) -> None:
    rec = _builds[key]
    try:
        # Not used as a context manager: entering a TestClient runs the application's startup and shutdown
        # (lifespan) again, which would stop the job pool of the running server. Each call opens its own portal.
        raw = _client(token)
        c = _Checked(raw)
        try:
            if replace:
                for pr in c.get("/api/projects").json():
                    if pr["name"].startswith(DEMO_PREFIX):
                        c.delete(f"/api/projects/{pr['id']}")

            def progress(i: int, n: int, label: str) -> None:
                rec.update(step=i, total=n, label=label)

            pid = build_demo(c, samples, progress=progress, log=lambda s: log.info("demo: %s", s))
        finally:
            raw.close()
        rec.update(state="succeeded", project_id=pid, label="Done", finished=time.time())
    except DemoError as exc:
        rec.update(state="failed", error=str(exc), finished=time.time())
    except Exception as exc:  # report, never leave the record "running"
        log.exception("demo build failed")
        rec.update(state="failed", error=f"{type(exc).__name__}: {exc}", finished=time.time())


@router.get("/api/demo")
def demo_status(request: Request):
    key = _key(request)
    with _lock:
        rec = dict(_builds.get(key) or {"state": "idle"})
    return {"available": find_sample_data() is not None, "steps": STEPS, **rec}


@router.post("/api/demo", status_code=202)
def start_demo(body: DemoIn, request: Request):
    samples = find_sample_data()
    if samples is None:
        raise HTTPException(404, "The synthetic sample data are not installed with this server "
                                 "(set TERRAFORGE_SAMPLE_DATA or run scripts/make_sample_data.py).")
    key = _key(request)
    with _lock:
        if (_builds.get(key) or {}).get("state") == "running":
            raise HTTPException(409, "A demo project is already being built for this account.")
        _builds[key] = {"state": "running", "step": 0, "total": len(STEPS), "label": "Starting", "started": time.time()}
    threading.Thread(target=_run, args=(key, _token_from(request), body.replace, samples), name="tf-demo",
                     daemon=True).start()
    return _builds[key]
