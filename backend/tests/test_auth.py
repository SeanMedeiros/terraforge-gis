"""Multi-user mode (TERRAFORGE_AUTH_MODE=local): authentication, project roles, isolation and the audit trail."""

from __future__ import annotations

import re
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from terraforge.security import hash_password, needs_rehash, verify_password

from .conftest import SAMPLES, upload, wait_job

GPKG = SAMPLES / "synthetic_geology_utm23s.gpkg"
DEM = SAMPLES / "synthetic_dem_utm23s.tif"
PW = {"admin@example.org": "admin-pass-123", "alice@example.org": "alice-pass-123",
      "bob@example.org": "bob-pass-12345", "carol@example.org": "carol-pass-123"}


@pytest.fixture
def local_mode(monkeypatch):
    from terraforge.auth import login_limiter
    from terraforge.config import get_settings

    monkeypatch.setenv("TERRAFORGE_AUTH_MODE", "local")
    monkeypatch.setenv("TERRAFORGE_ADMIN_EMAIL", "admin@example.org")
    monkeypatch.setenv("TERRAFORGE_ADMIN_PASSWORD", PW["admin@example.org"])
    monkeypatch.setenv("TERRAFORGE_LOGIN_MAX_FAILURES", "5")
    get_settings.cache_clear()
    login_limiter.reset()
    yield
    get_settings.cache_clear()
    login_limiter.reset()


@pytest.fixture
def app(local_mode):
    from terraforge.main import create_app

    return create_app()


def _client(app, email: str | None = None) -> TestClient:
    c = TestClient(app)
    c.__enter__()  # runs the lifespan (bootstrap administrator)
    if email:
        r = c.post("/api/auth/login", json={"email": email, "password": PW[email]})
        assert r.status_code == 200, r.text
    return c


@pytest.fixture
def users(app):
    admin = _client(app, "admin@example.org")
    for e in ("alice@example.org", "bob@example.org", "carol@example.org"):
        r = admin.post("/api/admin/users", json={"email": e, "display_name": e.split("@")[0], "password": PW[e]})
        assert r.status_code == 201, r.text
    cl = {e.split("@")[0]: _client(app, e) for e in PW}
    cl["anon"] = _client(app)
    yield cl
    for c in cl.values():
        c.__exit__(None, None, None)


# ------------------------------------------------------------------------------------------------ primitives
def test_password_hashing():
    h = hash_password("correct horse battery")
    assert h.startswith("scrypt$32768$8$1$") and not needs_rehash(h)
    assert verify_password("correct horse battery", h)
    assert not verify_password("correct horse batterY", h)
    assert hash_password("correct horse battery") != h  # random salt
    assert not verify_password("x", "garbage") and not verify_password("x", "scrypt$1$1$1$AA==$AA==")


def test_settings_reject_unknown_mode(monkeypatch):
    from terraforge.config import Settings

    monkeypatch.setenv("TERRAFORGE_AUTH_MODE", "ldap")
    with pytest.raises(ValueError):
        Settings()


# ---------------------------------------------------------------------------------------------- sessions
def test_login_logout_and_status(users, app):
    anon = users["anon"]
    assert anon.get("/api/auth/status").json() == {"mode": "local", "authenticated": False, "setup_required": False}
    assert anon.get("/api/projects").status_code == 401
    assert anon.get("/api/system/health").status_code == 200  # public
    st = users["alice"].get("/api/auth/status").json()
    assert st["authenticated"] and st["user"]["email"] == "alice@example.org" and not st["user"]["is_admin"]

    c = _client(app)
    r = c.post("/api/auth/login", json={"email": "Alice@Example.org ", "password": PW["alice@example.org"]})
    cookie = r.headers["set-cookie"]
    assert r.status_code == 200 and "HttpOnly" in cookie and "SameSite=strict" in cookie.replace("Strict", "strict")
    assert "token" not in r.json()
    assert c.get("/api/projects").status_code == 200
    assert c.post("/api/auth/logout").status_code == 204
    c.cookies.clear()
    assert c.get("/api/projects").status_code == 401

    # Bearer token for scripts; the token is invalid after logout
    t = anon.post("/api/auth/login", json={"email": "bob@example.org", "password": PW["bob@example.org"],
                                          "issue_token": True}).json()["token"]
    h = {"Authorization": f"Bearer {t}"}
    assert anon.get("/api/projects", headers=h).status_code == 200
    assert anon.post("/api/auth/logout", headers=h).status_code == 204
    assert anon.get("/api/projects", headers=h).status_code == 401
    assert anon.get("/api/projects", headers={"Authorization": "Bearer forged"}).status_code == 401


