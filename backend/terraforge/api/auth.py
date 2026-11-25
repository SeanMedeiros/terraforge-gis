"""Login/logout, own account, administration of accounts, project membership and the audit log."""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..auth import (
    SESSION_COOKIE,
    active_admin_count,
    auth_enabled,
    cookie_secure,
    create_session,
    create_user,
    login_limiter,
    normalize_email,
    principal_of,
    project_role,
    write_audit,
)
from ..config import get_settings
from ..db import get_db
from ..models import AuditEvent, AuthSession, Project, ProjectMember, User, utcnow
from ..security import (
    MAX_PASSWORD_LENGTH,
    PasswordPolicyError,
    check_password_policy,
    dummy_verify,
    hash_password,
    needs_rehash,
    verify_password,
)
from .deps import get_project

router = APIRouter(tags=["auth"])


def user_out(u: User) -> dict:
    return {
        "id": str(u.id), "email": u.email, "display_name": u.display_name, "is_admin": u.is_admin,
        "is_active": u.is_active, "created_at": u.created_at.isoformat() if u.created_at else None,
        "last_login_at": u.last_login_at.isoformat() if u.last_login_at else None,
    }


def _need_local_mode() -> None:
    if not auth_enabled():
        raise HTTPException(409, "Accounts are disabled: this server runs in single-user mode (TERRAFORGE_AUTH_MODE=none)")


def _admin(request: Request):
    p = principal_of(request)
    if not p.is_admin:
        raise HTTPException(403, "Administrator rights required")
    return p


# ------------------------------------------------------------------------------------------------ session
class LoginIn(BaseModel):
    email: str = Field(..., max_length=320)
    password: str = Field(..., max_length=MAX_PASSWORD_LENGTH)
    # Scripts: return the session token in the body instead of setting a cookie.
    issue_token: bool = False


@router.get("/api/auth/status")
def status(request: Request, db: Session = Depends(get_db)):
    if not auth_enabled():
        p = principal_of(request)
        return {"mode": "none", "authenticated": True,
                "user": {"id": None, "email": p.email, "display_name": p.display_name, "is_admin": True}}
    p = getattr(request.state, "principal", None)
    out = {"mode": "local", "authenticated": p is not None,
           "setup_required": not db.scalar(select(func.count()).select_from(User))}
    if p is not None:
        out["user"] = user_out(db.get(User, p.user_id))
    return out


@router.post("/api/auth/login")
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    _need_local_mode()
    try:
        email = normalize_email(body.email)
    except ValueError:
        email = body.email.strip().lower()[:320]
    ip = request.client.host if request.client else "?"
    keys = (f"ip:{ip}", f"email:{email}")
    wait = login_limiter.blocked(*keys)
    if wait > 0:
        write_audit("auth.login_throttled", request=request, status=429, email=email)
        raise HTTPException(429, "Too many failed logins; try again later", headers={"Retry-After": str(int(wait) + 1)})
    user = db.scalar(select(User).where(User.email == email))
    ok = False
    if user is None:
        dummy_verify(body.password)  # equalise timing for unknown accounts
    else:
        ok = verify_password(body.password, user.password_hash) and user.is_active
    if not ok:
        login_limiter.failed(*keys)
        write_audit("auth.login_failed", request=request, status=401, email=email,
                    details={"reason": "inactive" if user is not None and not user.is_active else "credentials"})
        raise HTTPException(401, "Invalid e-mail or password")
    login_limiter.succeeded(*keys)
    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(body.password)
    tok = create_session(db, user, request)
    db.commit()
    write_audit("auth.login", request=request, status=200, email=user.email,
                details={"token": body.issue_token})
    out = {"user": user_out(user)}
    if body.issue_token:
        out["token"] = tok
        out["expires_in_hours"] = get_settings().session_ttl_hours
    else:
        response.set_cookie(SESSION_COOKIE, tok, httponly=True, samesite="strict", secure=cookie_secure(request),
                            max_age=int(get_settings().session_ttl_hours * 3600), path="/")
    return out


