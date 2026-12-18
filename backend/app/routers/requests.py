"""Owner review of customer requests: list, approve (becomes a booking) or reject."""
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..booking_rules import check_free
from ..db import Booking, BookingRequest
from ..deps import get_db, get_setting, require_owner
from ..notifications import send_refusal_email
from ..rules import now
from ..schemas import BookingIn, BookingOut, RefusalEmailResult, RejectIn, RequestOut, to_out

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


@router.post("/{request_id}/reject", response_model=dict[str, RefusalEmailResult])
def reject_request(
    request_id: int, data: RejectIn | None = None, db: Session = Depends(get_db),
) -> dict[str, RefusalEmailResult] | Response:
    r = _pending(db, request_id)
    recipient, studio, start, end = r.email, r.studio, r.start, r.end
    reply_to = get_setting(db, "notification_email") if data and data.send_email else None
    r.status, r.decided_at = "rejected", now()
    db.commit()
    if data is None:
        return Response(status_code=204)
    if not data.send_email:
        return {"email": "not_requested"}
    return {"email": send_refusal_email(recipient, studio, start, end, data.message, reply_to)}