def test_session_token_stored_hashed_and_expiry(users):
    from terraforge.db import session_factory
    from terraforge.models import AuthSession
    from terraforge.models import utcnow as now

    t = users["anon"].post("/api/auth/login", json={"email": "carol@example.org", "password": PW["carol@example.org"],
                                                    "issue_token": True}).json()["token"]
    with session_factory()() as db:
        rows = db.scalars(select(AuthSession)).all()
        assert all(r.token_sha256 != t and len(r.token_sha256) == 64 for r in rows)
        # expire every session: the next request is rejected and the row removed
        for r in rows:
            r.expires_at = now()
        db.commit()
    assert users["anon"].get("/api/projects", headers={"Authorization": f"Bearer {t}"}).status_code == 401
    assert users["alice"].get("/api/projects").status_code == 401


def test_wrong_password_and_rate_limit(users):
    anon = users["anon"]
    bad = {"email": "alice@example.org", "password": "wrong-password!"}
    for _ in range(5):
        assert anon.post("/api/auth/login", json=bad).status_code == 401
    r = anon.post("/api/auth/login", json={"email": "alice@example.org", "password": PW["alice@example.org"]})
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0
    # unknown accounts answer exactly like wrong passwords
    from terraforge.auth import login_limiter

    login_limiter.reset()
    r1 = anon.post("/api/auth/login", json={"email": "nobody@example.org", "password": "whatever-123"})
    r2 = anon.post("/api/auth/login", json={"email": "alice@example.org", "password": "whatever-123"})
    assert r1.status_code == r2.status_code == 401 and r1.json() == r2.json()


def test_password_change_and_policy(users, app):
    a = users["alice"]
    other = _client(app, "alice@example.org")  # second session of the same account
    r = a.post("/api/auth/password", json={"current_password": "nope-nope-nope", "new_password": "x" * 12})
    assert r.status_code == 403
    for weak in ("short", "aaaaaaaaaaaa", "alice@example.org"):
        r = a.post("/api/auth/password", json={"current_password": PW["alice@example.org"], "new_password": weak})
        assert r.status_code == 422, weak
    r = a.post("/api/auth/password", json={"current_password": PW["alice@example.org"], "new_password": "a-much-better-pass"})
    assert r.status_code == 204
    assert a.get("/api/projects").status_code == 200          # this session stays
    assert other.get("/api/projects").status_code == 401      # others are signed out
    assert users["anon"].post("/api/auth/login", json={"email": "alice@example.org",
                                                       "password": "a-much-better-pass"}).status_code == 200


def test_cross_origin_writes_rejected(users):
    a = users["alice"]
    r = a.post("/api/projects", json={"name": "x", "crs": "EPSG:4326"}, headers={"Origin": "https://evil.example"})
    assert r.status_code == 403
    r = a.post("/api/projects", json={"name": "x", "crs": "EPSG:4326"}, headers={"Origin": "http://testserver"})
    assert r.status_code == 201


# ------------------------------------------------------------------------------------------------ admin
def test_admin_user_management(users):
    admin, alice = users["admin"], users["alice"]
    assert alice.get("/api/admin/users").status_code == 403
    assert alice.post("/api/admin/users", json={"email": "x@example.org", "password": "long-enough-1"}).status_code == 403
    lst = admin.get("/api/admin/users").json()
    assert {u["email"] for u in lst} == set(PW)
    assert all("password" not in k for u in lst for k in u)
    assert admin.post("/api/admin/users", json={"email": "alice@example.org", "password": "long-enough-1"}).status_code == 422
    assert admin.post("/api/admin/users", json={"email": "not-an-email", "password": "long-enough-1"}).status_code == 422
    bob = next(u for u in lst if u["email"] == "bob@example.org")
    me = next(u for u in lst if u["email"] == "admin@example.org")
    # deactivating signs the account out at once
    assert admin.patch(f"/api/admin/users/{bob['id']}", json={"is_active": False}).json()["is_active"] is False
    assert users["bob"].get("/api/projects").status_code == 401
    assert users["anon"].post("/api/auth/login", json={"email": "bob@example.org", "password": PW["bob@example.org"]}).status_code == 401
    # the last administrator cannot be removed
    assert admin.patch(f"/api/admin/users/{me['id']}", json={"is_admin": False}).status_code == 409
    assert admin.patch(f"/api/admin/users/{me['id']}", json={"is_active": False}).status_code == 409


