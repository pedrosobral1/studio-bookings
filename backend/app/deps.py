"""FastAPI dependencies and small helpers shared by the routers."""
import hmac
import os

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from . import auth
from .db import OwnerSession, SessionLocal, Setting
from .rules import now

SESSION_COOKIE = "sp_session"
SHARE_KEY = "share_token"


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def client_ip(request: Request) -> str:
    # Behind Caddy, uvicorn's --proxy-headers (trusting 127.0.0.1 only) sets the real client address.
    return request.client.host if request.client else "unknown"


def cookie_secure() -> bool:
    return os.getenv("COOKIE_SECURE", "1") != "0"


def require_owner(request: Request, db: Session = Depends(get_db)) -> None:
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        row = db.get(OwnerSession, auth.token_hash(token))
        if row is not None and row.expires_at > now():
            return
    raise HTTPException(401, "Inicie sessão.")


def get_setting(db: Session, key: str) -> str:
    row = db.get(Setting, key)
    return row.value if row else ""


def save_setting(db: Session, key: str, value: str) -> None:
    row = db.get(Setting, key)
    if row is None:
        db.add(Setting(key=key, value=value))
    else:
        row.value = value


def require_share(token: str, db: Session = Depends(get_db)) -> None:
    current = get_setting(db, SHARE_KEY)
    if not current or not hmac.compare_digest(token, current):
        raise HTTPException(404, "Link inválido ou substituído.")
