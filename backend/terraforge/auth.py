"""Authentication, project authorisation and the audit trail.

Modes (``TERRAFORGE_AUTH_MODE``):

``none``
    Single-user workstation. No login; every request acts as the local administrator. Intended for a
    machine where only its owner can reach the port (the default binds 127.0.0.1 in development).
``local``
    Multi-user server. Accounts live in the ``users`` table; the browser holds an opaque session token in
    an HttpOnly, SameSite=Strict cookie (scripts may send it as ``Authorization: Bearer``). Every project is
    private to its members, with roles

    ======= ==============================================================
    viewer  read everything in the project
    editor  viewer + import, edit, process, save state
    owner   editor + manage members, delete the project
    ======= ==============================================================

    Administrators can reach every project and manage accounts. A project that is not visible to the
    caller answers 404, never 403, so project identifiers cannot be probed.

Every state-changing ``/api`` request (any method but GET/HEAD/OPTIONS) is written to ``audit_events``
together with authentication events (login, failed login, logout, password changes).
"""

from __future__ import annotations

import logging
import re
import threading
import time
import uuid
from collections import deque
from datetime import timedelta

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from .config import get_settings
from .db import session_factory
from .models import AuditEvent, AuthSession, ProjectMember, User, utcnow
from .principal import (
    LOCAL_PRINCIPAL,
    Principal,
    current_principal,
    reset_current_principal,
    set_current_principal,
)
from .security import hash_password, token_digest

log = logging.getLogger("terraforge.auth")

SESSION_COOKIE = "tf_session"
ROLES = ("viewer", "editor", "owner")
ROLE_RANK = {r: i + 1 for i, r in enumerate(ROLES)}
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

# Routes reachable without a session in local mode.
PUBLIC_PATHS = {
    "/api/system/health",
    "/api/auth/status",
    "/api/auth/login",
    "/api/docs",
    "/api/docs/oauth2-redirect",
    "/api/redoc",
    "/api/openapi.json",
}

_UUID = r"[0-9a-fA-F-]{36}"
# POST routes that only compute and return something; a viewer may call them.
_READ_ONLY_POST = [re.compile(p) for p in (
    rf"^/api/datasets/{_UUID}/select$",
    rf"^/api/datasets/{_UUID}/structural/stereonet$",
    rf"^/api/projects/{_UUID}/geomodels/preview$",
    rf"^/api/projects/{_UUID}/jobs/validate$",
    rf"^/api/projects/{_UUID}/duplicate$",  # reads the source; the copy belongs to the caller
    rf"^/api/datasets/{_UUID}/boreholes/variogram/(experimental|map)$",
    rf"^/api/projects/{_UUID}/variograms/fit$",
)]
_OWNER_ONLY = [
    (re.compile(rf"^/api/projects/{_UUID}$"), {"DELETE"}),
    (re.compile(rf"^/api/projects/{_UUID}/members(/.*)?$"), {"PUT", "POST", "PATCH", "DELETE"}),
]
_PROJECT_IN_PATH = re.compile(rf"^/api/projects/({_UUID})(?:/|$)")


def auth_enabled() -> bool:
    return get_settings().auth_mode == "local"


def required_role(method: str, path: str) -> str:
    """Minimum project role for a request, derived from its method and route."""
    m = method.upper()
    for rx, methods in _OWNER_ONLY:
        if m in methods and rx.match(path):
            return "owner"
    if m in SAFE_METHODS or (m == "POST" and any(rx.match(path) for rx in _READ_ONLY_POST)):
        return "viewer"
    return "editor"


def principal_of(request: Request | None = None) -> Principal:
    p = getattr(request.state, "principal", None) if request is not None else None
    p = p or current_principal()
    if p is None:
        # Outside the middleware (unit tests calling dependencies directly) single-user mode is implied.
        if auth_enabled():
            raise HTTPException(401, "Not authenticated")
        return LOCAL_PRINCIPAL
    return p


def project_role(db: Session, principal: Principal, project_id: uuid.UUID) -> str | None:
    if principal.is_admin:
        return "owner"
    if principal.user_id is None:
        return None
    return db.scalar(select(ProjectMember.role).where(ProjectMember.project_id == project_id,
                                                      ProjectMember.user_id == principal.user_id))


