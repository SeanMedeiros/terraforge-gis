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
    # Directory containing a built frontend (served at "/" when present).
    frontend_dist: Path | None = field(
        default_factory=lambda: Path(p).resolve() if (p := _env("FRONTEND_DIST", "")) else None
    )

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
