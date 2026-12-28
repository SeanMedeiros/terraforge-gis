# Development

<!-- docs-header -->
[Documentation](README.md) › Developer reference

> Setting up a development environment, the repository layout, and how to add a processing operation.
<!-- /docs-header -->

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
- Browser tests:
  - Single-user workflows: `pytest e2e/test_e2e.py` against a running server on :8000 (`TERRAFORGE_AUTH_MODE=none`).
  - Multi-user workflow: `pytest e2e/test_e2e_auth.py`. It starts its own server on :8011 in `local` mode and
    needs a separate, migrated database `terraforge_e2e_auth`, which it wipes:
    ```bash
    sudo -u postgres createdb -O terraforge terraforge_e2e_auth
    sudo -u postgres psql -d terraforge_e2e_auth -c "CREATE EXTENSION postgis"
    TERRAFORGE_DATABASE_URL=postgresql+psycopg://terraforge:terraforge@localhost:5432/terraforge_e2e_auth alembic -c backend/alembic.ini upgrade head
    ```
- Testing multi-user code: backend tests switch modes with `monkeypatch.setenv("TERRAFORGE_AUTH_MODE", "local")`
  followed by `get_settings.cache_clear()` (see `tests/test_auth.py`).
- **Authorisation rule for new routes**: resolve projects, datasets, sections and runs only through
  `api/deps.py` (`get_project`, `get_dataset`) or the existing `get_section`/`get_job`; they enforce the role. A
  read-only POST route must be added to `_READ_ONLY_POST` in `terraforge/auth.py`. Dataset ids that arrive in a
  request body must be checked against the authorised project. `test_every_route_denies_non_members` covers
  every route automatically.

## Repository layout

```
backend/terraforge/   api/ services/ processing/ models.py db.py config.py main.py
backend/alembic/      migrations
backend/tests/        pytest (real PostGIS)
frontend/src/         api/ store/ map/ components/ utils/
e2e/                  Playwright browser workflow test
scripts/              sample data, demo seeding, licence report, backup/restore
sample-data/          SYNTHETIC datasets (CC0)
docs/                 documentation
```

## Adding a processing operation

1. Subclass `Operation` in `backend/terraforge/processing/` and register it in `registry.py`.
2. Its `Params` model becomes the toolbox form automatically: each field is labelled "title — description", enums
   become selects and booleans checkboxes. Give **every** field a `description`; a test fails otherwise.
3. Add numerical reference tests.
4. Document the method in `docs/scientific/`, then regenerate the operations reference:
   `python scripts/docs.py operations` (a test fails if it is out of date).

## Documentation tooling

`scripts/docs.py`:

| Command | Does |
|---|---|
| `python scripts/docs.py check` | Verifies links, anchors, page headers, tables of contents and the index (`docs/README.md`); run in CI |
| `python scripts/docs.py toc` | Regenerates the tables of contents between `<!-- toc -->` markers |
| `python scripts/docs.py operations` | Regenerates `docs/processing-operations.md` from the processing registry |
| `python scripts/docs.py changelog` | Regenerates `CHANGELOG.md` from `docs/releases/` and the git tags |

The page standard and the writing rules are in [CONTRIBUTING.md](../CONTRIBUTING.md#documentation).