def authorize_project(request: Request | None, db: Session, project_id: uuid.UUID, need: str | None = None) -> str:
    """Raise unless the caller holds at least the role the request needs on the project. Returns the role."""
    principal = principal_of(request)
    if need is None:
        need = required_role(request.method, request.url.path) if request is not None else "viewer"
    role = project_role(db, principal, project_id)
    if request is not None:
        request.state.audit_project_id = project_id
    if role is None:
        raise HTTPException(404, "Not found")
    if ROLE_RANK[role] < ROLE_RANK[need]:
        raise HTTPException(403, f"This action needs the '{need}' role in the project (you are '{role}')")
    return role


def visible_project_filter(principal: Principal):
    """SQL condition restricting Project rows to those the principal may see (None = no restriction)."""
    from .models import Project

    if principal.is_admin:
        return None
    if principal.user_id is None:
        return Project.id.is_(None)
    sub = select(ProjectMember.project_id).where(ProjectMember.user_id == principal.user_id)
    return Project.id.in_(sub)


def add_owner(db: Session, project_id: uuid.UUID, principal: Principal | None = None) -> None:
    """Make the caller owner of a project it just created (no-op in single-user mode)."""
    principal = principal or principal_of(None)
    if principal.user_id is not None:
        db.add(ProjectMember(project_id=project_id, user_id=principal.user_id, role="owner"))


# ----------------------------------------------------------------------------------------------- sessions
def _client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def create_session(db: Session, user: User, request: Request) -> str:
    from .security import new_session_token

    tok, digest = new_session_token()
    now = utcnow()
    db.add(AuthSession(token_sha256=digest, user_id=user.id, created_at=now, last_seen_at=now,
                       expires_at=now + timedelta(hours=get_settings().session_ttl_hours),
                       ip=_client_ip(request), user_agent=(request.headers.get("user-agent") or "")[:512]))
    user.last_login_at = now
    return tok


def _token_from(request: Request) -> str | None:
    h = request.headers.get("authorization", "")
    if h[:7].lower() == "bearer ":
        return h[7:].strip() or None
    return request.cookies.get(SESSION_COOKIE) or None


def _lookup(token: str) -> Principal | None:
    with session_factory()() as db:
        row = db.execute(
            select(AuthSession, User).join(User, User.id == AuthSession.user_id)
            .where(AuthSession.token_sha256 == token_digest(token))
        ).first()
        if row is None:
            return None
        sess, user = row
        now = utcnow()
        if sess.expires_at <= now or not user.is_active:
            db.delete(sess)
            db.commit()
            return None
        if (now - sess.last_seen_at).total_seconds() > 300:
            sess.last_seen_at = now
            db.commit()
        return Principal(user_id=user.id, email=user.email, display_name=user.display_name,
                         is_admin=user.is_admin, session_id=sess.id)


def cookie_secure(request: Request) -> bool:
    mode = get_settings().cookie_secure
    if mode != "auto":
        return mode == "true"
    return request.url.scheme == "https"


# ------------------------------------------------------------------------------------------ login limiter
class LoginLimiter:
    """Sliding-window counter of failed logins per client address and per account (in-process memory).

    With several server processes each keeps its own counters; put a reverse proxy rate limit in front of
    large deployments.
    """

    def __init__(self) -> None:
        self._fail: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def _window(self) -> float:
        return get_settings().login_window_minutes * 60

    def _prune(self, key: str, now: float) -> deque[float]:
        q = self._fail.setdefault(key, deque())
        while q and now - q[0] > self._window():
            q.popleft()
        return q

    def blocked(self, *keys: str) -> float:
        """Seconds until the caller may retry (0 = not blocked)."""
        now = time.monotonic()
        limit = get_settings().login_max_failures
        wait = 0.0
        with self._lock:
            for k in keys:
                q = self._prune(k, now)
                if len(q) >= limit:
                    wait = max(wait, self._window() - (now - q[0]))
        return wait

    def failed(self, *keys: str) -> None:
        now = time.monotonic()
        with self._lock:
            for k in keys:
                self._prune(k, now).append(now)

    def succeeded(self, *keys: str) -> None:
        with self._lock:
            for k in keys:
                self._fail.pop(k, None)

    def reset(self) -> None:
        with self._lock:
            self._fail.clear()


login_limiter = LoginLimiter()


