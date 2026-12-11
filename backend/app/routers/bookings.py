"""Owner calendar: list, create, move and delete bookings."""
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..booking_rules import check_free
from ..db import Booking
from ..deps import get_db, require_owner
from ..schemas import BookingIn, BookingOut, to_out

router = APIRouter(prefix="/api/bookings", tags=["bookings"], dependencies=[Depends(require_owner)])


@router.get("", response_model=list[BookingOut])
def list_bookings(
    start: datetime = Query(..., description="range start (local time)"),
    end: datetime = Query(..., description="range end (local time)"),
    db: Session = Depends(get_db),
):
    q = select(Booking).where(Booking.start < end, Booking.end > start).order_by(Booking.start)
    return [to_out(b) for b in db.scalars(q)]


@router.post("", response_model=BookingOut, status_code=201)
def create_booking(data: BookingIn, db: Session = Depends(get_db)):
    end = data.start + timedelta(hours=data.hours)
    check_free(db, data, end)
    b = Booking(
        studio=data.studio, start=data.start, end=end, client_name=data.client_name,
        phone=data.phone.strip(), note=data.note.strip(),
    )
    db.add(b)
    db.commit()
    return to_out(b)


@router.put("/{booking_id}", response_model=BookingOut)
def update_booking(booking_id: int, data: BookingIn, db: Session = Depends(get_db)):
    b = db.get(Booking, booking_id)
    if b is None:
        raise HTTPException(404, "Reserva não encontrada.")
    end = data.start + timedelta(hours=data.hours)
    check_free(db, data, end, exclude_id=booking_id)
    b.studio, b.start, b.end = data.studio, data.start, end
    b.client_name, b.phone, b.note = data.client_name, data.phone.strip(), data.note.strip()
    db.commit()
    return to_out(b)


@router.delete("/{booking_id}", status_code=204)
def delete_booking(booking_id: int, db: Session = Depends(get_db)):
    b = db.get(Booking, booking_id)
    if b is None:
        raise HTTPException(404, "Reserva não encontrada.")
    db.delete(b)
    db.commit()
