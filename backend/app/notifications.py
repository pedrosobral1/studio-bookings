"""Optional email to the owner when a customer sends a booking request."""
import logging
import os
import smtplib
import ssl
from datetime import datetime
from email.message import EmailMessage

from .db import SessionLocal
from .deps import save_setting
from .rules import STUDIO_NAMES, now
from .schemas import RefusalEmailResult

logger = logging.getLogger(__name__)


def smtp_ready() -> bool:
    return bool(os.getenv("SMTP_HOST", "").strip() and os.getenv("SMTP_FROM", "").strip())


def _record_email_delivery(success: bool) -> None:
    """Keep a non-sensitive delivery state that the owner can see in Settings."""
    with SessionLocal() as db:
        save_setting(db, "notification_email_error_at", "" if success else now().isoformat(timespec="seconds"))
        db.commit()


def _deliver(message: EmailMessage) -> None:
    host = os.getenv("SMTP_HOST", "").strip()
    port = int(os.getenv("SMTP_PORT", "587"))
    username = os.getenv("SMTP_USERNAME", "")
    implicit_tls = os.getenv("SMTP_SSL", "0") == "1"
    if implicit_tls:
        server = smtplib.SMTP_SSL(host, port, timeout=10, context=ssl.create_default_context())
    else:
        server = smtplib.SMTP(host, port, timeout=10)
    with server:
        if not implicit_tls and os.getenv("SMTP_STARTTLS", "1") == "1":
            server.starttls(context=ssl.create_default_context())
        if username:
            server.login(username, os.getenv("SMTP_PASSWORD", ""))
        server.send_message(message)


def send_refusal_email(recipient: str, studio: str, start: datetime, end: datetime,
                       text: str, reply_to: str | None) -> RefusalEmailResult:
    if not recipient:
        return "no_address"
    if not smtp_ready():
        return "not_configured"
    try:
        message = EmailMessage()
        message["Subject"] = f"O seu pedido de reserva — {STUDIO_NAMES[studio]}"
        message["From"] = os.getenv("SMTP_FROM", "").strip()
        message["To"] = recipient
        if reply_to:
            message["Reply-To"] = reply_to
        message.set_content(
            f"{text}\n\nPedido: {STUDIO_NAMES[studio]}, {start:%d/%m/%Y %H:%M}–{end:%H:%M}\n"
            "Este pedido não foi confirmado."
        )
        _deliver(message)
        return "sent"
    except Exception as exc:
        logger.warning("Refusal email failed (%s)", type(exc).__name__)
        return "failed"


def send_request_notification(email: str, studio: str, start: datetime, end: datetime,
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
        _deliver(message)
        _record_email_delivery(success=True)
    except Exception as exc:
        _record_email_delivery(success=False)
        logger.warning("Reservation email notification failed (%s)", type(exc).__name__)
