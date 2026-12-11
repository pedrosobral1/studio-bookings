"""Studio bookings API (FastAPI). Serves the built dashboard from ./static in production."""
import hmac
import json
import logging
import os
import smtplib
import ssl
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from email.message import EmailMessage
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

from urllib.parse import urlsplit

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from . import auth
from .db import Booking, BookingRequest, OwnerSession, SessionLocal, Setting, WhatsAppProcessedMessage, init_db
from .whatsapp import (
    allowed_senders,
    format_booking_reply,
    normalize_phone,
    parse_booking_request,
    send_text_message,
    verify_signature,
)

Studio = Literal["small", "big"]
STUDIO_NAMES = {"small": "Estúdio Pequeno", "big": "Estúdio Grande"}
MAX_HOURS = 12
OPEN_HOUR, CLOSE_HOUR = 9, 23  # bookings run between 09:00 and 23:00, same day
HOURS_MESSAGE = f"As reservas são entre as {OPEN_HOUR:02d}:00 e as {CLOSE_HOUR:02d}:00."
logger = logging.getLogger(__name__)


class BookingIn(BaseModel):
    studio: Studio
    start: datetime
    hours: int = Field(ge=1, le=MAX_HOURS)  # whole hours only, 1h minimum
    client_name: str = Field(min_length=1, max_length=120)
    phone: str = Field(default="", max_length=40)
    note: str = Field(default="", max_length=2000)

    @field_validator("start")
    @classmethod
    def on_hour_or_half_hour(cls, v: datetime) -> datetime:
        if v.tzinfo is not None:
            raise ValueError("send the studio's local time without a timezone, e.g. 2026-12-12T21:30:00")
        if v.minute not in (0, 30) or v.second or v.microsecond:
            raise ValueError("start must be on the hour or half hour, e.g. 21:00 or 21:30")
        return v

    @model_validator(mode="after")
    def within_opening_hours(self):
        start_min = self.start.hour * 60 + self.start.minute
        if start_min < OPEN_HOUR * 60 or start_min + self.hours * 60 > CLOSE_HOUR * 60:
            raise ValueError(HOURS_MESSAGE)
        return self

    @field_validator("client_name")
    @classmethod
    def strip_name(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("client name is required")
        return v


class BookingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    studio: Studio
    start: datetime
    end: datetime
    hours: int
    client_name: str
    phone: str
    note: str
    source: str


def to_out(b: Booking) -> BookingOut:
    hours = int((b.end - b.start).total_seconds() // 3600)
    return BookingOut(
        id=b.id, studio=b.studio, start=b.start, end=b.end, hours=hours,
        client_name=b.client_name, phone=b.phone, note=b.note, source=b.source,
    )


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def check_free(
    db: Session, data: BookingIn, end: datetime, exclude_id: int | None = None, reveal: bool = True
) -> None:
    """Same studio, overlapping hours -> 409. Back-to-back (one ends 23:00, next starts 23:00) is fine."""
    q = select(Booking).where(
        Booking.studio == data.studio, Booking.start < end, Booking.end > data.start
    )
    if exclude_id is not None:
        q = q.where(Booking.id != exclude_id)
    clash = db.scalars(q).first()
    if clash and not reveal:
        raise HTTPException(409, f"O {STUDIO_NAMES[data.studio]} já está reservado nesse horário.")
    if clash:
        raise HTTPException(
            409,
            f"O {STUDIO_NAMES[data.studio]} já está reservado nesse horário "
            f"({clash.start:%d/%m %H:%M}–{clash.end:%H:%M}, {clash.client_name}).",
        )


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


app = FastAPI(title="Studio Bookings", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

SESSION_COOKIE = "sp_session"
SESSION_DAYS = 14
LOGIN_LIMIT = auth.RateLimiter(limit=5, window=15 * 60)       # failed logins per IP
REQUEST_LIMIT = auth.RateLimiter(limit=5, window=60 * 60)     # customer requests per IP
MAX_PENDING = 30                                              # pending requests in total
REQUEST_RETENTION_DAYS = 30                                   # decided requests are then deleted


def _client_ip(request: Request) -> str:
    # Behind Caddy, uvicorn's --proxy-headers (trusting 127.0.0.1 only) sets the real client address.
    return request.client.host if request.client else "unknown"


def _cookie_secure() -> bool:
    return os.getenv("COOKIE_SECURE", "1") != "0"


@app.middleware("http")
async def same_origin_writes(request: Request, call_next):
    """Refuse cross-site writes. The WhatsApp webhook is checked by Meta's signature instead."""
    if request.method not in ("GET", "HEAD", "OPTIONS") and request.url.path != "/api/whatsapp/webhook":
        origin = request.headers.get("origin")
        allowed = {o.strip().rstrip("/") for o in os.getenv("ALLOWED_ORIGINS", "").split(",") if o.strip()}
        if origin and urlsplit(origin).netloc != request.headers.get("host", "") and origin.rstrip("/") not in allowed:
            return JSONResponse({"detail": "Pedido de outra origem recusado."}, status_code=403)
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("X-Frame-Options", "DENY")
    return response


def _now() -> datetime:
    return datetime.now(ZoneInfo("Europe/Lisbon")).replace(tzinfo=None)


def require_owner(request: Request, db: Session = Depends(get_db)) -> None:
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        row = db.get(OwnerSession, auth.token_hash(token))
        if row is not None and row.expires_at > _now():
            return
    raise HTTPException(401, "Inicie sessão.")


class LoginIn(BaseModel):
    username: str = Field(max_length=80)
    password: str = Field(max_length=200)


def _setting(db: Session, key: str) -> str:
    row = db.get(Setting, key)
    return row.value if row else ""


def _save_setting(db: Session, key: str, value: str) -> None:
    row = db.get(Setting, key)
    if row is None:
        db.add(Setting(key=key, value=value))
    else:
        row.value = value


def _smtp_ready() -> bool:
    return bool(os.getenv("SMTP_HOST", "").strip() and os.getenv("SMTP_FROM", "").strip())


def _record_email_delivery(success: bool) -> None:
    """Keep a non-sensitive delivery state that the owner can see in Settings."""
    with SessionLocal() as db:
        _save_setting(db, "notification_email_error_at", "" if success else _now().isoformat(timespec="seconds"))
        db.commit()


class NotificationSettingsIn(BaseModel):
    email: str = Field(default="", max_length=254)
    phone: str = Field(default="", max_length=40)

    @field_validator("email")
    @classmethod
    def valid_email(cls, value: str) -> str:
        value = value.strip()
        if value and (value.count("@") != 1 or "." not in value.rsplit("@", 1)[-1] or any(c.isspace() for c in value)):
            raise ValueError("Introduza um endereço de email válido.")
        return value

    @field_validator("phone")
    @classmethod
    def clean_phone(cls, value: str) -> str:
        return value.strip()


@app.get("/api/settings")
def get_notification_settings(db: Session = Depends(get_db), _owner: None = Depends(require_owner)):
    return {
        "email": _setting(db, "notification_email"),
        "phone": _setting(db, "notification_phone"),
        "email_ready": _smtp_ready(),
        "email_delivery_failed": bool(_setting(db, "notification_email_error_at")),
    }


@app.put("/api/settings")
def update_notification_settings(
    data: NotificationSettingsIn,
    db: Session = Depends(get_db),
    _owner: None = Depends(require_owner),
):
    _save_setting(db, "notification_email", data.email)
    _save_setting(db, "notification_phone", data.phone)
    db.commit()
    return {
        "email": data.email,
        "phone": data.phone,
        "email_ready": _smtp_ready(),
        "email_delivery_failed": bool(_setting(db, "notification_email_error_at")),
    }


def _send_request_notification(email: str, studio: str, start: datetime, end: datetime,
                               client_name: str, phone: str, note: str) -> None:
    """Send a pending request notification; never log addresses or booking details."""
    host = os.getenv("SMTP_HOST", "").strip()
    sender = os.getenv("SMTP_FROM", "").strip()
    if not host or not sender or not email:
        return
    message = EmailMessage()
    message["Subject"] = f"Novo pedido de reserva — {STUDIO_NAMES[studio]}"
    message["From"] = sender
    message["To"] = email
    message.set_content(
        "Foi recebido um novo pedido de reserva. Ainda não está confirmado.\n\n"
        f"Estúdio: {STUDIO_NAMES[studio]}\n"
        f"Data e hora: {start:%d/%m/%Y %H:%M}–{end:%H:%M}\n"
        f"Nome ou banda: {client_name}\nTelefone: {phone}\n"
        f"Nota: {note or '—'}\n\n"
        "Entre na área de gestão para aprovar ou recusar o pedido."
    )
    try:
        port = int(os.getenv("SMTP_PORT", "587"))
        timeout = 10
        if os.getenv("SMTP_SSL", "0") == "1":
            with smtplib.SMTP_SSL(host, port, timeout=timeout, context=ssl.create_default_context()) as server:
                username = os.getenv("SMTP_USERNAME", "")
                if username:
                    server.login(username, os.getenv("SMTP_PASSWORD", ""))
                server.send_message(message)
        else:
            with smtplib.SMTP(host, port, timeout=timeout) as server:
                if os.getenv("SMTP_STARTTLS", "1") == "1":
                    server.starttls(context=ssl.create_default_context())
                username = os.getenv("SMTP_USERNAME", "")
                if username:
                    server.login(username, os.getenv("SMTP_PASSWORD", ""))
                server.send_message(message)
        _record_email_delivery(success=True)
    except Exception as exc:
        _record_email_delivery(success=False)
        logger.warning("Reservation email notification failed (%s)", type(exc).__name__)


@app.post("/api/auth/login", status_code=204)
def login(data: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    ip = _client_ip(request)
    if not LOGIN_LIMIT.allow(ip):
        raise HTTPException(429, "Demasiadas tentativas. Tente de novo daqui a 15 minutos.")
    stored = os.getenv("OWNER_PASSWORD_HASH", "")
    expected_user = os.getenv("OWNER_USERNAME", "").strip().casefold()
    user_ok = bool(expected_user) and hmac.compare_digest(data.username.strip().casefold(), expected_user)
    # Always run the hash check, so a wrong username takes as long as a wrong password.
    pass_ok = auth.verify_password(data.password, stored or auth.hash_password("unused"))
    if not (stored and user_ok and pass_ok):
        LOGIN_LIMIT.hit(ip)
        raise HTTPException(401, "Utilizador ou palavra-passe errados.")
    token = auth.new_token()
    db.execute(delete(OwnerSession).where(OwnerSession.expires_at < _now()))
    db.add(OwnerSession(token_hash=auth.token_hash(token), expires_at=_now() + timedelta(days=SESSION_DAYS)))
    db.commit()
    response.set_cookie(
        SESSION_COOKIE, token, max_age=SESSION_DAYS * 86400, httponly=True,
        secure=_cookie_secure(), samesite="strict", path="/",
    )


@app.post("/api/auth/logout", status_code=204)
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        db.execute(delete(OwnerSession).where(OwnerSession.token_hash == auth.token_hash(token)))
        db.commit()
    response.delete_cookie(SESSION_COOKIE, path="/", secure=_cookie_secure(), httponly=True, samesite="strict")


@app.get("/api/auth/me")
def me(request: Request, db: Session = Depends(get_db)):
    try:
        require_owner(request, db)
    except HTTPException:
        return {"owner": False}
    return {"owner": True}


# ---------- share link for customers ----------

SHARE_KEY = "share_token"


def _share_token(db: Session) -> str | None:
    row = db.get(Setting, SHARE_KEY)
    return row.value if row else None


@app.get("/api/share")
def get_share(db: Session = Depends(get_db), _owner: None = Depends(require_owner)):
    token = _share_token(db)
    if token is None:
        token = auth.new_token()
        db.add(Setting(key=SHARE_KEY, value=token))
        db.commit()
    return {"token": token}


@app.post("/api/share/rotate")
def rotate_share(db: Session = Depends(get_db), _owner: None = Depends(require_owner)):
    row = db.get(Setting, SHARE_KEY)
    token = auth.new_token()
    if row is None:
        db.add(Setting(key=SHARE_KEY, value=token))
    else:
        row.value = token
    db.commit()
    return {"token": token}


def require_share(token: str, db: Session = Depends(get_db)) -> None:
    current = _share_token(db)
    if not current or not hmac.compare_digest(token, current):
        raise HTTPException(404, "Link inválido ou substituído.")


class Busy(BaseModel):
    studio: Studio
    start: datetime
    end: datetime


@app.get("/api/public/{token}/availability", response_model=list[Busy])
def public_availability(
    start: datetime = Query(...),
    end: datetime = Query(...),
    db: Session = Depends(get_db),
    _share: None = Depends(require_share),
):
    if end <= start or end - start > timedelta(days=70):
        raise HTTPException(400, "Intervalo de datas inválido.")
    q = select(Booking).where(Booking.start < end, Booking.end > start).order_by(Booking.start)
    # Busy/free only: no names, phones or notes (GDPR).
    return [Busy(studio=b.studio, start=b.start, end=b.end) for b in db.scalars(q)]


class RequestIn(BookingIn):
    phone: str = Field(min_length=6, max_length=40)
    note: str = Field(default="", max_length=500)
    website: str = Field(default="", max_length=200)  # honeypot: people leave it empty


@app.post("/api/public/{token}/requests", status_code=201)
def public_request(
    data: RequestIn, request: Request, background_tasks: BackgroundTasks,
    db: Session = Depends(get_db), _share: None = Depends(require_share)
):
    if data.website:
        return {"ok": True}  # quietly drop bots
    ip = _client_ip(request)
    if not REQUEST_LIMIT.allow(ip):
        raise HTTPException(429, "Já enviou vários pedidos. Tente mais tarde ou contacte o estúdio.")
    now = _now()
    if data.start < now or data.start > now + timedelta(days=365):
        raise HTTPException(400, "Escolha uma data a partir de hoje e até um ano.")
    pending = db.scalar(select(func.count()).select_from(BookingRequest).where(BookingRequest.status == "pending"))
    if pending >= MAX_PENDING:
        raise HTTPException(503, "Há muitos pedidos por confirmar. Contacte o estúdio diretamente.")
    end = data.start + timedelta(hours=data.hours)
    check_free(db, data, end, reveal=False)
    REQUEST_LIMIT.hit(ip)
    db.add(BookingRequest(
        studio=data.studio, start=data.start, end=end, client_name=data.client_name,
        phone=data.phone.strip(), note=data.note.strip(),
    ))
    db.commit()
    recipient = _setting(db, "notification_email")
    if recipient and _smtp_ready():
        background_tasks.add_task(
            _send_request_notification,
            recipient, data.studio, data.start, end, data.client_name, data.phone.strip(), data.note.strip(),
        )
    return {"ok": True}


# ---------- owner: pending requests ----------

class RequestOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    studio: Studio
    start: datetime
    end: datetime
    client_name: str
    phone: str
    note: str
    created_at: datetime


@app.get("/api/requests", response_model=list[RequestOut])
def list_requests(db: Session = Depends(get_db), _owner: None = Depends(require_owner)):
    cutoff = _now() - timedelta(days=REQUEST_RETENTION_DAYS)
    db.execute(delete(BookingRequest).where(BookingRequest.status != "pending", BookingRequest.decided_at < cutoff))
    db.commit()
    q = select(BookingRequest).where(BookingRequest.status == "pending").order_by(BookingRequest.start)
    return list(db.scalars(q))


def _pending(db: Session, request_id: int) -> BookingRequest:
    r = db.get(BookingRequest, request_id)
    if r is None or r.status != "pending":
        raise HTTPException(404, "Pedido não encontrado.")
    return r


@app.post("/api/requests/{request_id}/approve", response_model=BookingOut)
def approve_request(request_id: int, db: Session = Depends(get_db), _owner: None = Depends(require_owner)):
    r = _pending(db, request_id)
    hours = int((r.end - r.start).total_seconds() // 3600)
    data = BookingIn(studio=r.studio, start=r.start, hours=hours, client_name=r.client_name, phone=r.phone, note=r.note)
    check_free(db, data, r.end)
    b = Booking(studio=r.studio, start=r.start, end=r.end, client_name=r.client_name,
                phone=r.phone, note=r.note, source="request")
    db.add(b)
    r.status, r.decided_at = "approved", _now()
    db.commit()
    return to_out(b)


@app.post("/api/requests/{request_id}/reject", status_code=204)
def reject_request(request_id: int, db: Session = Depends(get_db), _owner: None = Depends(require_owner)):
    r = _pending(db, request_id)
    r.status, r.decided_at = "rejected", _now()
    db.commit()


@app.get("/api/whatsapp/webhook", response_class=PlainTextResponse)
def verify_whatsapp_webhook(
    mode: str | None = Query(default=None, alias="hub.mode"),
    verify_token: str | None = Query(default=None, alias="hub.verify_token"),
    challenge: str | None = Query(default=None, alias="hub.challenge"),
):
    expected_token = os.getenv("WHATSAPP_VERIFY_TOKEN", "")
    if not expected_token:
        raise HTTPException(503, "Webhook verification is not configured.")
    if mode == "subscribe" and verify_token and challenge and hmac.compare_digest(verify_token, expected_token):
        return challenge
    raise HTTPException(403, "Webhook verification failed.")


def _process_message(db: Session, message_id: str, sender: str, text: str) -> WhatsAppProcessedMessage:
    existing = db.get(WhatsAppProcessedMessage, message_id)
    if existing is not None:
        return existing

    record = WhatsAppProcessedMessage(message_id=message_id, reply_text="", reply_sent=False)
    db.add(record)
    today = datetime.now(ZoneInfo("Europe/Lisbon")).date()
    request = parse_booking_request(text, today)
    if request.invalid:
        record.reply_text = request.invalid
    elif request.missing:
        record.reply_text = (
            "Para criar a reserva, envie: " + ", ".join(request.missing)
            + ". Exemplo: Reserva Estúdio Pequeno 2h 12 dezembro 21h."
        )
    else:
        assert request.studio is not None and request.start is not None
        assert request.hours is not None and request.client_name is not None
        try:
            data = BookingIn(
                studio=request.studio,
                start=request.start,
                hours=request.hours,
                client_name=request.client_name,
                phone=f"+{sender}",
            )
            end = data.start + timedelta(hours=data.hours)
            check_free(db, data, end)
        except ValidationError:
            record.reply_text = HOURS_MESSAGE
        except HTTPException as exc:
            record.reply_text = str(exc.detail)
        else:
            db.add(Booking(
                studio=data.studio,
                start=data.start,
                end=end,
                client_name=data.client_name,
                phone=data.phone,
                note="",
                source="whatsapp",
            ))
            record.reply_text = format_booking_reply(
                STUDIO_NAMES[data.studio], data.start, data.hours, data.client_name
            )
    # Booking and webhook idempotency record commit together. Meta retries cannot
    # create a second booking for the same message ID.
    db.commit()
    return record


@app.post("/api/whatsapp/webhook")
async def receive_whatsapp_webhook(request: Request):
    raw_body = await request.body()
    if len(raw_body) > 65536:
        raise HTTPException(413, "Webhook payload is too large.")
    app_secret = os.getenv("WHATSAPP_APP_SECRET", "").strip()
    if not app_secret:
        raise HTTPException(503, "Webhook signature verification is not configured.")
    if not verify_signature(raw_body, request.headers.get("x-hub-signature-256"), app_secret):
        raise HTTPException(401, "Invalid webhook signature.")

    try:
        payload = json.loads(raw_body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise HTTPException(400, "Invalid webhook payload.")
    if not isinstance(payload, dict):
        raise HTTPException(400, "Invalid webhook payload.")

    senders = allowed_senders()
    if not senders:
        raise HTTPException(503, "Approved senders are not configured.")

    messages = []
    for entry in payload.get("entry", []):
        if not isinstance(entry, dict):
            continue
        changes = entry.get("changes", [])
        if not isinstance(changes, list):
            continue
        for change in changes:
            if not isinstance(change, dict):
                continue
            value = change.get("value", {})
            if isinstance(value, dict):
                incoming = value.get("messages", [])
                if isinstance(incoming, list):
                    messages.extend(incoming)

    for message in messages:
        if not isinstance(message, dict):
            continue
        message_id = str(message.get("id", ""))
        sender = normalize_phone(str(message.get("from", "")))
        if not message_id or len(message_id) > 255 or sender not in senders:
            continue

        if message.get("type") == "text":
            text_payload = message.get("text", {})
            text = str(text_payload.get("body", "")) if isinstance(text_payload, dict) else ""
            fallback_reply = ""
        else:
            text = ""
            fallback_reply = "Envia o pedido como texto, por exemplo: Reserva Estúdio Pequeno 2h 12 dezembro 21h."

        with SessionLocal() as db:
            record = db.get(WhatsAppProcessedMessage, message_id)
            if record is None:
                if fallback_reply:
                    record = WhatsAppProcessedMessage(
                        message_id=message_id, reply_text=fallback_reply, reply_sent=False
                    )
                    db.add(record)
                    db.commit()
                else:
                    record = _process_message(db, message_id, sender, text)
            reply, reply_sent = record.reply_text, record.reply_sent

        if not reply_sent and reply:
            try:
                await run_in_threadpool(send_text_message, sender, reply)
            except RuntimeError:
                # Never log message content, phone numbers, request URLs, or tokens.
                logger.warning("WhatsApp reply delivery failed")
                raise HTTPException(503, "Reply delivery failed; Meta may retry this event.")
            with SessionLocal() as db:
                record = db.get(WhatsAppProcessedMessage, message_id)
                if record is not None:
                    record.reply_sent = True
                    db.commit()

    return {"ok": True}


@app.get("/api/health")
def health():
    return {"ok": True}


@app.get("/api/bookings", response_model=list[BookingOut])
def list_bookings(
    start: datetime = Query(..., description="range start (local time)"),
    end: datetime = Query(..., description="range end (local time)"),
    db: Session = Depends(get_db),
    _owner: None = Depends(require_owner),
):
    q = select(Booking).where(Booking.start < end, Booking.end > start).order_by(Booking.start)
    return [to_out(b) for b in db.scalars(q)]


@app.post("/api/bookings", response_model=BookingOut, status_code=201)
def create_booking(data: BookingIn, db: Session = Depends(get_db), _owner: None = Depends(require_owner)):
    end = data.start + timedelta(hours=data.hours)
    check_free(db, data, end)
    b = Booking(
        studio=data.studio, start=data.start, end=end, client_name=data.client_name,
        phone=data.phone.strip(), note=data.note.strip(),
    )
    db.add(b)
    db.commit()
    return to_out(b)


@app.put("/api/bookings/{booking_id}", response_model=BookingOut)
def update_booking(
    booking_id: int, data: BookingIn, db: Session = Depends(get_db), _owner: None = Depends(require_owner)
):
    b = db.get(Booking, booking_id)
    if b is None:
        raise HTTPException(404, "Reserva não encontrada.")
    end = data.start + timedelta(hours=data.hours)
    check_free(db, data, end, exclude_id=booking_id)
    b.studio, b.start, b.end = data.studio, data.start, end
    b.client_name, b.phone, b.note = data.client_name, data.phone.strip(), data.note.strip()
    db.commit()
    return to_out(b)


@app.delete("/api/bookings/{booking_id}", status_code=204)
def delete_booking(booking_id: int, db: Session = Depends(get_db), _owner: None = Depends(require_owner)):
    b = db.get(Booking, booking_id)
    if b is None:
        raise HTTPException(404, "Reserva não encontrada.")
    db.delete(b)
    db.commit()


# Production: the built dashboard is copied to backend/static (see Dockerfile).
STATIC = Path(__file__).resolve().parent.parent / "static"
if STATIC.is_dir():
    @app.get("/p/{token}", include_in_schema=False)
    def public_page(token: str):  # the customers' page is the same single-page app
        return FileResponse(STATIC / "index.html")

    app.mount("/", StaticFiles(directory=STATIC, html=True), name="dashboard")
