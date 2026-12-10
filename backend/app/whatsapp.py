"""WhatsApp Cloud API helpers for studio booking messages."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import unicodedata
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta


MONTHS = {
    "janeiro": 1, "fevereiro": 2, "marco": 3, "abril": 4, "maio": 5,
    "junho": 6, "julho": 7, "agosto": 8, "setembro": 9,
    "outubro": 10, "novembro": 11, "dezembro": 12,
}
WEEKDAYS = {
    "segunda": 0, "segunda-feira": 0, "terca": 1, "terca-feira": 1,
    "quarta": 2, "quarta-feira": 2, "quinta": 3, "quinta-feira": 3,
    "sexta": 4, "sexta-feira": 4, "sabado": 5, "domingo": 6,
}


@dataclass(frozen=True)
class BookingRequest:
    studio: str | None
    start: datetime | None
    hours: int | None
    client_name: str | None
    missing: tuple[str, ...]
    invalid: str | None = None


def normalize_text(value: str) -> str:
    decomposed = unicodedata.normalize("NFD", value.casefold())
    return "".join(char for char in decomposed if unicodedata.category(char) != "Mn")


def normalize_phone(value: str) -> str:
    return "".join(char for char in value if char.isdigit())


def allowed_senders() -> frozenset[str]:
    """Phone numbers allowed to book, from WHATSAPP_ALLOWED_SENDERS (comma-separated).

    The older single-number WHATSAPP_ALLOWED_SENDER is still read. Numbers live only in
    the server's env file, never in code.
    """
    raw = ",".join((os.getenv("WHATSAPP_ALLOWED_SENDERS", ""), os.getenv("WHATSAPP_ALLOWED_SENDER", "")))
    return frozenset(p for p in (normalize_phone(part) for part in raw.split(",")) if p)


def verify_signature(raw_body: bytes, signature: str | None, app_secret: str) -> bool:
    if not signature or not signature.startswith("sha256="):
        return False
    digest = hmac.new(app_secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(signature, f"sha256={digest}")


def parse_booking_request(text: str, today: date) -> BookingRequest:
    normalized = normalize_text(text)
    small_match = bool(re.search(r"\b(?:estudio\s+)?pequeno\b", normalized))
    big_match = bool(re.search(r"\b(?:estudio\s+)?grande\b", normalized))
    studio: str | None = "small" if small_match and not big_match else "big" if big_match and not small_match else None
    invalid = "Indica apenas um estúdio: Pequeno ou Grande." if small_match and big_match else None

    # The last explicit clock token is the start time; an earlier "2h" can be duration.
    clock_matches = list(re.finditer(r"(?<!\d)(\d{1,2})\s*(?:h(?:\s*(\d{2}))?(?![a-z])|:\s*(\d{2}))(?!\d)", normalized))
    if not clock_matches:
        clock_matches = list(re.finditer(r"\b(?:as|a)\s+(\d{1,2})\b", normalized))
    if len(clock_matches) == 1:
        only_clock = clock_matches[0]
        prefix = normalized[max(0, only_clock.start() - 8):only_clock.start()]
        explicit_time = bool(re.search(r"\b(?:as|a)\s*$", prefix))
        date_before = bool(re.search(
            r"\b(?:hoje|amanha|depois de amanha|\d{1,2}/\d{1,2}|\d{4}-\d{1,2}-\d{1,2}|"
            r"\d{1,2}\s+(?:de\s+)?(?:janeiro|fevereiro|marco|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro)|"
            r"segunda(?:-feira)?|terca(?:-feira)?|quarta(?:-feira)?|quinta(?:-feira)?|sexta(?:-feira)?|sabado|domingo)\b",
            normalized[:only_clock.start()],
        ))
        # A lone "2h" before a date is much more likely to mean duration than 02:00.
        # Ask for a start time instead of guessing when the token is ambiguous.
        if not explicit_time and not date_before and int(only_clock.group(1)) <= 12:
            clock_matches = []
    start_time: time | None = None
    time_span: tuple[int, int] | None = None
    for match in reversed(clock_matches):
        hour = int(match.group(1))
        minute = int(match.group(2) or match.group(3) or 0) if match.lastindex and match.lastindex >= 2 else 0
        if 0 <= hour <= 23 and minute in (0, 30):
            start_time = time(hour, minute)
            time_span = match.span()
            break
    if len(clock_matches) > 2:
        invalid = "A mensagem tem várias horas possíveis. Envia uma hora de início e uma duração, por exemplo: 2h 12 dezembro 21h."

    duration_text = normalized
    if time_span:
        duration_text = normalized[:time_span[0]] + " " + normalized[time_span[1]:]
    duration_matches = list(re.finditer(r"\b(\d{1,2})\s*(?:horas?|hrs?|h)\b", duration_text))
    duration_match = duration_matches[0] if duration_matches else None
    hours = int(duration_match.group(1)) if duration_match else None
    if len(duration_matches) > 1:
        invalid = "Indica apenas uma duração em horas completas."
    if hours is not None and not 1 <= hours <= 12:
        invalid = "A duração tem de ser entre 1 e 12 horas completas."

    start_date: date | None = None
    date_invalid = False
    for phrase, offset in (("depois de amanha", 2), ("amanha", 1), ("hoje", 0)):
        if re.search(rf"\b{re.escape(phrase)}\b", normalized):
            start_date = today + timedelta(days=offset)
            break

    if start_date is None:
        iso = re.search(r"\b(20\d{2})-(\d{1,2})-(\d{1,2})\b", normalized)
        numeric = re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{4}))?\b", normalized)
        month = re.search(
            r"\b(?:dia\s+)?(\d{1,2})\s+(?:de\s+)?(janeiro|fevereiro|marco|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro)(?:\s+(?:de\s+)?(20\d{2}))?\b",
            normalized,
        )
        try:
            if iso:
                start_date = date(int(iso.group(1)), int(iso.group(2)), int(iso.group(3)))
            elif numeric:
                day, month_number = int(numeric.group(1)), int(numeric.group(2))
                explicit_year = numeric.group(3)
                year = int(explicit_year or today.year)
                start_date = date(year, month_number, day)
                if explicit_year is None and start_date < today:
                    start_date = date(year + 1, month_number, day)
            elif month:
                day, month_number = int(month.group(1)), MONTHS[month.group(2)]
                explicit_year = month.group(3)
                year = int(explicit_year or today.year)
                start_date = date(year, month_number, day)
                if explicit_year is None and start_date < today:
                    start_date = date(year + 1, month_number, day)
        except ValueError:
            date_invalid = True

    if start_date is None and not date_invalid:
        for weekday, target in WEEKDAYS.items():
            if re.search(rf"\b{re.escape(weekday)}\b", normalized):
                offset = (target - today.weekday()) % 7 or 7
                start_date = today + timedelta(days=offset)
                break

    date_mentions = list(re.finditer(
        r"\b(?:depois de amanha|amanha|hoje|20\d{2}-\d{1,2}-\d{1,2}|\d{1,2}/\d{1,2}(?:/\d{4})?|"
        r"\d{1,2}\s+(?:de\s+)?(?:janeiro|fevereiro|marco|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro)|"
        r"segunda(?:-feira)?|terca(?:-feira)?|quarta(?:-feira)?|quinta(?:-feira)?|sexta(?:-feira)?|sabado|domingo)\b",
        normalized,
    ))
    if len(date_mentions) > 1:
        invalid = "A mensagem tem várias datas possíveis. Envia apenas uma data para a reserva."

    start = datetime.combine(start_date, start_time) if start_date and start_time else None
    name = re.search(r"\b(?:cliente|nome)\s*[:=]\s*([^,;\n]+)", text, re.IGNORECASE)
    client_name = name.group(1).strip() if name else os.getenv("WHATSAPP_DEFAULT_CLIENT_NAME", "").strip()

    missing: list[str] = []
    if studio is None:
        missing.append("estúdio (Pequeno ou Grande)")
    if hours is None:
        missing.append("duração em horas completas")
    if start_date is None:
        missing.append("data")
    if start_time is None:
        missing.append("hora de início")
    if not client_name:
        missing.append("nome do cliente (ou configurar o nome padrão)")
    invalid_message = invalid or ("A data não é válida; confirme dia, mês e ano." if date_invalid else None)
    return BookingRequest(studio, start, hours, client_name or None, tuple(missing), invalid_message)


def format_booking_reply(studio_name: str, start: datetime, hours: int, client_name: str) -> str:
    end = start + timedelta(hours=hours)
    start_display = start.strftime("%d/%m/%Y às %H:%M")
    end_display = end.strftime("%d/%m/%Y às %H:%M") if end.date() != start.date() else end.strftime("%H:%M")
    return f"Reserva confirmada: {studio_name}, {start_display}–{end_display}, {hours}h, cliente {client_name}."


def send_text_message(recipient: str, message: str) -> None:
    access_token = os.getenv("WHATSAPP_ACCESS_TOKEN", "").strip()
    phone_number_id = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "").strip()
    version = os.getenv("WHATSAPP_GRAPH_API_VERSION", "v27.0").strip()
    if not access_token or not phone_number_id or not re.fullmatch(r"v\d+\.\d+", version):
        raise RuntimeError("WhatsApp sending is not configured")

    url = f"https://graph.facebook.com/{version}/{phone_number_id}/messages"
    payload = json.dumps({
        "messaging_product": "whatsapp",
        "to": recipient,
        "type": "text",
        "text": {"preview_url": False, "body": message},
    }).encode()
    request = urllib.request.Request(
        url,
        data=payload,
        headers={"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            if not 200 <= response.status < 300:
                raise RuntimeError("WhatsApp reply was rejected")
    except (urllib.error.URLError, urllib.error.HTTPError) as exc:
        raise RuntimeError("WhatsApp reply could not be delivered") from exc
