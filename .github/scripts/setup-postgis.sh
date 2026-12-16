#!/usr/bin/env bash
# Install PostgreSQL 16 + PostGIS 3 on the GitHub Ubuntu runner from the Ubuntu archive and create the test role and
# databases. This replaces the postgis/postgis service container, so CI no longer depends on Docker Hub (whose
# anonymous pulls failed for hours with "unauthorized: incorrect username or password", December 2026).
# Usage: setup-postgis.sh DB [DB ...]   (role/password: terraforge/terraforge, on localhost:5432)
set -euo pipefail

sudo apt-get update -q
sudo apt-get install -y -q --no-install-recommends postgresql-16 postgresql-16-postgis-3
sudo systemctl start postgresql@16-main
for i in $(seq 1 30); do pg_isready -h localhost -p 5432 && break; sleep 1; done

sudo -u postgres psql -v ON_ERROR_STOP=1 -c "CREATE ROLE terraforge LOGIN SUPERUSER PASSWORD 'terraforge'"
for db in "$@"; do
  sudo -u postgres createdb -O terraforge "$db"
  sudo -u postgres psql -v ON_ERROR_STOP=1 -d "$db" -c "CREATE EXTENSION IF NOT EXISTS postgis"
done
PGPASSWORD=terraforge psql -h localhost -U terraforge -d "$1" -Atc "SELECT version(), postgis_full_version()"
