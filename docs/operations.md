# Operations guide: deployment, accounts, backups, upgrades

<!-- docs-header -->
[Documentation](README.md) › Installation and operation

> Running a TerraForge GIS server: deployment modes, Docker Compose, TLS, accounts and roles, the audit log, backups, upgrades and hardening.
<!-- /docs-header -->

<!-- toc -->
**Contents**

- [1. Choosing a mode](#1-choosing-a-mode)
- [2. Docker Compose deployment](#2-docker-compose-deployment)
- [3. TLS and reverse proxy](#3-tls-and-reverse-proxy)
- [4. Accounts and projects](#4-accounts-and-projects)
- [5. Audit log](#5-audit-log)
- [6. Backups and restore](#6-backups-and-restore)
- [7. Upgrading](#7-upgrading)
- [8. Hardening checklist](#8-hardening-checklist)
<!-- /toc -->

This guide is for whoever runs a TerraForge GIS server. The procedures below were executed end to end with Docker
Compose 2 / Docker 29 and natively on Ubuntu 24.04 (PostgreSQL 16, PostGIS 3.4).

## 1. Choosing a mode

| `TERRAFORGE_AUTH_MODE` | Use it for | Behaviour |
|---|---|---|
| `local` (Docker Compose default) | any server reachable by more than one person | sign-in required; projects private to their members |
| `none` (native default) | a personal workstation where only you can reach the port | no sign-in; you act as administrator |

`none` provides **no protection at all**. Use it only when the server listens on `127.0.0.1` or on a network
nobody else can reach.

## 2. Docker Compose deployment

```bash
cp .env.example .env
# edit .env: POSTGRES_PASSWORD (long random), TERRAFORGE_ADMIN_EMAIL and TERRAFORGE_ADMIN_PASSWORD
docker compose up -d --build
docker compose ps                    # both services "healthy" after ~1 minute
```

Open `http://<server>:8000` and sign in as the administrator. Then:

1. Change the password (user menu → *Change password*).
2. Remove `TERRAFORGE_ADMIN_PASSWORD` from `.env`; it is only used while no account exists.

Instead of putting the administrator in `.env`, you can leave both variables empty and create the account
interactively:

```bash
docker compose exec app python -m terraforge.cli create-user --admin --email you@example.org --name "Your Name"
```

The container's start-up sequence:
1. Waits for PostgreSQL.
2. Applies database migrations (`alembic upgrade head`).
3. Starts the server.

The image has a `HEALTHCHECK` on `/api/system/health`. Data lives in two named volumes:

| Volume | Contents |
|---|---|
| `pgdata` | the PostgreSQL cluster |
| `tfdata` | `/data`: dataset files and the upload staging area |

### Building behind a TLS-intercepting proxy

Corporate proxies that re-sign HTTPS break `npm ci`, `pip install` and `apt-get` inside the build. Pass the
proxy's CA bundle as a build secret. It is used only during those steps and is not stored in the image.

```bash
TERRAFORGE_BUILD_NETWORK=host TERRAFORGE_BUILD_CA_BUNDLE=/path/to/ca-bundle.crt docker compose build
# or: docker build --network host --secret id=ca_bundle,src=/path/to/ca-bundle.crt -t terraforge .
```

## 3. TLS and reverse proxy

Serve the application over HTTPS whenever it leaves a trusted LAN; session cookies travel with every request.
Example with Caddy (automatic certificates):

```
gis.example.org {
    reverse_proxy 127.0.0.1:8000
    request_body {
        max_size 2GB
    }
}
```

With nginx, set `client_max_body_size 2g;`, `proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;` and
`proxy_set_header X-Forwarded-Proto $scheme;`. Then, in `.env`:

| Setting | Purpose |
|---|---|
| `TERRAFORGE_FORWARDED_ALLOW_IPS` = the proxy's address as the app container sees it | Only these addresses may set `X-Forwarded-For`/`-Proto`. The audit log and login throttling then see real client addresses, and HTTPS is detected for the `Secure` cookie flag. Headers from other addresses are ignored. |
| `TERRAFORGE_COOKIE_SECURE=true` | Recommended once HTTPS is in place. |
| `TERRAFORGE_CORS_ORIGINS=https://gis.example.org` | |
| `TERRAFORGE_PORT=127.0.0.1:8000` | Publishes the app port only to the proxy. |

## 4. Accounts and projects

- **Administrators**:
  - create accounts (user menu → *Administration*, or the CLI);
  - reset passwords, which signs the account out everywhere;
  - deactivate accounts, which signs them out immediately and blocks sign-in;
  - see every project and read the audit log.
  
  The last active administrator cannot be removed.
- **Projects** are private to their members:

  | Role | Can |
  |---|---|
  | `viewer` | read everything, run read-only tools (stereonet, spatial selection, validation, previews) and duplicate the project into a project of their own |
  | `editor` | viewer, plus import, edit, process and save |
  | `owner` | editor, plus manage members and delete the project |

  Whoever creates a project becomes its owner. A project must keep at least one owner. Owners share a project
  from the user menu → *Sharing & members*.
- **Concealment**: a project you are not a member of answers *404 Not Found*, exactly like one that does not
  exist, so project identifiers cannot be probed. Uploads are private to the account that uploaded them.
- **Migrating from `none` to `local`**: projects created in single-user mode have no members. After switching,
  only administrators see them; an administrator adds the right people under *Sharing & members*.
- **Passwords**:
  - at least 10 characters, with trivial choices rejected; there are no composition rules, following
    NIST SP 800-63B;
  - stored as scrypt hashes (N = 2¹⁵, r = 8, p = 1, random 16-byte salt);
  - a password change signs out the account's other sessions.
- **Sessions**:
  - a random 256-bit token in an `HttpOnly`, `SameSite=Strict` cookie; the database stores only its SHA-256;
  - absolute lifetime `TERRAFORGE_SESSION_TTL_HOURS` (default 12 h);
  - scripts can sign in with `{"issue_token": true}` and send `Authorization: Bearer <token>`.
- **Throttling**: after `TERRAFORGE_LOGIN_MAX_FAILURES` (10) failed sign-ins within
  `TERRAFORGE_LOGIN_WINDOW_MINUTES` (15), from one address or for one account, further attempts get HTTP 429.
  The counters live in the server process; behind a load balancer with several instances, add a rate limit at
  the proxy.

CLI summary (inside the container: `docker compose exec app python -m terraforge.cli …`):

```
create-user --email E [--name N] [--admin] [--password-stdin]
reset-password --email E [--password-stdin]
activate --email E   |   deactivate --email E   |   list-users
```

Passwords are prompted for, or read from standard input. They are never accepted as arguments, which would
leak into shell history.

## 5. Audit log

The `audit_events` table records:
- every state-changing API request (method, path, status, account, client address and project);
- sign-in, failed sign-in, throttling, sign-out and password changes;
- account administration, including CLI actions.

Request bodies and passwords are never recorded. Administrators browse the log under *Administration → Audit log*
or with `GET /api/admin/audit?action=&user_email=&project_id=&limit=&offset=`.

Processing provenance also records the submitting account (`processing_runs.submitted_by`).

The audit log is append-only from the application's point of view and is never pruned automatically. To archive
old events, export and delete them with SQL at your own retention policy.

## 6. Backups and restore

`scripts/backup.py` (Python standard library only, run on the host) writes a directory containing:

| File | Contents |
|---|---|
| `database.dump` | `pg_dump -Fc`: projects, features, sections, accounts, audit log, provenance |
| `data.tar.gz` | the `datasets/` tree: rasters, point clouds, models and original files |
| `manifest.json` | time, schema revision, application version, SHA-256 and size of both files |

```bash
python3 scripts/backup.py create --compose                 # online backup → ./backups/terraforge-backup-<UTC>/
python3 scripts/backup.py create --compose --stop-app      # stops the app meanwhile: strictly consistent
python3 scripts/backup.py verify backups/terraforge-backup-20261125T121613Z
python3 scripts/backup.py restore --compose backups/terraforge-backup-20261125T121613Z --yes
```

Options for non-default setups:
- `-p <project>`, `-f <compose file>` and `--env-file <file>` when the stack does not use the defaults.
- For a native installation use `--bare`. It uses the local `pg_dump`/`pg_restore`, which must have the server's
  major version, together with `TERRAFORGE_DATABASE_URL` and `TERRAFORGE_DATA_DIR`.

How it behaves:
- **Compose mode** runs `pg_dump`/`pg_restore` inside the `db` container, so their version always matches.
- **Before anything changes**, the tool checks the compose configuration and database availability.
- **Restore order**:
  1. Verifies the checksums.
  2. Refuses a backup whose schema is newer than the installed code.
  3. Stops the app.
  4. Replaces the dataset files.
  5. Restores the database in a single transaction.
  6. Restarts the app. An older schema is then upgraded automatically.
- **Online backups**: the database dump is a consistent snapshot. A dataset deleted while the file archive is
  being written could leave a database row without files. Use `--stop-app` for scheduled backups if that
  matters.
- **Uploads**: files that were uploaded but never imported are not backed up.
- **Contents**: backups contain password hashes and all project data. They are written with mode 0700/0600;
  store them encrypted and off-site.
- **Web-service credentials**: the database holds them encrypted. Their key, `<data dir>/secrets/service-credentials.key`
  or `TERRAFORGE_CREDENTIALS_KEY`, is deliberately not in the backup, so a stolen backup does not reveal them. Keep a
  copy of the key elsewhere. A restore onto a server without the key works, but every saved credential then answers
  "cannot be decrypted" and must be entered again.

**Verify a restore** in the application with *Project → Validate project* (checksums of every original file), or
with `GET /api/projects/{id}/validate?verify_checksums=true`.

Tested procedure:
1. Back up the demo project (43 datasets).
2. Delete the project.
3. Restore.
4. Confirm that project state, tiles, the point-cloud preview, the 3-D model and the original-file checksums
   are all intact.

A tampered dump is detected by `verify`.

A scheduled backup can be set up with cron, for example:

```
15 2 * * *  cd /opt/terraforge-gis && python3 scripts/backup.py create --compose --out /srv/backups >> /var/log/terraforge-backup.log 2>&1
```

Prune old backup directories by your own retention rule.

## 7. Upgrading

```bash
python3 scripts/backup.py create --compose --stop-app
git pull
docker compose up -d --build        # migrations run automatically at start-up
```

Migrations are forward-only in normal operation (`alembic downgrade` exists for development). To return to an
older version, restore the backup taken before the upgrade with that version's code.

## 8. Hardening checklist

- [ ] `TERRAFORGE_AUTH_MODE=local` on any shared server, with HTTPS via a reverse proxy and `TERRAFORGE_COOKIE_SECURE=true`.
- [ ] Long random `POSTGRES_PASSWORD`. The database port is not published by the compose file; keep it that way.
- [ ] `TERRAFORGE_ADMIN_PASSWORD` removed from `.env` after the first sign-in.
- [ ] `TERRAFORGE_FORWARDED_ALLOW_IPS` limited to the proxy.
- [ ] `TERRAFORGE_MAX_UPLOAD_BYTES` and the proxy body limit sized for your data.
- [ ] Web-service credential key (`<data dir>/secrets/service-credentials.key`, or `TERRAFORGE_CREDENTIALS_KEY`) copied somewhere safe, separately from the backups.
- [ ] `TERRAFORGE_OGC_ALLOW_PRIVATE` left unset (private addresses refused) unless intranet map servers are needed; outgoing traffic from the server filtered by a firewall.
- [ ] Daily backups copied off the host; a restore rehearsed.
- [ ] Host firewall, OS updates, Docker updates.
