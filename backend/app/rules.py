"""Studio rules shared by every way of booking: dashboard, share link and WhatsApp."""
from datetime import datetime
from zoneinfo import ZoneInfo

STUDIO_TZ = ZoneInfo("Europe/Lisbon")
STUDIO_NAMES = {"small": "Estúdio Pequeno", "big": "Estúdio Grande"}
MAX_HOURS = 12
OPEN_HOUR, CLOSE_HOUR = 9, 23  # bookings run between 09:00 and 23:00, same day
HOURS_MESSAGE = f"As reservas são entre as {OPEN_HOUR:02d}:00 e as {CLOSE_HOUR:02d}:00."


def now() -> datetime:
    """Studio local time, naive, matching how bookings are stored."""
    return datetime.now(STUDIO_TZ).replace(tzinfo=None)
