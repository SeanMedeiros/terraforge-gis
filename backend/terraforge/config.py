"""Environment-based configuration.

All settings come from environment variables prefixed ``TERRAFORGE_`` so the
same code runs in local development, Docker Compose and self-hosted servers.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path


def _env(name: str, default: str) -> str:
    return os.environ.get(f"TERRAFORGE_{name}", default)


def _opt_bool(v: str) -> bool | None:
    v = v.strip().lower()
    if not v:
        return None
    if v in ("1", "true", "yes", "on"):
        return True
    if v in ("0", "false", "no", "off"):
        return False
    raise ValueError(f"TERRAFORGE_OGC_ALLOW_PRIVATE must be true or false, not {v!r}")


@dataclass(frozen=True)
class Settings:
    database_url: str = field(
        default_factory=lambda: _env(
            "DATABASE_URL", "postgresql+psycopg://terraforge:terraforge@localhost:5432/terraforge"
        )
    )
    data_dir: Path = field(default_factory=lambda: Path(_env("DATA_DIR", "./var/data")).resolve())
    # Maximum size of a single uploaded file (bytes). Default 2 GiB.
    max_upload_bytes: int = field(default_factory=lambda: int(_env("MAX_UPLOAD_BYTES", str(2 * 1024**3))))
    # Number of worker threads for asynchronous processing jobs.
    job_workers: int = field(default_factory=lambda: int(_env("JOB_WORKERS", "2")))
    cors_origins: tuple[str, ...] = field(
        default_factory=lambda: tuple(
            o.strip() for o in _env("CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",") if o.strip()
        )
    )
    # Authentication: "none" = single-user local workstation (no login; every request acts as the local
    # administrator) or "local" = multi-user accounts stored in the database (required for shared servers).
    auth_mode: str = field(default_factory=lambda: _env("AUTH_MODE", "none").strip().lower())
    # Absolute lifetime of a login session.
    session_ttl_hours: float = field(default_factory=lambda: float(_env("SESSION_TTL_HOURS", "12")))
    # "auto" marks the session cookie Secure when the request arrived over HTTPS (honouring X-Forwarded-Proto
    # from trusted proxies); "true"/"false" force it.
    cookie_secure: str = field(default_factory=lambda: _env("COOKIE_SECURE", "auto").strip().lower())
    # Optional bootstrap administrator, created at start-up only when the user table is empty.
    admin_email: str = field(default_factory=lambda: _env("ADMIN_EMAIL", "").strip())
    admin_password: str = field(default_factory=lambda: _env("ADMIN_PASSWORD", ""), repr=False)
    # Failed logins allowed per client address and per account within the window before HTTP 429.
    login_max_failures: int = field(default_factory=lambda: int(_env("LOGIN_MAX_FAILURES", "10")))
    login_window_minutes: float = field(default_factory=lambda: float(_env("LOGIN_WINDOW_MINUTES", "15")))
    # Desktop application: random per-session token required on every request (see terraforge.desktop_guard).
    desktop_token: str = field(default_factory=lambda: _env("DESKTOP_TOKEN", ""), repr=False)
    # OGC/STAC client: may the server contact private, loopback and link-local addresses? Unset: only in auth mode
    # "none" (desktop and single-user installations); a multi-user server refuses them (request forgery).
    ogc_allow_private: bool | None = field(default_factory=lambda: _opt_bool(_env("OGC_ALLOW_PRIVATE", "")))
    # Directory containing a built frontend (served at "/" when present).
    frontend_dist: Path | None = field(
        default_factory=lambda: Path(p).resolve() if (p := _env("FRONTEND_DIST", "")) else None
    )

    def __post_init__(self) -> None:
        if self.auth_mode not in ("none", "local"):
            raise ValueError(f"TERRAFORGE_AUTH_MODE must be 'none' or 'local', not {self.auth_mode!r}")
        if self.cookie_secure not in ("auto", "true", "false"):
            raise ValueError("TERRAFORGE_COOKIE_SECURE must be auto, true or false")
        if self.session_ttl_hours <= 0:
            raise ValueError("TERRAFORGE_SESSION_TTL_HOURS must be positive")

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def datasets_dir(self) -> Path:
        return self.data_dir / "datasets"

    def ensure_dirs(self) -> None:
        for d in (self.data_dir, self.uploads_dir, self.datasets_dir):
            d.mkdir(parents=True, exist_ok=True)


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    s.ensure_dirs()
    return s
