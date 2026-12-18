"""Request and response models. Validation of studio rules happens here, before any route runs."""
from datetime import datetime
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .db import Booking
from .rules import CLOSE_HOUR, HOURS_MESSAGE, MAX_HOURS, OPEN_HOUR

Studio = Literal["small", "big"]


class BookingIn(BaseModel):
    studio: Studio
    start: datetime
    hours: int = Field(ge=1, le=MAX_HOURS)  # whole hours only, 1h minimum
    client_name: str = Field(min_length=1, max_length=120)
    phone: str = Field(default="", max_length=40)
    note: str = Field(default="", max_length=2000)

    @field_validator("start")
    @classmethod
    def on_hour_or_half_hour(cls, v: datetime) -> datetime:
        if v.tzinfo is not None:
            raise ValueError("send the studio's local time without a timezone, e.g. 2026-12-12T21:30:00")
        if v.minute not in (0, 30) or v.second or v.microsecond:
            raise ValueError("start must be on the hour or half hour, e.g. 21:00 or 21:30")
        return v

    @model_validator(mode="after")
    def within_opening_hours(self):
        start_min = self.start.hour * 60 + self.start.minute
        if start_min < OPEN_HOUR * 60 or start_min + self.hours * 60 > CLOSE_HOUR * 60:
            raise ValueError(HOURS_MESSAGE)
        return self

    @field_validator("client_name")
    @classmethod
    def strip_name(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("client name is required")
        return v


class BookingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    studio: Studio
    start: datetime
    end: datetime
    hours: int
    client_name: str
    phone: str
    note: str
    source: str


def to_out(b: Booking) -> BookingOut:
    hours = int((b.end - b.start).total_seconds() // 3600)
    return BookingOut(
        id=b.id, studio=b.studio, start=b.start, end=b.end, hours=hours,
        client_name=b.client_name, phone=b.phone, note=b.note, source=b.source,
    )


class LoginIn(BaseModel):
    username: str = Field(max_length=80)
    password: str = Field(max_length=200)


class NotificationSettingsIn(BaseModel):
    email: str = Field(default="", max_length=254)
    phone: str = Field(default="", max_length=40)

    @field_validator("email")
    @classmethod
    def valid_email(cls, value: str) -> str:
        value = value.strip()
        if value and (value.count("@") != 1 or "." not in value.rsplit("@", 1)[-1] or any(c.isspace() for c in value)):
            raise ValueError("Introduza um endereço de email válido.")
        return value

    @field_validator("phone")
    @classmethod
    def clean_phone(cls, value: str) -> str:
        return value.strip()


class Busy(BaseModel):
    """What the public share link shows: busy or free, never who booked."""

    studio: Studio
    start: datetime
    end: datetime


class RequestIn(BookingIn):
    phone: str = Field(min_length=6, max_length=40)
    email: str = Field(default="", max_length=254)
    note: str = Field(default="", max_length=500)
    website: str = Field(default="", max_length=200)  # honeypot: people leave it empty

    @field_validator("email")
    @classmethod
    def valid_reply_address(cls, value: str) -> str:
        value = value.strip()
        if value and not re.fullmatch(r"[a-zA-Z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+", value):
            raise ValueError("Introduza um endereço de email válido.")
        return value


class RequestOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    studio: Studio
    start: datetime
    end: datetime
    client_name: str
    phone: str
    email: str
    note: str
    created_at: datetime


class RejectIn(BaseModel):
    message: str = Field(default="", max_length=500)
    send_email: bool = False

    @model_validator(mode="after")
    def require_message_for_email(self):
        self.message = self.message.strip()
        if self.send_email and not self.message:
            raise ValueError("Escreva a mensagem para o cliente.")
        return self


RefusalEmailResult = Literal["sent", "failed", "not_configured", "no_address", "not_requested"]