# --------------------------------------------------------------------------------------- authorisation
@pytest.fixture
def alice_project(users):
    a = users["alice"]
    p = a.post("/api/projects", json={"name": "Alice's survey", "crs": "EPSG:31983"}).json()
    up = upload(a, GPKG)
    item = up["items"][0]
    ds = a.post(f"/api/projects/{p['id']}/datasets/import?upload_id={up['upload_id']}",
                json={"path": item["path"], "layer": "structural_measurements"})
    assert ds.status_code == 201, ds.text
    up2 = upload(a, DEM)
    dem = a.post(f"/api/projects/{p['id']}/datasets/import?upload_id={up2['upload_id']}",
                 json={"path": up2["items"][0]["path"]}).json()
    job = a.post(f"/api/projects/{p['id']}/jobs", json={"operation": "terrain.hillshade", "inputs": {"dem": dem["id"]},
                                                       "parameters": {"azimuth": 315, "altitude": 45}}).json()
    run = wait_job(a, job["id"])
    assert run["status"] == "succeeded" and run["submitted_by"] == "alice@example.org"
    sec = a.post(f"/api/projects/{p['id']}/sections", json={
        "name": "A", "crs": "EPSG:31983", "line_crs": "EPSG:31983",
        "line": [[ds.json()["bounds_native"][0], ds.json()["bounds_native"][1]],
                 [ds.json()["bounds_native"][2], ds.json()["bounds_native"][3]]], "width": 100})
    assert sec.status_code == 201, sec.text
    return {"project": p, "dataset": ds.json(), "dem": dem, "run": run, "section": sec.json(), "upload": up}


def test_projects_are_private(users, alice_project):
    pid = alice_project["project"]["id"]
    assert [p["id"] for p in users["alice"].get("/api/projects").json()] == [pid]
    assert users["bob"].get("/api/projects").json() == []
    assert pid in [p["id"] for p in users["admin"].get("/api/projects").json()]
    assert users["bob"].get(f"/api/projects/{pid}").status_code == 404
    assert users["bob"].get(f"/api/projects/{uuid.uuid4()}").status_code == 404  # same answer as non-existent
    assert users["admin"].get(f"/api/projects/{pid}").status_code == 200


def _fill(path: str, ids: dict) -> str:
    def rep(m):
        name = m.group(1)
        return ids.get(name, {"z": "10", "x": "380", "y": "580", "fid": "1"}.get(name, "x"))

    return re.sub(r"\{(\w+)(?::path)?\}", rep, path)


def test_every_route_denies_non_members(users, alice_project, app):
    """Sweep the whole API with an authenticated outsider: nothing about Alice's project may be returned or changed."""
    ids = {"project_id": alice_project["project"]["id"], "dataset_id": alice_project["dataset"]["id"],
           "section_id": alice_project["section"]["id"], "run_id": alice_project["run"]["id"],
           "upload_id": alice_project["upload"]["upload_id"], "user_id": str(uuid.uuid4()),
           "schema_id": str(uuid.uuid4())}
    bob = users["bob"]
    checked = 0
    for path, ops in app.openapi()["paths"].items():
        if not any(k in path for k in ids):
            continue
        url = _fill(path, ids)
        for method in ops:
            r = bob.request(method.upper(), url, json={}, params={"path": "x", "line": "x", "fid": 1, "field": "x"})
            allowed = (403,) if path.startswith("/api/admin/") else (404, 422)
            assert r.status_code in allowed, f"{method.upper()} {path} -> {r.status_code} {r.text[:200]}"
            assert alice_project["project"]["name"] not in r.text
            checked += 1
    assert checked >= 60
    # nothing changed
    a = users["alice"]
    assert a.get(f"/api/projects/{ids['project_id']}").json()["name"] == "Alice's survey"
    assert a.get(f"/api/datasets/{ids['dataset_id']}").status_code == 200


