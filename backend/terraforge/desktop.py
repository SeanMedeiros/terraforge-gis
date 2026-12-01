"""Desktop launcher: a private PostgreSQL/PostGIS cluster + the TerraForge server on 127.0.0.1.

Started by the desktop application (Tauri) or by hand::

    python -m terraforge.desktop --data-dir ~/TerraForge --port 0 --token <random>

What it does, in order:

1. Finds the PostgreSQL binaries (``--pg-bin``, ``TERRAFORGE_PG_BIN``, or the ones bundled with this Python
   environment) and checks that the PostGIS extension is available.
2. Creates a cluster in ``<data-dir>/pgdata`` on first use (``initdb``, SCRAM authentication, random password kept in
   ``<data-dir>/pg.secret`` readable by the user only), then starts it listening on 127.0.0.1 at a free port, with no
   Unix socket. A server left running by a crashed session is stopped first.
3. Creates the ``terraforge`` database and the PostGIS extension when missing and applies the schema migrations.
4. Serves the application on 127.0.0.1 with ``TERRAFORGE_AUTH_MODE=none`` (single user) and the per-session desktop
   token (see :mod:`terraforge.desktop_guard`); data files go to ``<data-dir>/files``.
5. Prints ``TERRAFORGE_READY <url>`` once the health check passes (the URL contains no secret).
6. Shuts the server and PostgreSQL down cleanly on SIGINT/SIGTERM, or when its standard input is closed (the desktop
   application keeps it open and closing it is how a parent that dies is detected on every OS).

``--smoke`` runs steps 1–5, checks the guard and a small API round trip, then shuts down (used in CI).
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

log = logging.getLogger("terraforge.desktop")
EXE = ".exe" if os.name == "nt" else ""


class LauncherError(RuntimeError):
    pass


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def find_pg_bin(explicit: str | None) -> Path:
    candidates = []
    if explicit:
        candidates.append(Path(explicit))
    if os.environ.get("TERRAFORGE_PG_BIN"):
        candidates.append(Path(os.environ["TERRAFORGE_PG_BIN"]))
    prefix = Path(sys.prefix)
    candidates += [prefix / "pgsql" / "bin",  # Windows bundle: EDB PostgreSQL + OSGeo PostGIS
                   prefix / "Library" / "bin", prefix / "bin"]  # conda layouts (Windows, Unix)
    if which := shutil.which("pg_ctl"):
        candidates.append(Path(which).parent)
    for c in candidates:
        if (c / f"pg_ctl{EXE}").exists() and (c / f"initdb{EXE}").exists():
            return c
    raise LauncherError("PostgreSQL binaries (initdb, pg_ctl) not found; set --pg-bin or TERRAFORGE_PG_BIN")


def pg_sharedir(pg_bin: Path) -> Path:
    try:
        out = subprocess.run([str(pg_bin / f"pg_config{EXE}"), "--sharedir"], capture_output=True, text=True)
        if out.returncode == 0 and out.stdout.strip():
            return Path(out.stdout.strip())
    except OSError:  # pg_config absent: fall back to the conventional layout
        pass
    return pg_bin.parent / "share" / "postgresql"


def check_postgis(pg_bin: Path) -> None:
    ext = pg_sharedir(pg_bin) / "extension"
    if not any(ext.glob("postgis--*.sql")) and not (ext / "postgis.control").exists():
        raise LauncherError(f"PostGIS is not installed for these PostgreSQL binaries ({ext})")


def _run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    if os.name == "nt":
        kw.setdefault("creationflags", 0x08000000)  # CREATE_NO_WINDOW
    return subprocess.run(cmd, **kw)


class Cluster:
    """A private PostgreSQL cluster owned by the desktop session."""

    def __init__(self, pg_bin: Path, data_dir: Path):
        self.bin = pg_bin
        self.root = data_dir
        self.pgdata = data_dir / "pgdata"
        self.secret_file = data_dir / "pg.secret"
        self.log = data_dir / "logs" / "postgresql.log"
        self.port = 0
        self.user = "terraforge"

    @property
    def password(self) -> str:
        return self.secret_file.read_text().strip()

    def init(self) -> bool:
        if (self.pgdata / "PG_VERSION").exists():
            return False
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / "logs").mkdir(exist_ok=True)
        pw = secrets.token_urlsafe(24)
        self.secret_file.write_text(pw)
        try:
            os.chmod(self.secret_file, 0o600)
        except OSError:
            pass
        pwfile = self.root / ".pwfile"
        pwfile.write_text(pw)
        try:
            r = _run([str(self.bin / f"initdb{EXE}"), "-D", str(self.pgdata), "-U", self.user, "--auth=scram-sha-256",
                      f"--pwfile={pwfile}", "-E", "UTF8", "--locale=C", "--no-instructions"])
        finally:
            pwfile.unlink(missing_ok=True)
        if r.returncode != 0:
            shutil.rmtree(self.pgdata, ignore_errors=True)
            raise LauncherError(f"initdb failed: {r.stderr.strip() or r.stdout.strip()}")
        return True

    def running(self) -> bool:
        return _run([str(self.bin / f"pg_ctl{EXE}"), "status", "-D", str(self.pgdata)]).returncode == 0

    def start(self) -> None:
        (self.root / "logs").mkdir(exist_ok=True)
        if self.running():  # left over from a session that did not shut down cleanly
            log.warning("Stopping a PostgreSQL server left running by a previous session")
            self.stop()
        self.port = free_port()
        opts = f"-p {self.port} -c listen_addresses=127.0.0.1"
        if os.name != "nt":  # no Unix socket; on Windows sockets are off by default and '' would be passed literally
            opts += " -c unix_socket_directories=''"
        # No pipes: on Windows the server inherits pg_ctl's handles, so capturing output would wait for a pipe that
        # stays open as long as PostgreSQL runs. Errors are in the server log (-l).
        r = _run([str(self.bin / f"pg_ctl{EXE}"), "start", "-D", str(self.pgdata), "-l", str(self.log), "-w", "-t", "60", "-o", opts],
                 capture_output=False, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if r.returncode != 0:
            tail = self.log.read_text(errors="replace")[-2000:] if self.log.exists() else ""
            raise LauncherError(f"PostgreSQL did not start (pg_ctl exit code {r.returncode}); server log:\n{tail}")

    def stop(self) -> None:
        if self.pgdata.exists():
            _run([str(self.bin / f"pg_ctl{EXE}"), "stop", "-D", str(self.pgdata), "-m", "fast", "-w", "-t", "60"])

    def url(self, db: str = "terraforge") -> str:
        from urllib.parse import quote

        return f"postgresql+psycopg://{self.user}:{quote(self.password, safe='')}@127.0.0.1:{self.port}/{db}"

    def check_spatial(self) -> str:
        """Exercise the PostGIS libraries the server loads at run time (GEOS and PROJ with its proj.db) and return
        postgis_full_version(). A reprojection is compared with a reference value so a missing or wrong PROJ database
        fails here rather than inside a user's workflow."""
        import psycopg

        dsn = {"host": "127.0.0.1", "port": self.port, "user": self.user, "password": self.password}
        with psycopg.connect(dbname="terraforge", autocommit=True, **dsn) as c:
            full = c.execute("SELECT postgis_full_version()").fetchone()[0]
            # 45°W 23°S is the central meridian of UTM 23S: easting is exactly the false easting, northing from the
            # GRS80 meridian arc (pyproj 3.x: 7456480.236 m). ST_Area of a unit square exercises GEOS.
            x, y, area = c.execute(
                "SELECT ST_X(p), ST_Y(p), ST_Area(ST_Buffer(ST_MakeEnvelope(0, 0, 1, 1), 0)) FROM "
                "(SELECT ST_Transform(ST_SetSRID(ST_MakePoint(-45, -23), 4674), 31983) AS p) q").fetchone()
        if abs(x - 500000.0) > 0.01 or abs(y - 7456480.236) > 0.01 or abs(area - 1.0) > 1e-12:
            raise LauncherError(f"PostGIS spatial check failed: ({x}, {y}), area {area}; {full}")
        return full

    def ensure_database(self) -> None:
        import psycopg

        dsn = {"host": "127.0.0.1", "port": self.port, "user": self.user, "password": self.password}
        with psycopg.connect(dbname="postgres", autocommit=True, **dsn) as c:
            if not c.execute("SELECT 1 FROM pg_database WHERE datname = 'terraforge'").fetchone():
                c.execute("CREATE DATABASE terraforge")
        with psycopg.connect(dbname="terraforge", autocommit=True, **dsn) as c:
            c.execute("CREATE EXTENSION IF NOT EXISTS postgis")


