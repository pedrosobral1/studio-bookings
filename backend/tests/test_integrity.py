"""Guarantees that must hold under concurrency, restarts and schema changes."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from fastapi.testclient import TestClient
from sqlalchemy import inspect

from app import auth
from app.db import SessionLocal, engine
from app.main import app

from .test_bookings import BROWSER, OWNER_PASSWORD, client  # noqa: F401  (fixture: clean database per test)

SLOT = {"studio": "big", "start": "2026-12-19T21:00:00", "hours": 2}


def test_parallel_requests_cannot_double_book(client):  # noqa: F811
    """Eight owners' tabs book the same slot at the same instant: exactly one wins."""
    cookie = client.cookies.get("sp_session")
    workers = 8
    barrier = Barrier(workers)

    def attempt(i: int) -> int:
        c = TestClient(app, cookies={"sp_session": cookie}, headers=BROWSER)  # no `with`: startup already ran
        barrier.wait(timeout=10)
        return c.post("/api/bookings", json=SLOT | {"client_name": f"Banda {i}"}).status_code

    with ThreadPoolExecutor(workers) as pool:
        codes = sorted(pool.map(attempt, range(workers)))
    assert codes == [201] + [409] * (workers - 1)


def test_rate_limit_survives_a_new_limiter_instance(client):  # noqa: F811
    """A restart (new process, new limiter object) must not wipe the count."""
    first = auth.RateLimiter("test", limit=2, window=60)
    first.reset()
    with SessionLocal() as db:
        first.hit(db, "203.0.113.7")
        first.hit(db, "203.0.113.7")
        db.commit()
    restarted = auth.RateLimiter("test", limit=2, window=60)
    with SessionLocal() as db:
        assert not restarted.allow(db, "203.0.113.7")
        assert restarted.allow(db, "203.0.113.8")
    first.reset()


def test_rate_limit_stores_no_raw_address(client):  # noqa: F811
    limiter = auth.RateLimiter("test", limit=5, window=60)
    with SessionLocal() as db:
        limiter.hit(db, "203.0.113.7")
        db.commit()
    with engine.connect() as conn:
        stored = [row[0] for row in conn.exec_driver_sql("SELECT key_hash FROM rate_limit_hits")]
    assert stored and all("203.0.113.7" not in value for value in stored)
    limiter.reset()


def test_schema_is_managed_by_alembic(client):  # noqa: F811
    tables = set(inspect(engine).get_table_names())
    assert {"alembic_version", "bookings", "booking_requests", "rate_limit_hits"} <= tables