# ----------------------------------------------------------------------------------------------- audit
def write_audit(action: str, *, principal: Principal | None = None, request: Request | None = None,
                status: int | None = None, project_id: uuid.UUID | None = None, details: dict | None = None,
                email: str | None = None) -> None:
    """Append an audit event in its own transaction. Failures are logged, never raised."""
    try:
        with session_factory()() as db:
            db.add(AuditEvent(
                user_id=principal.user_id if principal else None,
                user_email=(principal.email if principal else email),
                action=action,
                method=request.method if request is not None else None,
                path=(request.url.path[:1024] if request is not None else None),
                status=status,
                project_id=project_id,
                ip=_client_ip(request) if request is not None else None,
                details=details or {},
            ))
            db.commit()
    except Exception:
        log.exception("Could not write audit event %s", action)


def _audit_project(request: Request) -> uuid.UUID | None:
    pid = getattr(request.state, "audit_project_id", None)
    if pid is None and (m := _PROJECT_IN_PATH.match(request.url.path)):
        try:
            pid = uuid.UUID(m.group(1))
        except ValueError:
            pid = None
    return pid


def _same_origin(request: Request) -> bool:
    """Defence in depth against cross-site requests in addition to SameSite=Strict cookies."""
    origin = request.headers.get("origin")
    if not origin:
        # Non-browser clients send no Origin; browsers always send it on cross-site POST/PUT/PATCH/DELETE.
        return True
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or ""
    allowed = {f"http://{host}", f"https://{host}", *get_settings().cors_origins}
    return origin in allowed


async def auth_middleware(request: Request, call_next):
    path = request.url.path
    if not path.startswith("/api") or request.method == "OPTIONS":  # CORS pre-flight carries no credentials
        return await call_next(request)

    principal: Principal | None
    if not auth_enabled():
        principal = LOCAL_PRINCIPAL
    else:
        tok = _token_from(request)
        principal = await run_in_threadpool(_lookup, tok) if tok else None
        if principal is None and path not in PUBLIC_PATHS:
            return JSONResponse({"detail": "Not authenticated"}, status_code=401)
        if (principal is not None and request.method not in SAFE_METHODS
                and "authorization" not in request.headers and not _same_origin(request)):
            await run_in_threadpool(write_audit, "request.rejected_origin", principal=principal, request=request,
                                    status=403, details={"origin": request.headers.get("origin")})
            return JSONResponse({"detail": "Cross-origin request rejected"}, status_code=403)

    request.state.principal = principal
    ctx = set_current_principal(principal)
    try:
        response = await call_next(request)
    finally:
        reset_current_principal(ctx)
    if request.method not in SAFE_METHODS and principal is not None and not path.startswith(("/api/auth/", "/api/admin/")):
        # (auth and admin routes write their own, more detailed events)
        q = str(request.url.query)[:512]
        await run_in_threadpool(write_audit, "api.request", principal=principal, request=request,
                                status=response.status_code, project_id=_audit_project(request),
                                details={"query": q} if q else None)
    return response


# --------------------------------------------------------------------------------------------- accounts
def normalize_email(email: str) -> str:
    e = email.strip().lower()
    if not re.fullmatch(r"[^@\s]{1,64}@[^@\s]{1,255}", e):
        raise ValueError("Invalid e-mail address")
    return e


def create_user(db: Session, email: str, display_name: str, password: str, is_admin: bool = False) -> User:
    from .security import check_password_policy

    email = normalize_email(email)
    check_password_policy(password, email)
    if db.scalar(select(User.id).where(User.email == email)) is not None:
        raise ValueError(f"An account for {email} already exists")
    u = User(email=email, display_name=display_name.strip() or email, password_hash=hash_password(password),
             is_admin=is_admin, is_active=True)
    db.add(u)
    db.flush()
    return u


def active_admin_count(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(User).where(User.is_admin.is_(True), User.is_active.is_(True))) or 0


def bootstrap_admin() -> None:
    """Create the configured administrator if the user table is empty (local mode only)."""
    s = get_settings()
    if s.auth_mode != "local":
        return
    with session_factory()() as db:
        if db.scalar(select(func.count()).select_from(User)):
            return
        if not (s.admin_email and s.admin_password):
            log.warning("Authentication is enabled but no account exists. Create one with "
                        "`python -m terraforge.cli create-user --admin` or set TERRAFORGE_ADMIN_EMAIL/"
                        "TERRAFORGE_ADMIN_PASSWORD.")
            return
        create_user(db, s.admin_email, "Administrator", s.admin_password, is_admin=True)
        db.commit()
        log.warning("Created the bootstrap administrator %s; change its password after the first login "
                    "and remove TERRAFORGE_ADMIN_PASSWORD from the environment.", s.admin_email)
    write_audit("user.bootstrap_admin", email=s.admin_email)