@router.post("/api/auth/logout", status_code=204)
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    p = getattr(request.state, "principal", None)
    if p is not None and p.session_id is not None:
        db.execute(delete(AuthSession).where(AuthSession.id == p.session_id))
        db.commit()
        write_audit("auth.logout", principal=p, request=request, status=204)
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.status_code = 204
    return response


class PasswordChangeIn(BaseModel):
    current_password: str = Field(..., max_length=MAX_PASSWORD_LENGTH)
    new_password: str = Field(..., max_length=MAX_PASSWORD_LENGTH)


@router.post("/api/auth/password", status_code=204)
def change_password(body: PasswordChangeIn, request: Request, db: Session = Depends(get_db)):
    _need_local_mode()
    p = principal_of(request)
    user = db.get(User, p.user_id)
    if user is None or not verify_password(body.current_password, user.password_hash):
        write_audit("auth.password_change_failed", principal=p, request=request, status=403)
        raise HTTPException(403, "Current password is incorrect")
    try:
        check_password_policy(body.new_password, user.email)
    except PasswordPolicyError as exc:
        raise HTTPException(422, str(exc)) from exc
    user.password_hash = hash_password(body.new_password)
    user.password_changed_at = utcnow()
    # Sign out every other session of this account
    db.execute(delete(AuthSession).where(AuthSession.user_id == user.id, AuthSession.id != p.session_id))
    db.commit()
    write_audit("auth.password_changed", principal=p, request=request, status=204)
    return Response(status_code=204)


# ------------------------------------------------------------------------------------------------- admin
class UserCreateIn(BaseModel):
    email: str = Field(..., max_length=320)
    display_name: str = Field("", max_length=255)
    password: str = Field(..., max_length=MAX_PASSWORD_LENGTH)
    is_admin: bool = False


class UserPatchIn(BaseModel):
    display_name: str | None = Field(None, max_length=255)
    is_admin: bool | None = None
    is_active: bool | None = None
    password: str | None = Field(None, max_length=MAX_PASSWORD_LENGTH)


@router.get("/api/admin/users")
def list_users(request: Request, db: Session = Depends(get_db)):
    _need_local_mode()
    _admin(request)
    return [user_out(u) for u in db.scalars(select(User).order_by(User.email)).all()]


@router.post("/api/admin/users", status_code=201)
def admin_create_user(body: UserCreateIn, request: Request, db: Session = Depends(get_db)):
    _need_local_mode()
    p = _admin(request)
    try:
        u = create_user(db, body.email, body.display_name, body.password, is_admin=body.is_admin)
    except (ValueError, PasswordPolicyError) as exc:
        raise HTTPException(422, str(exc)) from exc
    db.commit()
    write_audit("user.created", principal=p, request=request, status=201,
                details={"user": u.email, "is_admin": u.is_admin})
    return user_out(u)


@router.patch("/api/admin/users/{user_id}")
def admin_patch_user(user_id: uuid.UUID, body: UserPatchIn, request: Request, db: Session = Depends(get_db)):
    _need_local_mode()
    p = _admin(request)
    u = db.get(User, user_id)
    if u is None:
        raise HTTPException(404, "User not found")
    changes: dict = {}
    if body.display_name is not None:
        u.display_name = body.display_name.strip() or u.email
        changes["display_name"] = u.display_name
    demote = (body.is_admin is False and u.is_admin) or (body.is_active is False and u.is_active and u.is_admin)
    if demote and active_admin_count(db) <= 1:
        raise HTTPException(409, "This is the last active administrator")
    if body.is_admin is not None:
        u.is_admin = body.is_admin
        changes["is_admin"] = body.is_admin
    if body.is_active is not None:
        u.is_active = body.is_active
        changes["is_active"] = body.is_active
        if not body.is_active:
            db.execute(delete(AuthSession).where(AuthSession.user_id == u.id))
    if body.password is not None:
        try:
            check_password_policy(body.password, u.email)
        except PasswordPolicyError as exc:
            raise HTTPException(422, str(exc)) from exc
        u.password_hash = hash_password(body.password)
        u.password_changed_at = utcnow()
        db.execute(delete(AuthSession).where(AuthSession.user_id == u.id))
        changes["password_reset"] = True
    db.commit()
    write_audit("user.updated", principal=p, request=request, status=200, details={"user": u.email, **changes})
    return user_out(u)


