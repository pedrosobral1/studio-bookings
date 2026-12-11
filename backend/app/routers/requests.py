"""Owner review of customer requests: list, approve (becomes a booking) or reject."""
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..booking_rules import check_free
from ..db import Booking, BookingRequest
from ..deps import get_db, require_owner
from ..rules import now
from ..schemas import BookingIn, BookingOut, RequestOut, to_out

router = APIRouter(prefix="/api/requests", tags=["requests"], dependencies=[Depends(require_owner)])

REQUEST_RETENTION_DAYS = 30  # decided requests are then deleted (GDPR storage limitation)


@router.get("", response_model=list[RequestOut])
def list_requests(db: Session = Depends(get_db)):
    cutoff = now() - timedelta(days=REQUEST_RETENTION_DAYS)
    db.execute(delete(BookingRequest).where(BookingRequest.status != "pending", BookingRequest.decided_at < cutoff))
    db.commit()
    q = select(BookingRequest).where(BookingRequest.status == "pending").order_by(BookingRequest.start)
    return list(db.scalars(q))


def _pending(db: Session, request_id: int) -> BookingRequest:
    r = db.get(BookingRequest, request_id)
    if r is None or r.status != "pending":
        raise HTTPException(404, "Pedido não encontrado.")
    return r


@router.post("/{request_id}/approve", response_model=BookingOut)
def approve_request(request_id: int, db: Session = Depends(get_db)):
    r = _pending(db, request_id)
    hours = int((r.end - r.start).total_seconds() // 3600)
    data = BookingIn(studio=r.studio, start=r.start, hours=hours, client_name=r.client_name, phone=r.phone, note=r.note)
    check_free(db, data, r.end)
    b = Booking(studio=r.studio, start=r.start, end=r.end, client_name=r.client_name,
                phone=r.phone, note=r.note, source="request")
    db.add(b)
    r.status, r.decided_at = "approved", now()
    db.commit()
    return to_out(b)


@router.post("/{request_id}/reject", status_code=204)
def reject_request(request_id: int, db: Session = Depends(get_db)):
    r = _pending(db, request_id)
    r.status, r.decided_at = "rejected", now()
    db.commit()
