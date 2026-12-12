"""WhatsApp booking messages: parser, signature, allowlist, idempotency and replies.

Sender values here ("100", "200", "999") are placeholders, not phone numbers.
"""
import hashlib
import hmac
import json
from datetime import date, datetime

import pytest

import app.routers.whatsapp as webhook
from app.whatsapp import allowed_senders, parse_booking_request, verify_signature

from .test_bookings import client  # noqa: F401  (fixture: clean database per test)

SECRET = "test-app-secret"
TODAY = date(2026, 12, 8)  # a Tuesday


# ---------- parser ----------

def test_parse_full_message():
    r = parse_booking_request("Reserva Estúdio Grande 2h 12 dezembro 21h cliente: Banda A", TODAY)
    assert (r.studio, r.start, r.hours, r.client_name) == ("big", datetime(2026, 12, 12, 21), 2, "Banda A")
    assert r.missing == () and r.invalid is None


def test_parse_relative_date_and_half_hour():
    r = parse_booking_request("pequeno amanhã às 21h30 3 horas cliente: Ana", TODAY)
    assert (r.studio, r.start, r.hours) == ("small", datetime(2026, 12, 9, 21, 30), 3)


def test_parse_past_date_rolls_to_next_year():
    r = parse_booking_request("grande 2h 5/1 20h cliente: X", date(2026, 12, 8))
    assert r.start == datetime(2027, 1, 5, 20)


def test_parse_reports_missing_fields(monkeypatch):
    monkeypatch.delenv("WHATSAPP_DEFAULT_CLIENT_NAME", raising=False)
    r = parse_booking_request("quero reservar", TODAY)
    assert len(r.missing) == 5


def test_parse_both_studios_is_invalid():
    r = parse_booking_request("pequeno ou grande 2h amanhã 21h cliente: X", TODAY)
    assert r.invalid and r.studio is None


def test_parse_duration_out_of_range():
    r = parse_booking_request("grande 13h amanhã às 10h cliente: X", TODAY)
    assert r.invalid


def test_default_client_name(monkeypatch):
    monkeypatch.setenv("WHATSAPP_DEFAULT_CLIENT_NAME", "Cliente habitual")
    assert parse_booking_request("grande 2h amanhã 21h", TODAY).client_name == "Cliente habitual"


# ---------- signature and allowlist ----------

def sign(body: bytes) -> str:
    return "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()


def test_signature():
    body = b'{"a":1}'
    assert verify_signature(body, sign(body), SECRET)
    assert not verify_signature(body, sign(b"other"), SECRET)
    assert not verify_signature(body, None, SECRET)


def test_allowed_senders_list(monkeypatch):
    monkeypatch.setenv("WHATSAPP_ALLOWED_SENDERS", " +100, 200 ,")
    monkeypatch.delenv("WHATSAPP_ALLOWED_SENDER", raising=False)
    assert allowed_senders() == {"100", "200"}
    monkeypatch.delenv("WHATSAPP_ALLOWED_SENDERS")
    monkeypatch.setenv("WHATSAPP_ALLOWED_SENDER", "300")
    assert allowed_senders() == {"300"}


# ---------- webhook ----------

@pytest.fixture()
def hook(client, monkeypatch):  # noqa: F811
    monkeypatch.setenv("WHATSAPP_APP_SECRET", SECRET)
    monkeypatch.setenv("WHATSAPP_VERIFY_TOKEN", "verify-me")
    monkeypatch.setenv("WHATSAPP_ALLOWED_SENDERS", "100,200")
    monkeypatch.delenv("WHATSAPP_ALLOWED_SENDER", raising=False)
    sent: list[tuple[str, str]] = []
    monkeypatch.setattr(webhook, "send_text_message", lambda to, text: sent.append((to, text)))
    client.sent = sent
    return client


def post(c, sender: str, text: str, message_id: str):
    payload = {"entry": [{"changes": [{"value": {"messages": [
        {"id": message_id, "from": sender, "type": "text", "text": {"body": text}}]}}]}]}
    body = json.dumps(payload).encode()
    return c.post("/api/whatsapp/webhook", content=body,
                  headers={"x-hub-signature-256": sign(body), "content-type": "application/json"})


