# Desktop application

The desktop application runs the same TerraForge GIS for a single user, offline, with no server administration. It
is a Tauri window around the web interface, plus a private database and server that live only while the window is
open.

## How it works

```
TerraForge GIS (Tauri, Rust)
  ├─ splash page (bundled)  ──►  once the server is ready: http://127.0.0.1:<port>/desktop/session?token=…
  └─ runtime/bin/python -m terraforge.desktop --watch-stdin --data-dir <user data>
        ├─ PostgreSQL 17/18 + PostGIS (private cluster in <user data>/pgdata, 127.0.0.1 only, no Unix socket)
        ├─ schema migrations
        └─ TerraForge server (uvicorn) on 127.0.0.1:<free port>, auth mode "none", desktop token required
```

**Runtime:** a conda-forge environment bundled with the installer (`desktop/environment.yml`, about 0.85 GB). It
contains Python 3.12, PostgreSQL (17 or 18, the major PostGIS is built for on each platform), PostGIS, GDAL, PROJ, GEOS, the scientific stack, GemPy, SimPEG and the
backend. conda-forge was chosen because it provides relocatable PostgreSQL **with PostGIS** for Linux and macOS (Intel
and ARM). The embedded-PostgreSQL packages (pgserver, zonky binaries) do not include PostGIS.

conda-forge publishes no PostGIS for **Windows**. There the same environment is used without PostgreSQL, plus the
official EnterpriseDB PostgreSQL 17 binaries and the official OSGeo PostGIS bundle built for them, both overlaid in
`runtime/pgsql`. This is the combination the PostGIS project documents for Windows.

**User data:**
- **Location:** the OS application-data folder for `org.terraforge.gis`:
  - Linux: `~/.local/share/org.terraforge.gis`;
  - Windows: `%APPDATA%\org.terraforge.gis`;
  - macOS: `~/Library/Application Support/org.terraforge.gis`.
- **Override:** the environment variable `TERRAFORGE_DESKTOP_DATA`.
- **Contents:** `pgdata/` (database), `files/` (imported and derived datasets), `logs/` (`launcher.log`,
  `postgresql.log`) and `pg.secret` (database password, readable by the user only).
- **Backups:** back up the whole folder while the application is closed.

**Security:**
- The database listens on 127.0.0.1 with SCRAM authentication and a random password.
- The server listens on 127.0.0.1 and accepts only requests that carry the random per-session token. The window
  receives it once through `/desktop/session`, as an HttpOnly, SameSite=Strict cookie. The launcher uses a header for
  its health check.
- Other local users or processes, and web pages trying to reach the port (including DNS rebinding), get 401.
- The window can only navigate to the bundled pages and to the local server.
- The application pages get no Tauri commands: the only capability is for the bundled splash page.

**Lifecycle:**
- On start, the launcher stops a PostgreSQL left running by a session that crashed.
- Closing the window closes the launcher's standard input, so the server and PostgreSQL stop cleanly. This also
  happens when the application is killed, because the pipe closes.
- A launcher that has not exited 30 s after the window closed is killed.

**Downloads** (CSV, VTI, SVG, PNG, project packages) are saved to the user's Downloads folder.

## Building

```bash
cd frontend && npm ci && npm run build && cd ..
python desktop/scripts/build_env.py --out desktop/src-tauri/resources/runtime   # needs network once
cd desktop && npm ci && npx tauri build                                          # Rust toolchain + platform SDK
```

- **Linux build dependencies:** `libwebkit2gtk-4.1-dev librsvg2-dev libayatana-appindicator3-dev patchelf`.
- **Windows:** WebView2, which is included in Windows 10/11.
- **macOS:** the Xcode command-line tools.

**CI:** `.github/workflows/desktop.yml` builds all four platforms (manually, on tags `v*`, and when the desktop
files change). For each OS it:
- builds the runtime;
- runs the launcher smoke test twice (create, then reuse the cluster);
- runs the Rust tests;
- produces the installer: `.deb` and AppImage on Linux, NSIS `.exe` on Windows, `.dmg` on macOS arm64 and x64.

On Linux it also installs the `.deb`, starts the application under Xvfb (with a screenshot artifact), and checks
that closing it stops PostgreSQL.

**Development without packaging:**

```bash
python -m terraforge.desktop --data-dir /tmp/tf-desktop          # uses PostgreSQL/PostGIS from PATH or TERRAFORGE_PG_BIN
TERRAFORGE_DESKTOP_PYTHON=$(which python3) npx tauri dev          # the window with that Python
```

`initdb` refuses to run as root; run the desktop application as an ordinary user.

## Licences of the bundled software

The installer redistributes binaries under their own licences. `build_env.py` writes these files into the runtime:
- `share/terraforge/bundled-packages.json` and `THIRD_PARTY_BUNDLE.md`: every package (about 230), with its
  version, licence, home page, and the exact source archive URL and SHA-256 from its conda-forge recipe;
- `share/terraforge/licenses/<package>/`: the licence texts.

About 30 packages are copyleft: GPL (e.g. PostGIS, readline), LGPL (e.g. GEOS, psycopg), EUPL (GemPy) and MPL.
They are unmodified and used as separate programs or dynamically loaded libraries. **Whoever distributes the
installers must also make the corresponding source available.** `build_env.py --copyleft-sources DIR` downloads
exactly those archives and verifies their checksums; publish them with each release (e.g. as release assets). The
TerraForge code itself is Apache-2.0.

## Limitations

- **Size:** installers are 0.5–0.6 GB, because the runtime includes the whole geospatial and scientific stack.
- **Unsigned installers:**
  - Windows SmartScreen and macOS Gatekeeper warn on first start (macOS: right-click ▸ Open).
  - Signing needs a Windows code-signing certificate and an Apple Developer ID with notarization. The Tauri
    configuration accepts both through its standard environment variables.
- **No automatic updates.**
- **Verification depth:** the Desktop CI verifies, on all four platforms, the runtime, the launcher (as an ordinary
  user), the Rust tests and the installer. Only on Linux does it also install the package and open the window
  automatically. On Windows and macOS the window has not yet been opened by an automated test.
- **Single user:** the desktop server runs in `none` auth mode behind the session token. For several users, deploy
  the server (Docker Compose).
- **Separate data:** the desktop database (PostgreSQL 17/18) is separate from any server deployment (PostgreSQL 16).
  Move projects with project packages (export/import).