def test_service_credentials_stay_in_their_project(users, alice_project):
    """A web-service credential can be used only by members of its project; viewers may use it, not manage it."""
    import base64

    a, b = users["alice"], users["bob"]
    pid = alice_project["project"]["id"]
    c = a.post(f"/api/projects/{pid}/ogc/credentials", json={
        "label": "Survey", "url": "https://maps.example.org/wms", "auth_type": "basic", "username": "u",
        "secret": "very-secret-value"})
    assert c.status_code == 201, c.text
    cid = c.json()["id"]
    t = base64.urlsafe_b64encode(b"https://maps.example.org/t/{z}/{x}/{y}.png").decode().rstrip("=")
    body = {"url": "https://maps.example.org/wms?service=WMS&request=GetCapabilities", "kind": "wms", "credential_id": cid}
    # An outsider: the credential does not exist for him.
    assert b.get(f"/api/ogc/proxy/{cid}/1/0/0", params={"t": t}).status_code == 404
    assert b.post("/api/ogc/inspect", json=body).status_code == 404
    assert b.get(f"/api/projects/{pid}/ogc/credentials").status_code == 404
    # A viewer may list (without secrets) but not create or delete.
    assert a.put(f"/api/projects/{pid}/members", json={"email": "bob@example.org", "role": "viewer"}).status_code == 200
    listed = b.get(f"/api/projects/{pid}/ogc/credentials")
    assert listed.status_code == 200 and "very-secret-value" not in listed.text
    assert b.post(f"/api/projects/{pid}/ogc/credentials", json={
        "label": "x", "url": "https://x.example.org", "auth_type": "bearer", "secret": "s"}).status_code == 403
    assert b.delete(f"/api/projects/{pid}/ogc/credentials/{cid}").status_code == 403
    audit = users["admin"].get("/api/admin/audit", params={"limit": 200}).text
    assert "ogc.credential.create" in audit and "very-secret-value" not in audit


def test_roles(users, alice_project):
    a, b, c = users["alice"], users["bob"], users["carol"]
    pid = alice_project["project"]["id"]
    did = alice_project["dataset"]["id"]
    assert a.put(f"/api/projects/{pid}/members", json={"email": "bob@example.org", "role": "viewer"}).status_code == 200
    assert a.put(f"/api/projects/{pid}/members", json={"email": "nobody@example.org", "role": "viewer"}).status_code == 404
    m = b.get(f"/api/projects/{pid}/members").json()
    assert m["your_role"] == "viewer" and {x["email"]: x["role"] for x in m["members"]} == {
        "alice@example.org": "owner", "bob@example.org": "viewer"}

    # viewer: reads, read-only computations; no changes
    assert b.get(f"/api/projects/{pid}").status_code == 200
    assert b.get(f"/api/datasets/{did}/features", params={"limit": 2}).status_code == 200
    assert b.get(f"/api/datasets/{did}/export", params={"format": "geojson"}).status_code == 200
    assert b.get(f"/api/jobs/{alice_project['run']['id']}").status_code == 200
    assert b.post(f"/api/projects/{pid}/jobs/validate", json={"operation": "terrain.hillshade",
                  "inputs": {"dem": alice_project["dem"]["id"]}, "parameters": {}}).status_code == 200
    assert b.patch(f"/api/datasets/{did}", json={"name": "hacked"}).status_code == 403
    assert b.put(f"/api/projects/{pid}/state", json={"state": {}}).status_code == 403
    assert b.post(f"/api/projects/{pid}/jobs", json={"operation": "terrain.hillshade",
                  "inputs": {"dem": alice_project["dem"]["id"]}, "parameters": {}}).status_code == 403
    assert b.delete(f"/api/sections/{alice_project['section']['id']}").status_code == 403
    assert b.put(f"/api/projects/{pid}/members", json={"email": "bob@example.org", "role": "owner"}).status_code == 403
    # a viewer may duplicate: the copy is the viewer's own project
    dup = b.post(f"/api/projects/{pid}/duplicate")
    assert dup.status_code == 201
    assert b.get(f"/api/projects/{dup.json()['id']}/members").json()["your_role"] == "owner"
    assert a.get(f"/api/projects/{dup.json()['id']}").status_code == 404

    # editor: changes data, cannot manage members or delete the project
    assert a.put(f"/api/projects/{pid}/members", json={"email": "carol@example.org", "role": "editor"}).status_code == 200
    assert c.patch(f"/api/datasets/{did}", json={"name": "renamed by carol"}).status_code == 200
    assert c.put(f"/api/projects/{pid}/members", json={"email": "bob@example.org", "role": "editor"}).status_code == 403
    assert c.delete(f"/api/projects/{pid}").status_code == 403

    # owners: the last owner cannot leave or be demoted
    alice_id = next(x["user_id"] for x in m["members"] if x["email"] == "alice@example.org")
    assert a.delete(f"/api/projects/{pid}/members/{alice_id}").status_code == 409
    assert a.put(f"/api/projects/{pid}/members", json={"email": "alice@example.org", "role": "editor"}).status_code == 409
    bob_id = next(x["user_id"] for x in m["members"] if x["email"] == "bob@example.org")
    assert a.delete(f"/api/projects/{pid}/members/{bob_id}").status_code == 200
    assert b.get(f"/api/projects/{pid}").status_code == 404
    assert a.delete(f"/api/projects/{pid}").status_code == 204