def bookings(c):
    return c.get("/api/bookings", params={"start": "2000-01-01T00:00", "end": "2100-01-01T00:00"}).json()


def test_verify_handshake(hook):
    ok = hook.get("/api/whatsapp/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "verify-me", "hub.challenge": "42"})
    assert ok.status_code == 200 and ok.text == "42"
    bad = hook.get("/api/whatsapp/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "no", "hub.challenge": "42"})
    assert bad.status_code == 403


def test_bad_signature_rejected(hook):
    r = hook.post("/api/whatsapp/webhook", content=b"{}", headers={"x-hub-signature-256": "sha256=00"})
    assert r.status_code == 401
    assert bookings(hook) == []


def test_allowed_sender_books_and_gets_reply(hook):
    assert post(hook, "100", "Grande 2h 12 dezembro 2099 21h cliente: Banda A", "m1").status_code == 200
    [b] = bookings(hook)
    assert (b["studio"], b["start"], b["source"], b["client_name"]) == ("big", "2099-12-12T21:00:00", "whatsapp", "Banda A")
    assert hook.sent[0][0] == "100" and hook.sent[0][1].startswith("Reserva confirmada")


def test_second_allowed_sender_also_books(hook):
    post(hook, "200", "Pequeno 1h 12 dezembro 2099 10h cliente: B", "m2")
    assert len(bookings(hook)) == 1


def test_unknown_sender_ignored(hook):
    assert post(hook, "999", "Grande 2h 12 dezembro 2099 21h cliente: X", "m3").status_code == 200
    assert bookings(hook) == [] and hook.sent == []


def test_retry_does_not_book_twice(hook):
    for _ in range(2):
        post(hook, "100", "Grande 2h 12 dezembro 2099 21h cliente: X", "same-id")
    assert len(bookings(hook)) == 1
    assert len(hook.sent) == 1


def test_conflict_gets_reply_and_no_booking(hook):
    post(hook, "100", "Grande 2h 12 dezembro 2099 21h cliente: A", "c1")
    post(hook, "100", "Grande 2h 12 dezembro 2099 22h cliente: B", "c2")
    assert len(bookings(hook)) == 1
    assert not hook.sent[1][1].startswith("Reserva confirmada")


def test_missing_details_reply(hook, monkeypatch):
    monkeypatch.delenv("WHATSAPP_DEFAULT_CLIENT_NAME", raising=False)
    post(hook, "100", "olá, queria reservar", "q1")
    assert bookings(hook) == []
    assert hook.sent[0][1].startswith("Para criar a reserva")


def test_not_configured_returns_503(client, monkeypatch):  # noqa: F811
    monkeypatch.delenv("WHATSAPP_APP_SECRET", raising=False)
    assert client.post("/api/whatsapp/webhook", content=b"{}").status_code == 503


@pytest.mark.parametrize("text, start, hours", [
    ("grande 2 horas amanhã às 21h cliente: X", datetime(2026, 12, 9, 21), 2),
    ("grande amanhã 21:30 2hrs cliente: X", datetime(2026, 12, 9, 21, 30), 2),
    ("grande 2h amanhã 21h cliente: X", datetime(2026, 12, 9, 21), 2),
    ("grande amanhã às 20h 4 horas cliente: X", datetime(2026, 12, 9, 20), 4),
])
def test_parse_duration_words_are_not_times(text, start, hours):
    r = parse_booking_request(text, TODAY)
    assert (r.start, r.hours, r.invalid) == (start, hours, None)


def test_outside_opening_hours_gets_reply(hook):
    post(hook, "100", "Grande 2h 12 dezembro 2099 22h cliente: X", "late")
    assert bookings(hook) == []
    assert "09:00" in hook.sent[0][1]


def test_oversized_webhook_refused(hook):
    body = b"x" * (webhook.MAX_BODY + 1)
    r = hook.post("/api/whatsapp/webhook", content=body, headers={"x-hub-signature-256": sign(body)})
    assert r.status_code == 413
