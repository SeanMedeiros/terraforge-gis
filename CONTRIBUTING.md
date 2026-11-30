# Contributing

1. Read `docs/architecture.md` and `CHECKLIST.md`.
2. Backend:
   ```bash
   cd backend
   pip install -e ".[dev]"
   pytest
   ```
   Tests need PostgreSQL+PostGIS. Set `TERRAFORGE_TEST_DATABASE_URL`; the database is truncated.
3. Frontend:
   ```bash
   cd frontend
   npm ci
   npm run typecheck && npm test && npm run build
   ```
4. E2E: start the server with the built frontend, then run `pytest e2e/test_e2e.py`.

## Rules for scientific code

- Every processing operation subclasses `processing.base.Operation` and declares inputs, a Pydantic `Params` model, `validate()` warnings, `references`, `limitations` and a `version`.
- Tests must check **numerical results** against analytic or published reference values with explicit tolerances, not only that the code runs.
- Never overwrite inputs. Never replace an algorithm with an approximation silently. Bump `version` when results can change.
- Synthetic test data must be labelled as synthetic.
- Do not present unimplemented features as working. Disable the UI control and explain why.

## Licensing

Contributions are accepted under the Apache License 2.0 (inbound = outbound, Apache-2.0 §5). New dependencies must be added to `scripts/license_report.py` and the report regenerated.