def find_alembic_dir(explicit: str | None) -> Path:
    here = Path(__file__).resolve().parent
    for c in ([Path(explicit)] if explicit else []) + [here.parent / "alembic", Path(sys.prefix) / "share" / "terraforge" / "alembic"]:
        if (c / "env.py").exists():
            return c
    raise LauncherError("Database migrations (alembic directory) not found; set --alembic-dir")


def migrate(url: str, alembic_dir: Path) -> None:
    from alembic.config import Config

    from alembic import command

    cfg = Config()
    cfg.set_main_option("script_location", str(alembic_dir))
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    os.environ["TERRAFORGE_DATABASE_URL"] = url
    command.upgrade(cfg, "head")


def find_frontend(explicit: str | None) -> Path | None:
    here = Path(__file__).resolve().parent
    for c in ([Path(explicit)] if explicit else []) + [here.parent.parent / "frontend" / "dist", Path(sys.prefix) / "share" / "terraforge" / "frontend"]:
        if (c / "index.html").exists():
            return c
    return None


def wait_health(url: str, token: str, timeout: float = 120) -> dict:
    t0 = time.time()
    last = None
    while time.time() - t0 < timeout:
        try:
            req = urllib.request.Request(url + "/api/system/health", headers={"X-TerraForge-Desktop-Token": token})
            with urllib.request.urlopen(req, timeout=5) as r:
                return json.loads(r.read())
        except (urllib.error.URLError, ConnectionError, TimeoutError) as exc:
            last = exc
            time.sleep(0.3)
    raise LauncherError(f"The server did not become healthy: {last}")


