"""Database: SQLite by default, Postgres by changing DB_URL only. Schema changes go through Alembic."""
import os
from datetime import datetime
from pathlib import Path

from sqlalchemy import Boolean, DateTime, Float, Index, String, Text, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

DB_URL = os.environ.get("DB_URL", "sqlite:///./studio.db")
IS_SQLITE = DB_URL.startswith("sqlite")
engine = create_engine(
    DB_URL,
    connect_args={"check_same_thread": False, "timeout": 15} if IS_SQLITE else {},
)

if IS_SQLITE:
    # pysqlite opens transactions lazily (on the first write), so two requests could both
    # read "slot is free" and then both insert. BEGIN IMMEDIATE takes SQLite's write lock at
    # the start of every transaction: check-then-insert runs one request at a time.
    @event.listens_for(engine, "connect")
    def _sqlite_connect(dbapi_conn, _record):
        dbapi_conn.isolation_level = None  # let SQLAlchemy emit BEGIN itself
        dbapi_conn.execute("PRAGMA journal_mode=WAL")  # readers don't block the writer
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    @event.listens_for(engine, "begin")
    def _sqlite_begin(conn):
        conn.exec_driver_sql("BEGIN IMMEDIATE")

SessionLocal = sessionmaker(engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


class Booking(Base):
    __tablename__ = "bookings"

    id: Mapped[int] = mapped_column(primary_key=True)
    studio: Mapped[str] = mapped_column(String(10), index=True)  # "small" | "big"
    start: Mapped[datetime] = mapped_column(DateTime, index=True)  # studio local time (Lisbon), naive
    end: Mapped[datetime] = mapped_column(DateTime, index=True)
    client_name: Mapped[str] = mapped_column(String(120))
    phone: Mapped[str] = mapped_column(String(40), default="")
    note: Mapped[str] = mapped_column(Text, default="")
    # Where the booking came from: "manual" or "whatsapp".
    source: Mapped[str] = mapped_column(String(20), default="manual")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class WhatsAppProcessedMessage(Base):
    """Idempotency and reply state for Meta webhook retries; inbound text is not stored."""

    __tablename__ = "whatsapp_processed_messages"

    message_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    reply_text: Mapped[str] = mapped_column(Text)
    reply_sent: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class OwnerSession(Base):
    """Owner login sessions. Only a SHA-256 of the cookie token is stored."""

    __tablename__ = "owner_sessions"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)


class Setting(Base):
    """Small key/value settings, e.g. the customers' share-link code."""

    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(40), primary_key=True)
    value: Mapped[str] = mapped_column(String(300))


class BookingRequest(Base):
    """A customer's request from the share link. Pending until the owner approves or refuses it."""

    __tablename__ = "booking_requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    studio: Mapped[str] = mapped_column(String(10))
    start: Mapped[datetime] = mapped_column(DateTime)
    end: Mapped[datetime] = mapped_column(DateTime)
    client_name: Mapped[str] = mapped_column(String(120))
    phone: Mapped[str] = mapped_column(String(40))
    email: Mapped[str] = mapped_column(String(254), default="", server_default="")
    note: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(10), default="pending", index=True)  # pending|approved|rejected
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class RateLimitHit(Base):
    """One counted attempt (failed login, customer request). Survives restarts and is shared by
    every worker process. Only a hash of the client address is stored, and rows are deleted
    once they leave the window."""

    __tablename__ = "rate_limit_hits"
    __table_args__ = (Index("ix_rate_limit_bucket_key_at", "bucket", "key_hash", "at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    bucket: Mapped[str] = mapped_column(String(20))
    key_hash: Mapped[str] = mapped_column(String(64))
    at: Mapped[float] = mapped_column(Float)  # Unix time


MIGRATIONS = Path(__file__).resolve().parent.parent / "migrations"


def init_db() -> None:
    """Bring the schema to the latest Alembic revision."""
    from alembic import command
    from alembic.config import Config

    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS))
    cfg.set_main_option("sqlalchemy.url", DB_URL)
    command.upgrade(cfg, "head")
