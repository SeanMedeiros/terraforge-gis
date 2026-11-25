"""The account on whose behalf the current request runs (no dependencies, to avoid import cycles)."""

from __future__ import annotations

import uuid
from contextvars import ContextVar
from dataclasses import dataclass


@dataclass(frozen=True)
class Principal:
    user_id: uuid.UUID | None
    email: str
    display_name: str
    is_admin: bool
    # True in single-user mode (TERRAFORGE_AUTH_MODE=none): there is no account, the operator of the
    # workstation is the implicit administrator.
    local: bool = False
    session_id: uuid.UUID | None = None


LOCAL_PRINCIPAL = Principal(user_id=None, email="local", display_name="Local user", is_admin=True, local=True)

_current: ContextVar[Principal | None] = ContextVar("terraforge_principal", default=None)


def set_current_principal(p: Principal | None):
    return _current.set(p)


def reset_current_principal(token) -> None:
    _current.reset(token)


def current_principal() -> Principal | None:
    """The principal of the request being served, or None outside a request (CLI, background jobs, tests)."""
    return _current.get()


def current_actor() -> str:
    """Identifier recorded in provenance and audit records."""
    p = _current.get()
    return p.email if p is not None else "system"