def smoke(url: str, token: str) -> None:
    """Guard and API round trip (CI)."""
    try:
        urllib.request.urlopen(url + "/api/projects", timeout=5)
        raise LauncherError("Request without the desktop token was accepted")
    except urllib.error.HTTPError as e:
        if e.code != 401:
            raise LauncherError(f"Expected 401 without the token, got {e.code}") from e
    h = {"X-TerraForge-Desktop-Token": token, "Content-Type": "application/json"}
    body = json.dumps({"name": "Desktop smoke test", "crs": "EPSG:31983"}).encode()
    with urllib.request.urlopen(urllib.request.Request(url + "/api/projects", data=body, headers=h, method="POST"), timeout=30) as r:
        pid = json.loads(r.read())["id"]
    with urllib.request.urlopen(urllib.request.Request(url + "/api/projects", headers=h), timeout=30) as r:
        if pid not in {p["id"] for p in json.loads(r.read())}:
            raise LauncherError("Created project not listed")
    with urllib.request.urlopen(urllib.request.Request(url + f"/api/projects/{pid}", headers=h, method="DELETE"), timeout=30):
        pass


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="terraforge.desktop", description=__doc__.split("\n")[0])
    ap.add_argument("--data-dir", required=True, help="Folder for the database, files and logs of this user")
    ap.add_argument("--port", type=int, default=0, help="HTTP port on 127.0.0.1 (0 = any free port)")
    ap.add_argument("--token", default=os.environ.get("TERRAFORGE_DESKTOP_TOKEN", ""), help="Per-session access token (default: random)")
    ap.add_argument("--pg-bin")
    ap.add_argument("--alembic-dir")
    ap.add_argument("--frontend-dist")
    ap.add_argument("--smoke", action="store_true", help="Start, check, stop (CI)")
    ap.add_argument("--watch-stdin", action="store_true", help="Shut down when standard input is closed (desktop application)")
    a = ap.parse_args(argv)

    data_dir = Path(a.data_dir).expanduser().resolve()
    (data_dir / "logs").mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        handlers=[logging.FileHandler(data_dir / "logs" / "launcher.log"), logging.StreamHandler(sys.stderr)])
    token = a.token or secrets.token_urlsafe(32)
    stop_event = threading.Event()
    cluster = None
    server = None
    try:
        pg_bin = find_pg_bin(a.pg_bin)
        # PostgreSQL and its extensions find their DLLs/shared libraries through PATH on Windows; put the bundled
        # runtime first so nothing depends on what is installed on the machine (e.g. the MSVC runtime).
        prefix = Path(sys.prefix)
        os.environ["PATH"] = os.pathsep.join([str(pg_bin), str(prefix), str(prefix / "Library" / "bin"), os.environ.get("PATH", "")])
        check_postgis(pg_bin)
        cluster = Cluster(pg_bin, data_dir)
        if cluster.init():
            log.info("Created a new database cluster in %s", cluster.pgdata)
        cluster.start()
        cluster.ensure_database()
        port = a.port or free_port()
        front = find_frontend(a.frontend_dist)
        # all settings before anything reads them (the migrations do; settings are cached per process)
        os.environ.update({
            "TERRAFORGE_DATABASE_URL": cluster.url(), "TERRAFORGE_DATA_DIR": str(data_dir / "files"),
            "TERRAFORGE_AUTH_MODE": "none", "TERRAFORGE_DESKTOP_TOKEN": token,
            "TERRAFORGE_CORS_ORIGINS": f"http://127.0.0.1:{port}",
        })
        if front:
            os.environ["TERRAFORGE_FRONTEND_DIST"] = str(front)
        from .config import get_settings

        get_settings.cache_clear()
        migrate(cluster.url(), find_alembic_dir(a.alembic_dir))
        import uvicorn

        from .main import create_app

        server = uvicorn.Server(uvicorn.Config(create_app(), host="127.0.0.1", port=port, log_level="warning", access_log=False))
        th = threading.Thread(target=server.run, daemon=True)
        th.start()
        url = f"http://127.0.0.1:{port}"
        h = wait_health(url, token)
        log.info("Server ready at %s (PostGIS %s)", url, h.get("postgis"))
        if a.smoke:
            log.info("Spatial check: %s", cluster.check_spatial())
            smoke(url, token)
            print(f"TERRAFORGE_SMOKE_OK {url}", flush=True)
            return 0
        print(f"TERRAFORGE_READY {url}", flush=True)
        for s in (signal.SIGINT, signal.SIGTERM):
            signal.signal(s, lambda *_: stop_event.set())
        if a.watch_stdin:
            def _watch():
                try:
                    while sys.stdin.read(1):
                        pass
                finally:
                    stop_event.set()
            threading.Thread(target=_watch, daemon=True).start()
        while not stop_event.is_set() and th.is_alive():
            stop_event.wait(0.5)
        return 0
    except LauncherError as exc:
        log.error("%s", exc)
        print(f"TERRAFORGE_ERROR {json.dumps(str(exc))}", flush=True)  # one line; the message may span several
        return 2
    finally:
        if server is not None:
            server.should_exit = True
            time.sleep(0.5)
        if cluster is not None and cluster.pgdata.exists():
            cluster.stop()
            log.info("PostgreSQL stopped")


if __name__ == "__main__":
    sys.exit(main())
