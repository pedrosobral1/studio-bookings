"""Overlap check used before every write to the calendar."""
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import Booking
from .rules import STUDIO_NAMES
from .schemas import BookingIn


def check_free(
    db: Session, data: BookingIn, end: datetime, exclude_id: int | None = None, reveal: bool = True
) -> None:
    """Same studio, overlapping hours -> 409. Back-to-back (one ends 23:00, next starts 23:00) is fine.

    reveal=False hides who holds the slot, for customers on the share link.
    """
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