@router.get("/api/admin/audit")
def audit_log(request: Request, limit: int = 200, offset: int = 0, action: str | None = None,
              user_email: str | None = None, project_id: uuid.UUID | None = None, db: Session = Depends(get_db)):
    _admin(request)
    q = select(AuditEvent).order_by(AuditEvent.id.desc())
    if action:
        q = q.where(AuditEvent.action == action)
    if user_email:
        q = q.where(AuditEvent.user_email == user_email.lower())
    if project_id:
        q = q.where(AuditEvent.project_id == project_id)
    rows = db.scalars(q.offset(max(offset, 0)).limit(min(max(limit, 1), 1000))).all()
    return [{
        "id": e.id, "at": e.at.isoformat(), "user_email": e.user_email, "action": e.action, "method": e.method,
        "path": e.path, "status": e.status, "project_id": str(e.project_id) if e.project_id else None,
        "ip": e.ip, "details": e.details,
    } for e in rows]


# ------------------------------------------------------------------------------------------ project members
class MemberIn(BaseModel):
    email: str = Field(..., max_length=320)
    role: Literal["viewer", "editor", "owner"]


def _members(db: Session, project: Project) -> list[dict]:
    rows = db.execute(select(ProjectMember, User).join(User, User.id == ProjectMember.user_id)
                      .where(ProjectMember.project_id == project.id).order_by(User.email)).all()
    return [{"user_id": str(u.id), "email": u.email, "display_name": u.display_name, "role": m.role,
             "is_active": u.is_active} for m, u in rows]


def _owner_count(db: Session, project_id: uuid.UUID) -> int:
    return db.scalar(select(func.count()).select_from(ProjectMember)
                     .where(ProjectMember.project_id == project_id, ProjectMember.role == "owner")) or 0


@router.get("/api/projects/{project_id}/members")
def list_members(request: Request, project: Project = Depends(get_project), db: Session = Depends(get_db)):
    role = project_role(db, principal_of(request), project.id)
    return {"mode": get_settings().auth_mode, "your_role": role, "members": _members(db, project)}


@router.put("/api/projects/{project_id}/members")
def put_member(body: MemberIn, project: Project = Depends(get_project), db: Session = Depends(get_db)):
    _need_local_mode()
    try:
        email = normalize_email(body.email)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    user = db.scalar(select(User).where(User.email == email))
    if user is None:
        raise HTTPException(404, f"No account for {email}; an administrator must create it first")
    m = db.scalar(select(ProjectMember).where(ProjectMember.project_id == project.id, ProjectMember.user_id == user.id))
    if m is not None and m.role == "owner" and body.role != "owner" and _owner_count(db, project.id) <= 1:
        raise HTTPException(409, "A project must keep at least one owner")
    if m is None:
        db.add(ProjectMember(project_id=project.id, user_id=user.id, role=body.role))
    else:
        m.role = body.role
    db.commit()
    return {"members": _members(db, project)}


@router.delete("/api/projects/{project_id}/members/{user_id}")
def remove_member(user_id: uuid.UUID, project: Project = Depends(get_project), db: Session = Depends(get_db)):
    _need_local_mode()
    m = db.scalar(select(ProjectMember).where(ProjectMember.project_id == project.id, ProjectMember.user_id == user_id))
    if m is None:
        raise HTTPException(404, "Not a member")
    if m.role == "owner" and _owner_count(db, project.id) <= 1:
        raise HTTPException(409, "A project must keep at least one owner")
    db.delete(m)
    db.commit()
    return {"members": _members(db, project)}

