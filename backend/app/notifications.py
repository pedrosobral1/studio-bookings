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

logger = logging.getLogger(__name__)


def smtp_ready() -> bool:
    return bool(os.getenv("SMTP_HOST", "").strip() and os.getenv("SMTP_FROM", "").strip())


def _record_email_delivery(success: bool) -> None:
    """Keep a non-sensitive delivery state that the owner can see in Settings."""
    with SessionLocal() as db:
        save_setting(db, "notification_email_error_at", "" if success else now().isoformat(timespec="seconds"))
        db.commit()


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
        port = int(os.getenv("SMTP_PORT", "587"))
        timeout = 10
        username = os.getenv("SMTP_USERNAME", "")
        if os.getenv("SMTP_SSL", "0") == "1":
            server = smtplib.SMTP_SSL(host, port, timeout=timeout, context=ssl.create_default_context())
        else:
            server = smtplib.SMTP(host, port, timeout=timeout)
        with server:
            if os.getenv("SMTP_SSL", "0") != "1" and os.getenv("SMTP_STARTTLS", "1") == "1":
                server.starttls(context=ssl.create_default_context())
            if username:
                server.login(username, os.getenv("SMTP_PASSWORD", ""))
            server.send_message(message)
        _record_email_delivery(success=True)
    except Exception as exc:
        _record_email_delivery(success=False)
        logger.warning("Reservation email notification failed (%s)", type(exc).__name__)
