"""The customers' share link: busy/free availability and booking requests.

The owner creates and rotates the link; customers never see names, phones or notes.
"""
from datetime import datetime, timedelta

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import auth
from ..booking_rules import check_free
from ..db import Booking, BookingRequest
from ..deps import SHARE_KEY, client_ip, get_db, get_setting, require_owner, require_share, save_setting
from ..notifications import send_request_notification, smtp_ready
from ..rules import now
from ..schemas import Busy, RequestIn

router = APIRouter(tags=["share link"])

REQUEST_LIMIT = auth.RateLimiter("request", limit=5, window=60 * 60)  # customer requests per IP
MAX_PENDING = 30  # pending requests in total, so a flood can't fill the owner's inbox


@router.get("/api/share", dependencies=[Depends(require_owner)])
def get_share(db: Session = Depends(get_db)):
    token = get_setting(db, SHARE_KEY)
    if not token:
        token = auth.new_token()
        save_setting(db, SHARE_KEY, token)
        db.commit()
    return {"token": token}


@router.post("/api/share/rotate", dependencies=[Depends(require_owner)])
def rotate_share(db: Session = Depends(get_db)):
    token = auth.new_token()
    save_setting(db, SHARE_KEY, token)
    db.commit()
    return {"token": token}


@router.get("/api/public/{token}/availability", response_model=list[Busy], dependencies=[Depends(require_share)])
def public_availability(
    start: datetime = Query(...),
    end: datetime = Query(...),
    db: Session = Depends(get_db),
):
    if end <= start or end - start > timedelta(days=70):
        raise HTTPException(400, "Intervalo de datas inválido.")
    q = select(Booking).where(Booking.start < end, Booking.end > start).order_by(Booking.start)
    # Busy/free only: no names, phones or notes (GDPR data minimisation).
    return [Busy(studio=b.studio, start=b.start, end=b.end) for b in db.scalars(q)]


@router.post("/api/public/{token}/requests", status_code=201, dependencies=[Depends(require_share)])
def public_request(
    data: RequestIn, request: Request, background_tasks: BackgroundTasks, db: Session = Depends(get_db),
):
    if data.website:
        return {"ok": True}  # quietly drop bots
    ip = client_ip(request)
    if not REQUEST_LIMIT.allow(db, ip):
        raise HTTPException(429, "Já enviou vários pedidos. Tente mais tarde ou contacte o estúdio.")
    today = now()
    if data.start < today or data.start > today + timedelta(days=365):
        raise HTTPException(400, "Escolha uma data a partir de hoje e até um ano.")
    pending = db.scalar(select(func.count()).select_from(BookingRequest).where(BookingRequest.status == "pending"))
    if pending >= MAX_PENDING:
        raise HTTPException(503, "Há muitos pedidos por confirmar. Contacte o estúdio diretamente.")
    end = data.start + timedelta(hours=data.hours)
    check_free(db, data, end, reveal=False)
    REQUEST_LIMIT.hit(db, ip)
    db.add(BookingRequest(
        studio=data.studio, start=data.start, end=end, client_name=data.client_name,
        phone=data.phone.strip(), email=data.email, note=data.note.strip(),
    ))
    recipient = get_setting(db, "notification_email")
    db.commit()  # one transaction: overlap check, rate-limit hit and request
    if recipient and smtp_ready():
        background_tasks.add_task(
            send_request_notification,
            recipient, data.studio, data.start, end, data.client_name, data.phone.strip(), data.note.strip(),
        )
    return {"ok": True}
