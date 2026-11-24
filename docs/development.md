# Development

- Backend with auto-reload:
  ```bash
  uvicorn --app-dir backend terraforge.main:app --reload --port 8000
  ```
- Frontend dev server (proxies `/api` to :8000):
  ```bash
  cd frontend && npm run dev
  ```
  Then open http://localhost:5173.
- New migration:
  ```bash
  cd backend && alembic revision --autogenerate -m "..." && alembic upgrade head
  ```
- Synthetic data: `python scripts/make_sample_data.py`
- Demo project: `python scripts/seed_demo.py`
- Licence report: `python scripts/license_report.py`

## Repository layout

```
backend/terraforge/   api/ services/ processing/ models.py db.py config.py main.py
backend/alembic/      migrations
backend/tests/        pytest (real PostGIS)
frontend/src/         api/ store/ map/ components/ utils/
e2e/                  Playwright browser workflow test
scripts/              sample data, demo seeding, licence report
sample-data/          SYNTHETIC datasets (CC0)
docs/                 documentation
```

## Adding a processing operation

1. Subclass `Operation` in `backend/terraforge/processing/` and register it in `registry.py`.
2. Its `Params` model becomes the UI form automatically: Field descriptions become labels, and enums become selects.
3. Add numerical reference tests.
4. Document the method in `docs/scientific/`.
