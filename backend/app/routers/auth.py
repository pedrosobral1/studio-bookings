"""Owner login and logout. One owner account, configured in the server's env file."""
import hmac
import os
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import delete
from sqlalchemy.orm import Session

from .. import auth
from ..db import OwnerSession
from ..deps import SESSION_COOKIE, client_ip, cookie_secure, get_db, require_owner
from ..rules import now
from ..schemas import LoginIn

router = APIRouter(prefix="/api/auth", tags=["auth"])

SESSION_DAYS = 14
LOGIN_LIMIT = auth.RateLimiter("login", limit=5, window=15 * 60)  # failed logins per IP


@router.post("/login", status_code=204)
def login(data: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    ip = client_ip(request)
    if not LOGIN_LIMIT.allow(db, ip):
        raise HTTPException(429, "Demasiadas tentativas. Tente de novo daqui a 15 minutos.")
    stored = os.getenv("OWNER_PASSWORD_HASH", "")
    expected_user = os.getenv("OWNER_USERNAME", "").strip().casefold()
    user_ok = bool(expected_user) and hmac.compare_digest(data.username.strip().casefold(), expected_user)
    # Always run the hash check, so a wrong username takes as long as a wrong password.
    pass_ok = auth.verify_password(data.password, stored or auth.hash_password("unused"))
    if not (stored and user_ok and pass_ok):
        LOGIN_LIMIT.hit(db, ip)
        db.commit()
        raise HTTPException(401, "Utilizador ou palavra-passe errados.")
    token = auth.new_token()
    db.execute(delete(OwnerSession).where(OwnerSession.expires_at < now()))
    db.add(OwnerSession(token_hash=auth.token_hash(token), expires_at=now() + timedelta(days=SESSION_DAYS)))
    db.commit()
    response.set_cookie(
        SESSION_COOKIE, token, max_age=SESSION_DAYS * 86400, httponly=True,
        secure=cookie_secure(), samesite="strict", path="/",
    )


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        db.execute(delete(OwnerSession).where(OwnerSession.token_hash == auth.token_hash(token)))
        db.commit()
    response.delete_cookie(SESSION_COOKIE, path="/", secure=cookie_secure(), httponly=True, samesite="strict")


@router.get("/me")
def me(request: Request, db: Session = Depends(get_db)):
    try:
        require_owner(request, db)
    except HTTPException:
        return {"owner": False}
    return {"owner": True}
