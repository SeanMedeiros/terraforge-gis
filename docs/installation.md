# Installation

<!-- docs-header -->
[Documentation](README.md) › Getting started

> How to install TerraForge GIS — the desktop application, a Docker Compose server or a native installation — and the environment variables that configure it.
<!-- /docs-header -->

## Option 0 — Desktop application (single user, offline)

Download the installer for your system from the GitHub release or the **Desktop** workflow artifacts:
- `.deb` or AppImage on Linux;
- `.exe` on Windows;
- `.dmg` on macOS arm64 or x64.

It contains its own database (PostgreSQL + PostGIS) and needs no other software. The installers are not signed yet:
on first start, confirm the Windows SmartScreen warning, or use right-click ▸ Open on macOS. See
[desktop.md](desktop.md).

## Option A — Docker Compose (self-hosted server)

```bash
cp .env.example .env   # set POSTGRES_PASSWORD, TERRAFORGE_ADMIN_EMAIL and TERRAFORGE_ADMIN_PASSWORD
docker compose up -d --build
```

- Then open http://localhost:8000 and sign in as the administrator. Sign-in is on by default in this deployment.
- Data persists in the `pgdata` and `tfdata` volumes. Back them up with `python3 scripts/backup.py create --compose`.
- To load the demo project into your account: on the start screen, **Build demo project** (the image includes the
  synthetic sample data; the build takes a few minutes). From a terminal instead:
  `docker compose exec -e TERRAFORGE_PASSWORD app python /app/scripts/seed_demo.py --url http://127.0.0.1:8000 --email you@example.org`
  (the password is asked for when `TERRAFORGE_PASSWORD` is not set).
- Operations (accounts, TLS, backups, upgrades, hardening): [operations.md](operations.md).

> Verified on 2026-11-25 with Docker 29 / Compose 2:
> - image build;
> - migrations and health check;
> - persistence across `down`/`up`;
> - demo seeding inside the stack;
> - sign-in, sharing and the audit log;
> - backup → delete → restore.

## Option B — Native (tested on Ubuntu 24.04, Python 3.13, Node 22, PostgreSQL 16, PostGIS 3.4)

```bash
sudo apt install postgresql-16 postgresql-16-postgis-3
sudo -u postgres createuser -s terraforge -P            # password: terraforge (or set your own)
createdb -U terraforge -h localhost terraforge
psql -U terraforge -h localhost terraforge -c "CREATE EXTENSION postgis"

cd backend
pip install -e .                                       # GDAL/PROJ come bundled in the wheels
export TERRAFORGE_DATABASE_URL=postgresql+psycopg://terraforge:terraforge@localhost:5432/terraforge
export TERRAFORGE_DATA_DIR=$HOME/terraforge-data
alembic upgrade head
cd ../frontend && npm ci && npm run build && cd ..
export TERRAFORGE_FRONTEND_DIST=$PWD/frontend/dist
uvicorn --app-dir backend terraforge.main:app --host 127.0.0.1 --port 8000
```

The native default is single-user mode (no sign-in), which suits a personal workstation listening on 127.0.0.1.
For a shared server set `TERRAFORGE_AUTH_MODE=local` and create the first administrator with
`python -m terraforge.cli create-user --admin --email you@example.org` (run from `backend/`).

## Configuration (environment variables)

| Variable | Default | Meaning |
|---|---|---|
| TERRAFORGE_DATABASE_URL | postgresql+psycopg://terraforge:terraforge@localhost:5432/terraforge | SQLAlchemy URL |
| TERRAFORGE_DATA_DIR | ./var/data | originals, rasters and upload staging |
| TERRAFORGE_MAX_UPLOAD_BYTES | 2 GiB | per-upload limit |
| TERRAFORGE_JOB_WORKERS | 2 | processing threads |
| TERRAFORGE_CORS_ORIGINS | localhost:5173 | for development with the Vite server |
| TERRAFORGE_FRONTEND_DIST | (unset) | serve the built web client from the API |
| TERRAFORGE_AUTH_MODE | none (native) / local (compose) | `none` = single-user workstation without sign-in; `local` = accounts and private projects |
| TERRAFORGE_ADMIN_EMAIL / TERRAFORGE_ADMIN_PASSWORD | (unset) | first administrator, created only while no account exists |
| TERRAFORGE_SESSION_TTL_HOURS | 12 | absolute session lifetime |
| TERRAFORGE_COOKIE_SECURE | auto | `auto` = Secure cookie over HTTPS; `true`/`false` force it |
| TERRAFORGE_LOGIN_MAX_FAILURES / TERRAFORGE_LOGIN_WINDOW_MINUTES | 10 / 15 | sign-in throttling |
| TERRAFORGE_CREDENTIALS_KEY | (unset) | Fernet key (32 url-safe base64 bytes) encrypting saved web-service credentials. Unset: generated on first use in `<data dir>/secrets/service-credentials.key` (mode 0600). Set it when several app servers share a database, or to keep the key out of the data volume; see [web-services.md](web-services.md#authenticated-services) |
| TERRAFORGE_OGC_ALLOW_PRIVATE | (unset) | may the OGC/STAC client contact private, loopback and link-local addresses? Unset: yes in auth mode `none`, no in `local` (request-forgery protection); see [web-services.md](web-services.md) |
| FORWARDED_ALLOW_IPS (compose: TERRAFORGE_FORWARDED_ALLOW_IPS) | 127.0.0.1 | reverse proxies trusted for X-Forwarded-For/-Proto |

The application needs no internet access.
