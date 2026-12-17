#!/usr/bin/env python3
"""Create the SYNTHETIC demonstration project through the public API.

    python scripts/seed_demo.py [--url http://127.0.0.1:8000] [--email you@example.org] [--replace]

On a server with sign-in (TERRAFORGE_AUTH_MODE=local) pass --email; the password is read from the
TERRAFORGE_PASSWORD environment variable or asked for interactively. The demo project belongs to that account.

The same demo can be built from inside the application (start screen / Project menu ▸ Open demo project). The
builder itself is terraforge.demo.build_demo; the data are those of scripts/make_sample_data.py, and the project is
named so that it can never be mistaken for real field data.
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
try:
    from terraforge.demo import DEMO_PREFIX, DemoError, build_demo
except ImportError:  # source checkout without the backend installed
    sys.path.insert(0, str(ROOT / "backend"))
    from terraforge.demo import DEMO_PREFIX, DemoError, build_demo


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8000")
    ap.add_argument("--replace", action="store_true", help="delete existing demo projects first")
    ap.add_argument("--email", help="account to sign in with (servers with TERRAFORGE_AUTH_MODE=local)")
    ap.add_argument("--samples", default=str(ROOT / "sample-data"), help="sample-data directory")
    a = ap.parse_args()
    c = httpx.Client(base_url=a.url, timeout=120)
    st = c.get("/api/auth/status").raise_for_status().json()
    if st["mode"] == "local":
        if not a.email:
            sys.exit("This server requires sign-in: pass --email (password from TERRAFORGE_PASSWORD or prompt)")
        pw = os.environ.get("TERRAFORGE_PASSWORD") or getpass.getpass(f"Password for {a.email}: ")
        r = c.post("/api/auth/login", json={"email": a.email, "password": pw, "issue_token": True})
        if r.status_code != 200:
            sys.exit(f"Sign-in failed: {r.json().get('detail')}")
        c.headers["Authorization"] = f"Bearer {r.json()['token']}"
    if a.replace:
        for pr in c.get("/api/projects").json():
            if pr["name"].startswith(DEMO_PREFIX):
                c.delete(f"/api/projects/{pr['id']}")
    samples = Path(a.samples)
    if not (samples / "synthetic_dem_utm23s.tif").exists():
        sys.exit("Run scripts/make_sample_data.py first")
    try:
        pid = build_demo(c, samples, log=print)
    except DemoError as exc:
        sys.exit(str(exc))
    print(f"Demo project created: {pid}")
    if st["mode"] == "local":
        c.post("/api/auth/logout")


if __name__ == "__main__":
    main()
