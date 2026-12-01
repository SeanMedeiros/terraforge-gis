"""Desktop mode: the per-session access guard and the launcher's discovery helpers.

The full launcher (initdb as an ordinary user, private cluster, migrations, server, smoke round trip) runs in CI on
Linux, Windows and macOS with the conda-forge PostgreSQL/PostGIS packaged with the application (desktop workflow)."""

from __future__ import annotations

from urllib.parse import unquote, urlparse

import pytest
from fastapi.testclient import TestClient

from terraforge import desktop as D
from terraforge.config import get_settings


@pytest.fixture
def desktop_client(monkeypatch):
    monkeypatch.setenv("TERRAFORGE_DESKTOP_TOKEN", "s3cret-token")
    get_settings.cache_clear()
    from terraforge.main import create_app

    try:
        with TestClient(create_app()) as c:
            yield c
    finally:
        monkeypatch.delenv("TERRAFORGE_DESKTOP_TOKEN")
        get_settings.cache_clear()


def test_guard_requires_the_session_token(desktop_client):
    c = desktop_client
    assert c.get("/api/projects").status_code == 401
    assert c.get("/api/system/health").status_code == 401
    r = c.get("/")
    assert r.status_code == 401 and "desktop session" in r.text
    assert c.get("/desktop/session", params={"token": "wrong"}, follow_redirects=False).status_code == 401
    assert c.get("/api/projects", headers={"X-TerraForge-Desktop-Token": "wrong"}).status_code == 401
    # header (launcher health check)
    assert c.get("/api/projects", headers={"X-TerraForge-Desktop-Token": "s3cret-token"}).status_code == 200
    # cookie set by the session URL the application window opens first
    r = c.get("/desktop/session", params={"token": "s3cret-token"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/"
    sc = r.headers["set-cookie"].lower()
    assert "tf_desktop=" in sc and "httponly" in sc and "samesite=strict" in sc
    assert c.get("/api/projects").status_code == 200  # the client now carries the cookie
    c.cookies.clear()
    assert c.get("/api/projects").status_code == 401


def test_without_token_setting_the_guard_is_off(client):
    assert get_settings().desktop_token == ""
    assert client.get("/api/projects").status_code == 200


def _fake_pg(root, with_postgis: bool):
    """A PostgreSQL install layout (no pg_config: the launcher falls back to <prefix>/share/postgresql)."""
    exe = ".exe" if D.EXE else ""
    b = root / "bin"
    b.mkdir(parents=True)
    for n in ("pg_ctl", "initdb", "postgres"):
        (b / f"{n}{exe}").write_text("")
    ext = root / "share" / "postgresql" / "extension"
    ext.mkdir(parents=True)
    if with_postgis:
        (ext / "postgis.control").write_text("default_version = '3.5.3'\n")
        (ext / "postgis--3.5.3.sql").write_text("")
    return b


def test_launcher_discovery(tmp_path, monkeypatch):
    # independent of the machine: CI runs PostGIS in a container, so the runner's own binaries have none
    good = _fake_pg(tmp_path / "good", True)
    bad = _fake_pg(tmp_path / "bad", False)
    assert D.find_pg_bin(str(good)) == good
    monkeypatch.setenv("TERRAFORGE_PG_BIN", str(good))
    assert D.find_pg_bin(None) == good
    D.check_postgis(good)
    with pytest.raises(D.LauncherError, match="PostGIS is not installed"):
        D.check_postgis(bad)
    monkeypatch.delenv("TERRAFORGE_PG_BIN")
    monkeypatch.setattr(D.sys, "prefix", str(tmp_path / "noenv"))
    monkeypatch.setattr(D.shutil, "which", lambda *_: None)
    with pytest.raises(D.LauncherError, match="not found"):
        D.find_pg_bin(str(tmp_path / "nothing"))
    assert (D.find_alembic_dir(None) / "env.py").exists()
    p1, p2 = D.free_port(), D.free_port()
    assert 1024 < p1 < 65536 and 1024 < p2 < 65536
    # the database URL quotes the password
    c = D.Cluster(good, tmp_path)
    tmp_path.joinpath("pg.secret").write_text("a/b@c:d%e")
    c.port = 5555
    u = urlparse(c.url().replace("postgresql+psycopg", "postgresql"))
    assert unquote(u.password) == "a/b@c:d%e" and u.hostname == "127.0.0.1" and u.port == 5555
    assert not (tmp_path / "pgdata").exists()  # nothing is created until init() runs
