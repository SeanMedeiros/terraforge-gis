"""Administration command line: ``python -m terraforge.cli <command>``.

Runs against the database configured by ``TERRAFORGE_DATABASE_URL`` (inside Docker:
``docker compose exec app python -m terraforge.cli ...``). Passwords are read from the terminal, or from
standard input with ``--password-stdin``; they are never accepted as command-line arguments, which would leak
into shell history and process listings.
"""

from __future__ import annotations

import argparse
import getpass
import sys

from sqlalchemy import delete, select

from .auth import active_admin_count, create_user, normalize_email, write_audit
from .db import session_factory
from .models import AuthSession, User, utcnow
from .security import PasswordPolicyError, check_password_policy, hash_password


def _read_password(args) -> str:
    if args.password_stdin:
        return sys.stdin.readline().rstrip("\n")
    pw = getpass.getpass("Password: ")
    if pw != getpass.getpass("Repeat password: "):
        raise SystemExit("Passwords do not match")
    return pw


def cmd_create_user(args) -> None:
    pw = _read_password(args)
    with session_factory()() as db:
        try:
            u = create_user(db, args.email, args.name or "", pw, is_admin=args.admin)
        except (ValueError, PasswordPolicyError) as exc:
            raise SystemExit(f"error: {exc}") from exc
        db.commit()
        print(f"created {'administrator' if u.is_admin else 'user'} {u.email} ({u.id})")
    write_audit("user.created", email="cli", details={"user": args.email.lower(), "is_admin": args.admin, "via": "cli"})


def _get(db, email: str) -> User:
    u = db.scalar(select(User).where(User.email == normalize_email(email)))
    if u is None:
        raise SystemExit(f"error: no account {email}")
    return u


def cmd_reset_password(args) -> None:
    pw = _read_password(args)
    with session_factory()() as db:
        u = _get(db, args.email)
        try:
            check_password_policy(pw, u.email)
        except PasswordPolicyError as exc:
            raise SystemExit(f"error: {exc}") from exc
        u.password_hash = hash_password(pw)
        u.password_changed_at = utcnow()
        u.is_active = True
        db.execute(delete(AuthSession).where(AuthSession.user_id == u.id))
        db.commit()
        print(f"password reset for {u.email}; its sessions were signed out")
    write_audit("user.updated", email="cli", details={"user": args.email.lower(), "password_reset": True, "via": "cli"})


def cmd_set_active(args, active: bool) -> None:
    with session_factory()() as db:
        u = _get(db, args.email)
        if not active and u.is_admin and active_admin_count(db) <= 1:
            raise SystemExit("error: this is the last active administrator")
        u.is_active = active
        if not active:
            db.execute(delete(AuthSession).where(AuthSession.user_id == u.id))
        db.commit()
        print(f"{u.email} {'activated' if active else 'deactivated'}")
    write_audit("user.updated", email="cli", details={"user": args.email.lower(), "is_active": active, "via": "cli"})


def cmd_list(args) -> None:
    with session_factory()() as db:
        for u in db.scalars(select(User).order_by(User.email)).all():
            flags = ",".join(f for f, on in (("admin", u.is_admin), ("inactive", not u.is_active)) if on)
            print(f"{u.email:40s} {u.display_name:30s} {flags}")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m terraforge.cli", description="TerraForge GIS administration")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create-user", help="create an account")
    c.add_argument("--email", required=True)
    c.add_argument("--name", default="")
    c.add_argument("--admin", action="store_true", help="grant administrator rights")
    c.add_argument("--password-stdin", action="store_true")
    r = sub.add_parser("reset-password", help="set a new password and sign the account out everywhere")
    r.add_argument("--email", required=True)
    r.add_argument("--password-stdin", action="store_true")
    for name in ("activate", "deactivate"):
        sub.add_parser(name, help=f"{name} an account").add_argument("--email", required=True)
    sub.add_parser("list-users", help="list accounts")
    args = ap.parse_args(argv)
    {"create-user": cmd_create_user, "reset-password": cmd_reset_password, "list-users": cmd_list,
     "activate": lambda a: cmd_set_active(a, True), "deactivate": lambda a: cmd_set_active(a, False)}[args.cmd](args)


if __name__ == "__main__":
    main()
