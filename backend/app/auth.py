"""Owner login: scrypt password hash (stdlib), session tokens and database-backed rate limits.

Make a password hash for the server's env file (OWNER_PASSWORD_HASH) with:

    uv run python -m app.auth
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from .db import RateLimitHit, SessionLocal

_N, _R, _P = 2**15, 8, 1
_MAXMEM = 64 * 1024 * 1024


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, maxmem=_MAXMEM, dklen=32)
    return f"scrypt${_N}${_R}${_P}${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt_hex, dk_hex = stored.split("$")
        if algo != "scrypt":
            return False
        dk = hashlib.scrypt(
            password.encode(), salt=bytes.fromhex(salt_hex), n=int(n), r=int(r), p=int(p),
            maxmem=_MAXMEM, dklen=len(dk_hex) // 2,
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(dk.hex(), dk_hex)


def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class RateLimiter:
    """At most `limit` hits per key in a sliding window of `window` seconds.

    Hits are stored in the database, so a restart or a second worker doesn't reset the count.
    allow/hit use the request's own session: on SQLite a second session in the same request
    would wait for the write lock that the first one holds.
    """

    def __init__(self, bucket: str, limit: int, window: float):
        self.bucket, self.limit, self.window = bucket, limit, window

    def _key(self, key: str) -> str:
        return hashlib.sha256(f"{self.bucket}:{key}".encode()).hexdigest()

    def allow(self, db: Session, key: str) -> bool:
        since = time.time() - self.window
        count = db.scalar(
            select(func.count()).select_from(RateLimitHit).where(
                RateLimitHit.bucket == self.bucket,
                RateLimitHit.key_hash == self._key(key),
                RateLimitHit.at > since,
            )
        )
        return count < self.limit

    def hit(self, db: Session, key: str) -> None:
        """Count one attempt. The caller commits."""
        now = time.time()
        db.execute(delete(RateLimitHit).where(RateLimitHit.bucket == self.bucket, RateLimitHit.at <= now - self.window))
        db.add(RateLimitHit(bucket=self.bucket, key_hash=self._key(key), at=now))

    def reset(self) -> None:
        with SessionLocal() as db:
            db.execute(delete(RateLimitHit).where(RateLimitHit.bucket == self.bucket))
            db.commit()


if __name__ == "__main__":
    import getpass

    first = getpass.getpass("New owner password: ")
    if len(first) < 12:
        raise SystemExit("Use at least 12 characters.")
    if getpass.getpass("Repeat: ") != first:
        raise SystemExit("The passwords don't match.")
    print(hash_password(first))