def test_uploads_are_private(users, alice_project):
    up = alice_project["upload"]
    path = up["items"][0]["path"]
    assert users["alice"].get(f"/api/uploads/{up['upload_id']}/inspect", params={"path": path}).status_code == 200
    assert users["bob"].get(f"/api/uploads/{up['upload_id']}/inspect", params={"path": path}).status_code == 422
    bp = users["bob"].post("/api/projects", json={"name": "Bob", "crs": "EPSG:31983"}).json()
    r = users["bob"].post(f"/api/projects/{bp['id']}/datasets/import?upload_id={up['upload_id']}",
                          json={"path": path, "layer": "faults"})
    assert r.status_code in (404, 422) and "not found" in r.text.lower()


def test_project_file_import_cannot_overwrite_foreign_project(users, alice_project):
    pid = alice_project["project"]["id"]
    doc = users["alice"].get(f"/api/projects/{pid}/export").content
    r = users["bob"].post("/api/projects/import", files={"file": ("p.json", doc)})
    assert r.status_code == 201 and r.json()["id"] != pid
    assert users["bob"].get(f"/api/projects/{r.json()['id']}/members").json()["your_role"] == "owner"
    # Alice re-opening her own file still updates her project in place
    r = users["alice"].post("/api/projects/import", files={"file": ("p.json", doc)})
    assert r.status_code == 201 and r.json()["id"] == pid


def test_lineage_hides_inaccessible_source_project(users, alice_project):
    a, b = users["alice"], users["bob"]
    pid = alice_project["project"]["id"]
    a.put(f"/api/projects/{pid}/members", json={"email": "bob@example.org", "role": "viewer"})
    dup = b.post(f"/api/projects/{pid}/duplicate").json()
    bob_id = next(m["user_id"] for m in a.get(f"/api/projects/{pid}/members").json()["members"] if m["email"] == "bob@example.org")
    a.delete(f"/api/projects/{pid}/members/{bob_id}")
    hs = next(d for d in b.get(f"/api/projects/{dup['id']}").json()["datasets"] if d["data_status"] != "raw")
    lin = b.get(f"/api/datasets/{hs['id']}/lineage").json()
    assert lin["runs"] == []
    assert any(v.get("produced_by") == "not_accessible" for v in lin["datasets"].values())


# ------------------------------------------------------------------------------------------------- audit
def test_audit_trail(users, alice_project):
    admin, a = users["admin"], users["alice"]
    users["anon"].post("/api/auth/login", json={"email": "alice@example.org", "password": "bad-password-1"})
    pid = alice_project["project"]["id"]
    a.patch(f"/api/datasets/{alice_project['dataset']['id']}", json={"name": "renamed"})
    assert a.get("/api/admin/audit").status_code == 403
    ev = admin.get("/api/admin/audit", params={"limit": 1000}).json()
    actions = {e["action"] for e in ev}
    assert {"user.bootstrap_admin", "user.created", "auth.login", "auth.login_failed", "api.request"} <= actions
    patch = next(e for e in ev if e["method"] == "PATCH" and "/api/datasets/" in e["path"])
    assert patch["user_email"] == "alice@example.org" and patch["status"] == 200 and patch["project_id"] == pid
    job = next(e for e in ev if e["path"] == f"/api/projects/{pid}/jobs")
    assert job["status"] == 202 and job["project_id"] == pid
    failed = next(e for e in ev if e["action"] == "auth.login_failed")
    assert failed["user_email"] == "alice@example.org" and failed["details"]["reason"] == "credentials"
    # no secrets in the trail
    assert not any(p in str(ev) for p in PW.values())
    # filters
    only = admin.get("/api/admin/audit", params={"project_id": pid}).json()
    assert only and all(e["project_id"] == pid for e in only)


def test_single_user_mode_endpoints(client):
    st = client.get("/api/auth/status").json()
    assert st["mode"] == "none" and st["user"]["is_admin"]
    assert client.get("/api/admin/users").status_code == 409
    p = client.post("/api/projects", json={"name": "x", "crs": "EPSG:4326"}).json()
    assert client.get(f"/api/projects/{p['id']}/members").json()["members"] == []
    assert client.get("/api/admin/audit").status_code == 200  # local operator is the administrator
    assert client.get("/api/nonexistent").status_code == 404


def test_security_headers(client):
    r = client.get("/api/system/health")
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["x-frame-options"] == "DENY"
    csp = r.headers["content-security-policy"]
    assert "script-src 'self'" in csp and "frame-ancestors 'none'" in csp and "unsafe-eval" not in csp
    assert client.get("/api/auth/status").headers["cache-control"] == "no-store"
    assert "content-security-policy" not in client.get("/api/docs").headers
