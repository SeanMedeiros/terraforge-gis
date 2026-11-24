#!/bin/sh
set -e
cd /app/backend
# Wait for the database, then apply migrations
python - <<'PY'
import time, sqlalchemy as sa
from terraforge.config import get_settings
url = get_settings().database_url
for i in range(60):
    try:
        sa.create_engine(url).connect().close(); break
    except Exception as e:
        print("waiting for database...", e.__class__.__name__); time.sleep(2)
else:
    raise SystemExit("database not reachable")
PY
alembic upgrade head
exec uvicorn terraforge.main:app --host 0.0.0.0 --port 8000 --workers 1 --proxy-headers
