# Desktop application

<!-- docs-header -->
[Documentation](README.md) › Installation and operation

> How the offline desktop application works, its security model, the licences of the bundled software, and how installers are built and released.
<!-- /docs-header -->

<!-- toc -->
**Contents**

- [How it works](#how-it-works)
- [Building](#building)
- [Licences of the bundled software](#licences-of-the-bundled-software)
- [Releases](#releases)
- [Limitations](#limitations)
<!-- /toc -->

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
backend. conda-forge was chosen because it provides PostgreSQL **with PostGIS** for Linux and macOS (Intel and ARM).
The embedded-PostgreSQL packages (pgserver, zonky binaries) do not include PostGIS.

**Moved runtime (relocation).** Conda packages contain paths of the prefix they were installed into, here the CI
runner's build folder, which does not exist on the user's computer. Three things depend on them, and the launcher
fixes each at start-up (`backend/terraforge/desktop.py`):
- **PostgreSQL** finds its `share` and library folders (timezone sets, `postgres.bki`, extensions, `postgis-3.so`)
  through compiled-in paths and refuses to initialise a cluster elsewhere. When `pg_config --sharedir` points to a
  folder that does not exist, the launcher writes copies of `initdb`, `pg_ctl` and `postgres` to
  `<user data>/pg-runtime/bin` with the compiled prefix replaced in their strings (NUL-padded, the method conda itself
  uses; the new path must not be longer, otherwise a short temporary folder is used). `share`, `lib` and `etc` there
  are links to the bundled runtime, refreshed at every start (an AppImage is mounted at a new path each time). On
  macOS the copies are signed ad hoc (`codesign -s -`). The copies are rebuilt when the bundled programs change
  (SHA-256 in `relocation.json`).
- **GDAL and PROJ** data: `GDAL_DATA`, `PROJ_DATA`/`PROJ_LIB` and `GDAL_DRIVER_PATH` are set to the bundled folders.
- **TLS certificates** for libcurl inside GDAL and PROJ: `SSL_CERT_FILE` and `CURL_CA_BUNDLE`.

Variables already set in the environment are kept. Windows uses the EnterpriseDB PostgreSQL, which is relocatable.
The Desktop workflow runs the smoke test twice more after **moving** the runtime to a folder with a space in its
name, on all four platforms; the smoke test checks PostGIS, a PROJ transformation in the server, and GDAL, PROJ and
pyogrio data in Python. It then moves the build runtime away and **installs and starts the application** on each
platform (Linux: the .deb under Xvfb; macOS: the signed .app copied to another folder; Windows: the NSIS installer run
silently for the current user), waits for "Server ready", closes the window and checks that PostgreSQL stopped; the
screenshots are kept as workflow artifacts. Releases 0.22.0–0.27.0 lacked this: on Linux (and probably macOS) the installed
application could not initialise its database.

conda-forge publishes no PostGIS for **Windows**. There the same environment is used without PostgreSQL, plus the
official EnterpriseDB PostgreSQL 17 binaries and the official OSGeo PostGIS bundle built for them, in `runtime/pgsql`.
This is the combination the PostGIS project documents for Windows. From the OSGeo bundle, which also ships pgRouting,
MobilityDB, GUI tools and many libraries, `build_env.py` takes only:
- the `postgis` extension (`postgis-3.dll`, its control and SQL files, and the PROJ data it loads);
- the DLLs `postgis-3.dll` actually imports, computed from the PE import tables (16 DLLs with PostGIS 3.7.0).

Where both archives ship a DLL of the same name, the EnterpriseDB copy is kept. It is the one the server was built
with, and it is newer (for example OpenSSL 3.0.20 instead of 3.0.7). The StackBuilder GUI and its wxWidgets DLLs are
left out.

Every DLL taken from the bundle must have an entry in `WIN_BUNDLE_COMPONENTS` (component, version, licence, source
archive), and the embedded version resource is checked where one exists. A new bundle that needs another library
therefore stops the build until the library has been reviewed.

At start-up the launcher's smoke test calls `postgis_full_version()` and a reprojection (EPSG:4674 → 31983, compared
with the PROJ reference value to 1 cm), so a missing DLL or PROJ database fails in CI, not on a user's machine.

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
- `share/terraforge/LICENSE`, `NOTICE` and `THIRD_PARTY_NOTICES.md`: TerraForge GIS's own licence, notice and
  third-party notices (from 0.25.0; the build fails if they are missing);
- `share/terraforge/bundled-packages.json` and `THIRD_PARTY_BUNDLE.md`: every package (about 230), with its
  version, licence, home page, and the exact source archive URL and SHA-256 from its conda-forge recipe;
- `share/terraforge/licenses/<package>/`: the licence texts.

About 30 packages are copyleft: GPL (e.g. PostGIS, readline), LGPL (e.g. GEOS, psycopg), EUPL (GemPy) and MPL.
They are unmodified and used as separate programs or dynamically loaded libraries. **Whoever distributes the
installers must also make the corresponding source available.** `build_env.py --copyleft-sources DIR` downloads
exactly those archives and verifies their checksums, takes PyPI sdists from the PyPI JSON API (with their SHA-256),
and writes `SOURCES.json`. A component without a downloadable source is recorded as missing. Licences that are copyleft
only through the GCC Runtime Library Exception (compiler runtimes) carry no source obligation and are skipped. The
TerraForge code itself is Apache-2.0.

## Releases

Pushing a tag `vX.Y.Z` runs the Desktop workflow in release mode:
1. Each platform job checks that the tag equals every version string in the repository (`tauri.conf.json`,
   `package.json`, `Cargo.toml`, `pyproject.toml`, `terraforge/__init__.py`, `CITATION.cff`) and that
   `docs/releases/vX.Y.Z.md` exists.
2. Each job builds and tests as usual and uploads its package manifest (`bundled-packages.json`).
3. The `release` job (Linux) runs `release_assets.py sources`. For each platform manifest it downloads the source
   archive of every copyleft component, verifies it against the recipe checksum, and fetches archives shared between
   platforms only once. It tries the recipe's mirrors and GNU mirrors, and uses an upstream repository tag for
   wheel-only PyPI packages. An archive whose only upstream host has proved unreliable (JBIG-KIT, for the Windows
   bundle) is pinned by SHA-256 and also kept in `desktop/third_party/sources/` as a last-resort mirror. Doing this in
   one job keeps network failures from discarding the builds: only this job needs to be re-run
   (`rerun-failed-jobs`). The same applies when a build job is not picked up by a hosted runner.
4. It then runs `release_assets.py assemble`. This gives the five installers uniform names,
   merges the sources of all platforms (identical archives once; the same name with different content is an error),
   and **refuses to publish if any copyleft component lacks its source**. It then packs the sources into
   `TerraForge-GIS_<version>_third-party-sources.tar`, with `SOURCES.json`, a README and the per-platform manifests,
   writes `SHA256SUMS`, and creates the GitHub release with the notes file.

A manual run with the `sources` option does steps 2–4 without publishing (dry run).

To make a release: bump the six version strings, write `docs/releases/vX.Y.Z.md`, commit, and run the dry run if
packaging changed. Then create the tag in either of two ways:
- `git tag -a vX.Y.Z -m "…" && git push origin vX.Y.Z`;
- in the GitHub interface (**Releases ▸ Draft a new release ▸ Choose a tag ▸** type `vX.Y.Z` ▸ *Create new tag on
  publish*, target `main` ▸ **Publish release**; title and text can stay empty).

Either way the workflow builds everything again, attaches the assets, and sets the title and notes from the notes file.

### Zenodo archive and DOI

Once the repository is enabled in Zenodo (zenodo.org ▸ Settings ▸ GitHub), each published release is archived
there and receives a DOI. Zenodo reads the record metadata from `.zenodo.json` (title, author, licence, keywords,
description) and takes the version from the tag. `CITATION.cff` is not used by Zenodo; it feeds GitHub's
"Cite this repository" box, and its `version` must match the tag (checked as above). A Zenodo record cannot be
deleted, so review `.zenodo.json` before the first archived release. Releases published before the integration was
enabled are not archived: the first archived release is 0.41.0 (concept DOI 10.5281/zenodo.25308740, version DOI
10.5281/zenodo.25308741). After each release, the version DOI can be added to the `identifiers` of `CITATION.cff`
(DataCite, `https://api.datacite.org/dois/<doi>`, lists the version's concept DOI under `IsVersionOf`).

## Limitations

- **Size:** installers are 0.3–0.65 GB, because the runtime includes the whole geospatial and scientific stack.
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
