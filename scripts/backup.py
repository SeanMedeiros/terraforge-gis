#!/usr/bin/env python3
"""Back up and restore a TerraForge GIS installation (database + dataset files).

A backup is a directory ``terraforge-backup-<UTC timestamp>/`` containing

``database.dump``   PostgreSQL custom-format dump (pg_dump -Fc): projects, features, accounts, audit log, …
``data.tar.gz``     the data directory's ``datasets/`` tree (rasters, point clouds, models, original files)
``manifest.json``   creation time, schema (Alembic) revision, application version, SHA-256 of both files

Uploads still waiting to be imported (``uploads/``) are temporary and are not included.

Two ways to reach the installation:

``--compose``  Docker Compose deployment (run from the repository directory). pg_dump/pg_restore run inside the
               ``db`` container, so their version always matches the server; files are streamed from the
               ``app`` container's /data volume.
``--bare``     Native installation: uses the local ``pg_dump``/``pg_restore`` (same major version as the
               server), TERRAFORGE_DATABASE_URL and TERRAFORGE_DATA_DIR.

Consistency: the database is dumped in one transaction. Datasets created while the backup runs may appear as
unreferenced files (harmless); a dataset *deleted* during the backup would leave a row without files. For a
strictly consistent copy use ``--stop-app`` (compose), which pauses the application during the backup.

Usage::

    python3 scripts/backup.py create  --compose [--out backups/] [--stop-app]
    python3 scripts/backup.py verify  backups/terraforge-backup-20261125T120000Z
    python3 scripts/backup.py restore --compose backups/terraforge-backup-20261125T120000Z --yes

Restoring REPLACES the current database contents and dataset files. Only the Python standard library is used.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import urllib.parse
from datetime import UTC, datetime
from pathlib import Path

FORMAT = "terraforge-backup"
FORMAT_VERSION = 1
ROOT = Path(__file__).resolve().parents[1]


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def run(cmd: list[str], *, stdin=None, stdout=None, env=None, check=True) -> subprocess.CompletedProcess:
    r = subprocess.run(cmd, stdin=stdin, stdout=stdout, stderr=subprocess.PIPE, env=env)
    if check and r.returncode != 0:
        raise SystemExit(f"command failed ({r.returncode}): {' '.join(cmd[:6])} …\n{r.stderr.decode(errors='replace')[-2000:]}")
    return r


def code_head_revision() -> str | None:
    """Newest Alembic revision shipped with this code (file names start with the revision id)."""
    versions = ROOT / "backend" / "alembic" / "versions"
    revs = sorted(p.name.split("_")[0] for p in versions.glob("[0-9]*_*.py"))
    return revs[-1] if revs else None


# ---------------------------------------------------------------------------------------------- targets
class Compose:
    def __init__(self, project: str | None, files: list[str], env_file: str | None = None):
        self.base = (["docker", "compose"] + [a for f in files for a in ("-f", f)] + (["-p", project] if project else [])
                     + (["--env-file", env_file] if env_file else []))

    def preflight(self) -> None:
        """Fail before anything is changed if the compose configuration or the database is not usable."""
        run(self.base + ["config", "-q"])
        self.exec("db", 'pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB"', stdout=subprocess.DEVNULL)

    def exec(self, service: str, script: str, **kw):
        return run(self.base + ["exec", "-T", service, "sh", "-c", script], **kw)

    def dump_db(self, dest: Path) -> None:
        with open(dest, "wb") as out:
            self.exec("db", 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc --no-owner', stdout=out)

    def db_revision(self) -> str | None:
        r = self.exec("db", 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc "select version_num from alembic_version"',
                      stdout=subprocess.PIPE, check=False)
        return r.stdout.decode().strip() or None if r.returncode == 0 else None

    def tar_data(self, dest: Path) -> None:
        # A one-off container on the same volume works whether or not the app is running (--stop-app).
        script = "cd /data && if [ -d datasets ]; then tar -czf - datasets; else tar -czf - --files-from /dev/null; fi"
        with open(dest, "wb") as out:
            run(self.base + ["run", "--rm", "--no-deps", "-T", "--entrypoint", "sh", "app", "-c", script], stdout=out)

    def stop_app(self) -> None:
        run(self.base + ["stop", "app"])

    def start_app(self) -> None:
        run(self.base + ["start", "app"])

    def restore_db(self, dump: Path) -> None:
        # Drop and recreate the schema contents, then load. PostGIS lives in the dump as an extension.
        with open(dump, "rb") as f:
            self.exec("db", 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --no-owner --single-transaction',
                      stdin=f)

    def restore_data(self, archive: Path) -> None:
        # The app container is stopped during a restore; a one-off container mounts the same volume.
        with open(archive, "rb") as f:
            script = ("cd /data && rm -rf datasets.restore-old && { [ ! -d datasets ] || mv datasets datasets.restore-old; } "
                      "&& tar -xzf - && rm -rf datasets.restore-old")
            run(self.base + ["run", "--rm", "--no-deps", "-T", "--entrypoint", "sh", "app", "-c", script], stdin=f)


class Bare:
    def __init__(self):
        url = os.environ.get("TERRAFORGE_DATABASE_URL", "postgresql://terraforge:terraforge@localhost:5432/terraforge")
        self.url = url.replace("postgresql+psycopg://", "postgresql://", 1)
        self.data = Path(os.environ.get("TERRAFORGE_DATA_DIR", ROOT / "backend" / "var" / "data")).resolve()
        for tool in ("pg_dump", "pg_restore", "psql"):
            if shutil.which(tool) is None:
                raise SystemExit(f"{tool} not found; install the PostgreSQL client matching the server's major version")

    def _env(self):
        # Pass the password through the environment, not the command line (visible in process listings).
        u = urllib.parse.urlsplit(self.url)
        env = dict(os.environ)
        if u.password:
            env["PGPASSWORD"] = urllib.parse.unquote(u.password)
        netloc = u.netloc.rsplit("@", 1)[-1]
        user = urllib.parse.unquote(u.username or "")
        return urllib.parse.urlunsplit((u.scheme, f"{user}@{netloc}" if user else netloc, u.path, u.query, "")), env

    def preflight(self) -> None:
        url, env = self._env()
        run(["psql", f"--dbname={url}", "-tAc", "select 1"], stdout=subprocess.DEVNULL, env=env)
        if not self.data.is_dir():
            raise SystemExit(f"data directory {self.data} does not exist (TERRAFORGE_DATA_DIR)")

    def dump_db(self, dest: Path) -> None:
        url, env = self._env()
        run(["pg_dump", "-Fc", "--no-owner", "-f", str(dest), f"--dbname={url}"], env=env)

    def db_revision(self) -> str | None:
        url, env = self._env()
        r = run(["psql", f"--dbname={url}", "-tAc", "select version_num from alembic_version"], stdout=subprocess.PIPE,
                env=env, check=False)
        return r.stdout.decode().strip() or None if r.returncode == 0 else None

    def tar_data(self, dest: Path) -> None:
        with tarfile.open(dest, "w:gz") as t:
            if (self.data / "datasets").is_dir():
                t.add(self.data / "datasets", arcname="datasets")

    def stop_app(self) -> None:
        raise SystemExit("--stop-app is only available with --compose; stop the service yourself for a bare install")

    start_app = stop_app

    def restore_db(self, dump: Path) -> None:
        url, env = self._env()
        run(["pg_restore", "--clean", "--if-exists", "--no-owner", "--single-transaction", f"--dbname={url}", str(dump)], env=env)

    def restore_data(self, archive: Path) -> None:
        self.data.mkdir(parents=True, exist_ok=True)
        old = self.data / "datasets.restore-old"
        shutil.rmtree(old, ignore_errors=True)
        if (self.data / "datasets").exists():
            (self.data / "datasets").rename(old)
        with tarfile.open(archive, "r:gz") as t:
            t.extractall(self.data, filter="data")  # rejects absolute paths, '..', devices, links out of the tree
        shutil.rmtree(old, ignore_errors=True)


def target(args):
    return Compose(args.project_name, args.file or [], args.env_file) if args.compose else Bare()


# --------------------------------------------------------------------------------------------- commands
def cmd_create(args) -> Path:
    t = target(args)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out = Path(args.out).resolve() / f"terraforge-backup-{stamp}"
    out.mkdir(parents=True, exist_ok=False)
    os.chmod(out, 0o700)  # contains password hashes and all project data
    t.preflight()
    stopped = False
    try:
        if args.stop_app:
            t.stop_app()
            stopped = True
        rev = t.db_revision()
        print(f"dumping database (schema revision {rev}) …", flush=True)
        t.dump_db(out / "database.dump")
        print("archiving dataset files …", flush=True)
        t.tar_data(out / "data.tar.gz")
    except BaseException:
        shutil.rmtree(out, ignore_errors=True)
        raise
    finally:
        if stopped:
            t.start_app()
    manifest = {
        "format": FORMAT, "format_version": FORMAT_VERSION,
        "created_at": datetime.now(UTC).isoformat(),
        "schema_revision": rev,
        "app_version": _app_version(),
        "consistent": bool(args.stop_app),
        "files": {n: {"sha256": sha256(out / n), "bytes": (out / n).stat().st_size} for n in ("database.dump", "data.tar.gz")},
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2))
    for p in out.iterdir():
        os.chmod(p, 0o600)
    size = sum(f["bytes"] for f in manifest["files"].values())
    print(f"backup written to {out} ({size / 1e6:.1f} MB)")
    return out


def _app_version() -> str | None:
    try:
        txt = (ROOT / "backend" / "terraforge" / "__init__.py").read_text()
        return next(line.split("=")[1].strip().strip("\"'") for line in txt.splitlines() if line.startswith("__version__"))
    except (OSError, StopIteration):
        return None


def verify(path: Path) -> dict:
    mf = path / "manifest.json"
    if not mf.is_file():
        raise SystemExit(f"{path}: no manifest.json — not a TerraForge backup")
    m = json.loads(mf.read_text())
    if m.get("format") != FORMAT or int(m.get("format_version", 0)) > FORMAT_VERSION:
        raise SystemExit(f"{path}: unsupported backup format {m.get('format')} v{m.get('format_version')}")
    for name, info in m["files"].items():
        p = path / name
        if not p.is_file():
            raise SystemExit(f"{path}: {name} is missing")
        if sha256(p) != info["sha256"]:
            raise SystemExit(f"{path}: {name} is corrupt (SHA-256 mismatch)")
    with tarfile.open(path / "data.tar.gz", "r:gz") as t:
        for member in t.getmembers():
            if not (member.name == "datasets" or member.name.startswith("datasets/")) or member.issym() or member.islnk():
                raise SystemExit(f"{path}: unexpected entry {member.name!r} in data.tar.gz")
    return m


def cmd_verify(args) -> None:
    m = verify(Path(args.backup))
    print(f"OK: backup of {m['created_at']}, schema revision {m['schema_revision']}, "
          f"{'consistent (application stopped)' if m.get('consistent') else 'online'}")


def cmd_restore(args) -> None:
    path = Path(args.backup).resolve()
    m = verify(path)
    head = code_head_revision()
    if m.get("schema_revision") and head and m["schema_revision"] > head:
        raise SystemExit(f"backup schema revision {m['schema_revision']} is newer than this code ({head}); "
                         "restore it with the TerraForge version that made it")
    if not args.yes:
        raise SystemExit("restoring replaces ALL current projects, datasets and accounts; repeat with --yes")
    t = target(args)
    t.preflight()
    stopped = False
    if args.compose:
        t.stop_app()
        stopped = True
    try:
        # Files first: if that fails the database is untouched; the database restore is a single transaction.
        print("restoring dataset files …", flush=True)
        t.restore_data(path / "data.tar.gz")
        print("restoring database …", flush=True)
        t.restore_db(path / "database.dump")
    finally:
        if stopped:
            t.start_app()  # the entrypoint upgrades an older schema to the current revision
    print(f"restored backup of {m['created_at']} (schema {m['schema_revision']}); "
          "older schemas are upgraded when the application starts (alembic upgrade head)")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    def where(p):
        g = p.add_mutually_exclusive_group(required=True)
        g.add_argument("--compose", action="store_true", help="Docker Compose deployment (run from the repository)")
        g.add_argument("--bare", action="store_true", help="native installation (local PostgreSQL client tools)")
        p.add_argument("-p", "--project-name", help="docker compose project name")
        p.add_argument("-f", "--file", action="append", help="docker compose file(s)")
        p.add_argument("--env-file", help="docker compose env file (default: .env in the current directory)")

    c = sub.add_parser("create", help="write a new backup")
    where(c)
    c.add_argument("--out", default="backups", help="parent directory (default: ./backups)")
    c.add_argument("--stop-app", action="store_true", help="stop the app during the backup for a fully consistent copy")
    v = sub.add_parser("verify", help="check a backup's manifest and checksums")
    v.add_argument("backup")
    r = sub.add_parser("restore", help="replace the installation's data with a backup")
    where(r)
    r.add_argument("backup")
    r.add_argument("--yes", action="store_true", help="confirm that current data will be replaced")
    args = ap.parse_args(argv)
    {"create": cmd_create, "verify": cmd_verify, "restore": cmd_restore}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
