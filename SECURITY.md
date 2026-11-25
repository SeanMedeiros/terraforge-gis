# Security policy

## Security model

TerraForge GIS runs in one of two modes (`TERRAFORGE_AUTH_MODE`):

| Mode | Default for | Model |
|---|---|---|
| `local` | Docker Compose | Multi-user server. Every `/api` route except health, sign-in status/sign-in and the API documentation needs a valid session. Projects are private to their members (viewer / editor / owner); administrators manage accounts and can reach every project. |
| `none` | native development | Single-user workstation with **no authentication**. Safe only when the port is reachable by its owner alone. |

Operational details: [docs/operations.md](docs/operations.md).

## Implemented protections

**Authentication and sessions**
- **Passwords**:
  - scrypt (N = 2¹⁵, r = 8, p = 1) with a 16-byte random salt per password, compared in constant time;
  - minimum length 10, at most 1024, with trivial and repetitive values rejected (NIST SP 800-63B);
  - sign-in with an unknown e-mail costs the same time and gives the same answer as a wrong password.
- **Sessions**:
  - random 256-bit tokens; only their SHA-256 is stored;
  - cookie `HttpOnly`, `SameSite=Strict`, `Secure` over HTTPS (or forced);
  - absolute expiry;
  - revoked on sign-out, on a password change (other sessions), on a password reset and on deactivation.
- **Login throttling**: per client address and per account (HTTP 429 with `Retry-After`).
- **Cross-site request protection**: `SameSite=Strict`, plus a check of the `Origin` header on every
  state-changing cookie request. Mismatches are rejected and audited.

**Authorisation**
- Every route that names a project, dataset, section or processing run resolves it through one shared function
  that checks the caller's project role. The required role follows from the HTTP method; owner-only operations
  and the read-only POST routes are listed explicitly.
- Inaccessible objects answer 404, exactly like non-existent ones.
- An automated test sweeps **every route of the OpenAPI schema** with an authenticated non-member and asserts
  that nothing is returned or changed.
- Secondary dataset references inside request bodies (processing inputs, DEMs, section and model sources) must
  belong to the authorised project.
- Uploads are private to the uploading account.
- Re-opening a project file can overwrite a project only for an editor of that project; otherwise it creates a
  new project.
- Lineage never reveals datasets or runs of projects the caller cannot read.

**Audit**
- Append-only `audit_events`: every state-changing request (account, method, path, status, project, client
  address) plus all authentication and account-administration events.
- No request bodies or secrets are recorded.
- Processing runs record the submitting account.

**Input and file handling**
- **Uploads**:
  - size limit (`TERRAFORGE_MAX_UPLOAD_BYTES`);
  - file names sanitised;
  - every storage path resolved and checked to stay inside the data directory (path traversal).
- **Zip archives**: entries sanitised, symlinks rejected, total expanded size capped (zip bombs). Backup archives
  are extracted with Python's `data` filter.
- **SQL**:
  - every value is a bound parameter;
  - user-supplied attribute names are passed as parameters to JSONB operators, never interpolated;
  - dynamic SQL fragments come from fixed whitelists;
  - identifiers are validated as UUIDs.
- **Validation**: Pydantic validates every request body. Tile coordinates, limits and tolerances are
  bounds-checked.
- **Raster calculator**: expressions are parsed into an AST and checked against a whitelist of operators and
  functions; there is no `eval`.

**HTTP**
- **Content-Security-Policy**:
  - `script-src 'self'`, `object-src 'none'`, `frame-ancestors 'none'`, `base-uri 'self'`;
  - images and fetches may reach any http(s) server, because users add their own WMS/XYZ layers.
  
  The browser E2E suite fails on any CSP violation.
- Further headers: `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: same-origin`,
  and `Cache-Control: no-store` on authentication and administration responses.
- Unknown `/api` paths answer 404. They never fall through to the web client.

**Data sovereignty and integrity**
- The server makes no outbound calls; scientific data is never sent to external services. External tile and WMS
  layers are requested by the browser only when the user adds them.
- Originals are preserved and checksummed (multi-file sources included); processing never overwrites inputs.
  Feature edits are recorded in an append-only edit log.
- Migrations are managed by Alembic.

**Containers and dependencies**
- The image runs as a non-root user and has a health check. The database port is not published.
- Dependency audit, 2026-11-25:
  - `npm audit`: 0 vulnerabilities;
  - `pip-audit` over the exact package set of the application image: no known vulnerabilities.
  
  Licences: [docs/dependency-licenses.md](docs/dependency-licenses.md).

## Backups

`scripts/backup.py create|verify|restore` backs up the database and dataset files together, with checksums and
schema-version checks. See [docs/operations.md §6](docs/operations.md#6-backups-and-restore). After a restore,
*Validate project* re-verifies every original file.

## Known limitations

- **Accounts**: local only, with no single sign-on (OIDC/LDAP) or multi-factor authentication yet. For those,
  place an authenticating reverse proxy in front.
- **Login throttling** is per server process.
- **Long-running jobs** keep running after the submitting account is deactivated.
- **Audit retention** is manual.
- **Uploads**: an uploaded but never-imported file stays in the staging area until removed by an operator.

## Reporting a vulnerability

Please report vulnerabilities privately to the maintainers (contact to be defined when the repository is published), not in public issues. We aim to acknowledge reports within 7 days.
