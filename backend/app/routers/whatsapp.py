"""WhatsApp Cloud API webhook: approved senders book by text message.

Meta signs every call (X-Hub-Signature-256) and retries on failure, so each message ID is
processed once and its reply is stored until delivery succeeds.
"""
import hmac
import json
import logging
import os
from datetime import datetime, timedelta

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import PlainTextResponse
from pydantic import ValidationError
from sqlalchemy.orm import Session

from ..booking_rules import check_free
from ..db import Booking, SessionLocal, WhatsAppProcessedMessage
from ..rules import HOURS_MESSAGE, STUDIO_NAMES, STUDIO_TZ
from ..schemas import BookingIn
from ..whatsapp import (
    allowed_senders,
    format_booking_reply,
    normalize_phone,
    parse_booking_request,
    send_text_message,
    verify_signature,
)

router = APIRouter(prefix="/api/whatsapp/webhook", tags=["whatsapp"])
logger = logging.getLogger(__name__)

MAX_BODY = 65536
TEXT_ONLY_REPLY = "Envia o pedido como texto, por exemplo: Reserva Estúdio Pequeno 2h 12 dezembro 21h."


@router.get("", response_class=PlainTextResponse)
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
    today = datetime.now(STUDIO_TZ).date()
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
                studio=request.studio, start=request.start, hours=request.hours,
                client_name=request.client_name, phone=f"+{sender}",
            )
            end = data.start + timedelta(hours=data.hours)
            check_free(db, data, end)
        except ValidationError:
            record.reply_text = HOURS_MESSAGE
        except HTTPException as exc:
            record.reply_text = str(exc.detail)
        else:
            db.add(Booking(
                studio=data.studio, start=data.start, end=end, client_name=data.client_name,
                phone=data.phone, note="", source="whatsapp",
            ))
            record.reply_text = format_booking_reply(
                STUDIO_NAMES[data.studio], data.start, data.hours, data.client_name
            )
    # Booking and webhook idempotency record commit together. Meta retries cannot
    # create a second booking for the same message ID.
    db.commit()
    return record


def _incoming_messages(payload: dict) -> list[dict]:
    """Pull message objects out of Meta's nested payload, skipping anything malformed."""
    messages = []
    for entry in payload.get("entry", []):
        if not isinstance(entry, dict) or not isinstance(entry.get("changes", []), list):
            continue
        for change in entry.get("changes", []):
            value = change.get("value", {}) if isinstance(change, dict) else None
            if isinstance(value, dict) and isinstance(value.get("messages", []), list):
                messages.extend(m for m in value.get("messages", []) if isinstance(m, dict))
    return messages


@router.post("")
async def receive_whatsapp_webhook(request: Request):
    # Stop reading as soon as the body passes the limit, so a huge unsigned POST never fills memory.
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_BODY:
        raise HTTPException(413, "Webhook payload is too large.")
    raw_body = b""
    async for chunk in request.stream():
        raw_body += chunk
        if len(raw_body) > MAX_BODY:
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

    for message in _incoming_messages(payload):
        message_id = str(message.get("id", ""))
        sender = normalize_phone(str(message.get("from", "")))
        if not message_id or len(message_id) > 255 or sender not in senders:
            continue

        if message.get("type") == "text":
            text_payload = message.get("text", {})
            text = str(text_payload.get("body", "")) if isinstance(text_payload, dict) else ""
            fallback_reply = ""
        else:
            text, fallback_reply = "", TEXT_ONLY_REPLY

        with SessionLocal() as db:
            record = db.get(WhatsAppProcessedMessage, message_id)
            if record is None:
                if fallback_reply:
                    record = WhatsAppProcessedMessage(message_id=message_id, reply_text=fallback_reply, reply_sent=False)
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
