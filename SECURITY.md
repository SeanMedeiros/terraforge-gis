# Security policy

## Current security model (v0.1)

TerraForge GIS v0.1 is a **single-user / trusted-network** application. **It has no authentication or authorisation yet** (planned for Phase 8). Do not expose it to the internet or to untrusted networks. Bind it to localhost, or put it behind an authenticating reverse proxy (e.g. with OIDC or basic auth over TLS).

## Implemented protections

- **Uploads**:
  - Size limit (`TERRAFORGE_MAX_UPLOAD_BYTES`).
  - File names sanitised.
  - Every storage path resolved and checked to stay inside the data directory (path-traversal protection).
- **Zip archives**: entries are sanitised, symlinks are rejected, and the total expanded size is capped (zip-bomb protection).
- **SQL**:
  - Every query uses bound parameters. User-supplied field names are passed as parameters to JSONB operators, never interpolated.
  - Dataset IDs are validated as UUIDs.
- **Input validation** with Pydantic on every request body. Bounds checks on tile coordinates, limits and tolerances.
- **No outbound calls from the server.**
  - Scientific data is never sent to external services.
  - External tile or WMS layers are requested by the browser only when the user adds them, and the dialog states this.
- **Containers**: the image runs as a non-root user.
- **Data integrity**:
  - Originals are preserved and checksummed; processing never overwrites inputs.
  - Every edit is recorded in an append-only audit log.
  - Migrations are managed by Alembic.

## Backups

- Back up both the PostgreSQL database (`pg_dump -Fc terraforge`) and the data directory (`TERRAFORGE_DATA_DIR`).
- They must be restored together.
- `GET /api/projects/{id}/validate?verify_checksums=true` verifies a restore.

## Reporting a vulnerability

Please report vulnerabilities privately to the maintainers (contact to be defined when the repository is published), not in public issues. We aim to acknowledge reports within 7 days.
