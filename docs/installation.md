# Installation

## Option A — Docker Compose (self-hosted server)

```bash
cp .env.example .env   # set POSTGRES_PASSWORD
docker compose up -d --build
```

- Then open http://localhost:8000.
- Data persists in the `pgdata` and `tfdata` volumes.
- To load the demo: `docker compose exec app python /app/scripts/seed_demo.py --url http://127.0.0.1:8000`.

> Status: the Compose files have not yet been run in CI. Please report problems.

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

## Configuration (environment variables)

| Variable | Default | Meaning |
|---|---|---|
| TERRAFORGE_DATABASE_URL | postgresql+psycopg://terraforge:terraforge@localhost:5432/terraforge | SQLAlchemy URL |
| TERRAFORGE_DATA_DIR | ./var/data | originals, rasters and upload staging |
| TERRAFORGE_MAX_UPLOAD_BYTES | 2 GiB | per-upload limit |
| TERRAFORGE_JOB_WORKERS | 2 | processing threads |
| TERRAFORGE_CORS_ORIGINS | localhost:5173 | for development with the Vite server |
| TERRAFORGE_FRONTEND_DIST | (unset) | serve the built web client from the API |

The application needs no internet access.
