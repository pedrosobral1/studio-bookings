"""Owner notification settings (where to send new-request emails)."""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..deps import get_db, get_setting, require_owner, save_setting
from ..notifications import smtp_ready
from ..schemas import NotificationSettingsIn

router = APIRouter(prefix="/api/settings", tags=["settings"], dependencies=[Depends(require_owner)])


def _view(db: Session, email: str, phone: str) -> dict:
    return {
        "email": email,
        "phone": phone,
        "email_ready": smtp_ready(),
        "email_delivery_failed": bool(get_setting(db, "notification_email_error_at")),
    }


@router.get("")
def get_notification_settings(db: Session = Depends(get_db)):
    return _view(db, get_setting(db, "notification_email"), get_setting(db, "notification_phone"))


@router.put("")
def update_notification_settings(data: NotificationSettingsIn, db: Session = Depends(get_db)):
    save_setting(db, "notification_email", data.email)
    save_setting(db, "notification_phone", data.phone)
    db.commit()
    return _view(db, data.email, data.phone)
