"""Password hashing and session-token primitives (standard library only).

Passwords are hashed with scrypt (RFC 7914), a memory-hard key-derivation function, using a random 16-byte
salt per password. The stored string is self-describing so the cost parameters can be raised later
without invalidating existing hashes::

    scrypt$<N>$<r>$<p>$<salt, base64>$<hash, base64>

Session tokens are 256-bit random values from :mod:`secrets`. Only their SHA-256 digest is stored in the
database, so a leaked database dump cannot be replayed as live sessions.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets

SCRYPT_N = 2**15
SCRYPT_R = 8
SCRYPT_P = 1
_DKLEN = 32
MIN_PASSWORD_LENGTH = 10
MAX_PASSWORD_LENGTH = 1024  # bounds the work an attacker can force per login attempt


class PasswordPolicyError(ValueError):
    pass


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode("ascii")


def _scrypt(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=_DKLEN,
                          maxmem=128 * n * r * p + (1 << 20) * 16)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = _scrypt(password, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P)
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${_b64(salt)}${_b64(dk)}"


def verify_password(password: str, stored: str) -> bool:
    """Constant-time verification. Malformed hashes simply fail."""
    if len(password) > MAX_PASSWORD_LENGTH:
        return False
    try:
        algo, n, r, p, salt_b64, dk_b64 = stored.split("$")
        if algo != "scrypt":
            return False
        n, r, p = int(n), int(r), int(p)
        if not (2**10 <= n <= 2**20 and 1 <= r <= 32 and 1 <= p <= 16):
            return False
        expected = base64.b64decode(dk_b64)
        got = _scrypt(password, base64.b64decode(salt_b64), n, r, p)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(got, expected)


# A valid hash of a random password, verified against when the account does not exist so that the
# response time does not reveal whether an e-mail address is registered.
_DUMMY_HASH: str | None = None


def dummy_verify(password: str) -> None:
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = hash_password(secrets.token_urlsafe(16))
    verify_password(password, _DUMMY_HASH)


def needs_rehash(stored: str) -> bool:
    try:
        algo, n, r, p, *_ = stored.split("$")
        return algo != "scrypt" or (int(n), int(r), int(p)) != (SCRYPT_N, SCRYPT_R, SCRYPT_P)
    except ValueError:
        return True


def check_password_policy(password: str, email: str | None = None) -> None:
    """Length-based policy (NIST SP 800-63B §5.1.1.2): no composition rules, but reject trivial choices."""
    if len(password) < MIN_PASSWORD_LENGTH:
        raise PasswordPolicyError(f"Password must have at least {MIN_PASSWORD_LENGTH} characters")
    if len(password) > MAX_PASSWORD_LENGTH:
        raise PasswordPolicyError(f"Password must have at most {MAX_PASSWORD_LENGTH} characters")
    if len(set(password)) < 4:
        raise PasswordPolicyError("Password is too repetitive")
    if email and password.lower() in {email.lower(), email.split("@")[0].lower()}:
        raise PasswordPolicyError("Password must not be the e-mail address")


def new_session_token() -> tuple[str, str]:
    """Return (token for the client, SHA-256 hex digest for the database)."""
    tok = secrets.token_urlsafe(32)
    return tok, token_digest(tok)


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
