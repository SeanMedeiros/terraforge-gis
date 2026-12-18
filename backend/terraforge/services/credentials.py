"""Credentials for authenticated web services (HTTP Basic, bearer tokens, API keys in a header or a query parameter).

Design
------
* A credential belongs to a project (whoever may edit the project may use it) and to one **origin**
  (scheme://host:port). It is attached only to requests to that origin: a redirect to another host, or a link in a
  capabilities document pointing elsewhere, is requested without it.
* The secret (password, token, key value) is encrypted with Fernet (AES-128-CBC + HMAC-SHA256, from the
  ``cryptography`` package) before it reaches the database. The key comes from ``TERRAFORGE_CREDENTIALS_KEY`` or, if
  unset, from ``<data dir>/secrets/service-credentials.key``, created on first use with mode 0600. A database dump
  alone does not reveal secrets; the key file must be backed up separately (without it, credentials must be entered
  again — nothing else is lost).
* Secrets are never returned by the API, written to project files, provenance or logs. A query-parameter key is
  removed from any URL that is recorded (see ``ogc.redact_url``).
"""

from __future__ import annotations

import base64
import os
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from cryptography.fernet import Fernet, InvalidToken

from ..config import get_settings

AUTH_TYPES = ("basic", "bearer", "header", "query")
KEY_ENV = "TERRAFORGE_CREDENTIALS_KEY"


class CredentialError(ValueError):
    pass


def origin_of(url: str) -> str:
    """scheme://host:port in lower case, with the default port made explicit."""
    u = urlsplit(url.strip())
    if u.scheme not in ("http", "https") or not u.hostname:
        raise CredentialError("A credential needs an http(s) service address")
    port = u.port or (443 if u.scheme == "https" else 80)
    host = u.hostname.lower()
    if ":" in host:  # IPv6 literal
        host = f"[{host}]"
    return f"{u.scheme}://{host}:{port}"


@dataclass(frozen=True)
class AuthSpec:
    """A decrypted credential, alive only for the duration of a request handler."""

    origin: str
    auth_type: str
    secret: str
    username: str | None = None
    name: str | None = None  # header or query-parameter name

    def applies_to(self, url: str) -> bool:
        try:
            return origin_of(url) == self.origin
        except CredentialError:
            return False

    def headers(self) -> dict[str, str]:
        if self.auth_type == "basic":
            raw = f"{self.username or ''}:{self.secret}".encode()
            return {"Authorization": "Basic " + base64.b64encode(raw).decode()}
        if self.auth_type == "bearer":
            return {"Authorization": f"Bearer {self.secret}"}
        if self.auth_type == "header" and self.name:
            return {self.name: self.secret}
        return {}

    def params(self) -> dict[str, str]:
        return {self.name: self.secret} if self.auth_type == "query" and self.name else {}

    def __repr__(self) -> str:  # never print the secret
        return f"AuthSpec({self.auth_type} for {self.origin})"


_current: ContextVar[AuthSpec | None] = ContextVar("terraforge_service_auth", default=None)


def current() -> AuthSpec | None:
    return _current.get()


@contextmanager
def using(spec: AuthSpec | None):
    """Attach `spec` to every service request made inside the block (and only to its origin)."""
    token = _current.set(spec)
    try:
        yield
    finally:
        _current.reset(token)


# --- encryption ------------------------------------------------------------------------------------------------------

def _key_path() -> Path:
    return get_settings().data_dir / "secrets" / "service-credentials.key"


def _fernet() -> Fernet:
    env = os.environ.get(KEY_ENV, "").strip()
    if env:
        try:
            return Fernet(env.encode())
        except ValueError as exc:
            raise CredentialError(f"{KEY_ENV} is not a valid Fernet key (32 url-safe base64 bytes)") from exc
    path = _key_path()
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(path.parent, 0o700)
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            pass  # created by a concurrent request
        else:
            with os.fdopen(fd, "wb") as f:
                f.write(Fernet.generate_key())
    return Fernet(path.read_bytes().strip())


def encrypt(secret: str) -> str:
    return _fernet().encrypt(secret.encode()).decode()


def decrypt(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken as exc:
        raise CredentialError("The stored credential cannot be decrypted with this server's key (the key changed or "
                              "was lost). Delete the credential and enter it again.") from exc
