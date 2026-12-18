"""Owner login, the customers' share link, and booking requests."""
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from app.db import BookingRequest, SessionLocal, Setting
from app.main import app
from app.notifications import send_request_notification

from .test_bookings import BROWSER, OWNER_PASSWORD, book, client  # noqa: F401

DAY = date.today() + timedelta(days=30)
FUTURE = f"{DAY}T21:00:00"
FUTURE_END = f"{DAY}T23:00:00"
RANGE = {"start": f"{DAY - timedelta(days=5)}T00:00", "end": f"{DAY + timedelta(days=5)}T00:00"}


def day_at(offset: int) -> str:
    return f"{DAY + timedelta(days=offset)}T21:00:00"


@pytest.fixture()
def owner(client):  # noqa: F811
    with SessionLocal() as db:
        db.execute(delete(BookingRequest))
        db.execute(delete(Setting))
        db.commit()
    return client


@pytest.fixture()
def anon():
    with TestClient(app, headers=BROWSER) as c:
        yield c


def share(owner):
    return owner.get("/api/share").json()["token"]


def request_body(**kw):
    return {"studio": "big", "start": FUTURE, "hours": 2, "client_name": "Banda C", "phone": "000000"} | kw


# ---------- login ----------

def test_owner_endpoints_need_login(anon):
    assert anon.get("/api/bookings", params={"start": "2099-01-01T00:00", "end": "2099-02-01T00:00"}).status_code == 401
    assert anon.post("/api/bookings", json={}).status_code in (401, 422)
    assert anon.get("/api/requests").status_code == 401
    assert anon.get("/api/share").status_code == 401
    assert anon.get("/api/auth/me").json() == {"owner": False}


def test_wrong_password_and_rate_limit(anon):
    for _ in range(5):
        assert anon.post("/api/auth/login", json={"username": "demo-owner", "password": "wrong"}).status_code == 401
    r = anon.post("/api/auth/login", json={"username": "demo-owner", "password": OWNER_PASSWORD})
    assert r.status_code == 429


def test_login_cookie_and_logout(owner):
    assert owner.get("/api/auth/me").json() == {"owner": True}
    cookie = owner.cookies.get("sp_session")
    assert cookie
    assert owner.post("/api/auth/logout").status_code == 204
    owner.cookies.set("sp_session", cookie)  # an old cookie must not work after logout
    assert owner.get("/api/requests").status_code == 401


def test_cross_site_write_refused(owner):
    r = owner.post("/api/bookings", json={}, headers={"origin": "https://evil.example"})
    assert r.status_code == 403


def test_write_without_origin_or_referer_refused(owner):
    del owner.headers["origin"]
    assert owner.post("/api/bookings", json={}).status_code == 403
    r = owner.post("/api/bookings", json={}, headers={"referer": "http://testserver/"})
    assert r.status_code != 403  # same-site Referer is enough when Origin is missing


# ---------- share link ----------

def test_public_view_is_busy_free_only(owner, anon):
    book(owner, start=FUTURE, client_name="Segredo", phone="111", note="nota")
    token = share(owner)
    rows = anon.get(f"/api/public/{token}/availability", params=RANGE).json()
    assert rows == [{"studio": "big", "start": FUTURE, "end": FUTURE_END}]


def test_wrong_or_rotated_link_is_404(owner, anon):
    token = share(owner)
    params = RANGE
    assert anon.get("/api/public/not-the-token/availability", params=params).status_code == 404
    owner.post("/api/share/rotate")
    assert anon.get(f"/api/public/{token}/availability", params=params).status_code == 404


def test_range_is_bounded(owner, anon):
    token = share(owner)
    r = anon.get(f"/api/public/{token}/availability", params={"start": "2099-01-01T00:00", "end": "2099-12-31T00:00"})
    assert r.status_code == 400


# ---------- requests ----------

def test_request_then_approve(owner, anon):
    token = share(owner)
    assert anon.post(f"/api/public/{token}/requests", json=request_body()).status_code == 201
    [req] = owner.get("/api/requests").json()
    assert req["client_name"] == "Banda C"
    b = owner.post(f"/api/requests/{req['id']}/approve").json()
    assert (b["source"], b["start"]) == ("request", FUTURE)
    assert owner.get("/api/requests").json() == []


def test_request_reject(owner, anon):
    token = share(owner)
    anon.post(f"/api/public/{token}/requests", json=request_body())
    [req] = owner.get("/api/requests").json()
    assert owner.post(f"/api/requests/{req['id']}/reject").status_code == 204
    assert owner.get("/api/requests").json() == []
    assert owner.post(f"/api/requests/{req['id']}/approve").status_code == 404


def test_refusal_email_is_sent_once(owner, anon, monkeypatch):
    sent = []
    monkeypatch.setenv("SMTP_HOST", "smtp.example")
    monkeypatch.setenv("SMTP_FROM", "studio@example.com")
    monkeypatch.setattr("app.notifications._deliver", sent.append)
    token = share(owner)
    path = f"/api/public/{token}/requests"
    assert anon.post(path, json=request_body(email="a@example.com,b@example.com")).status_code == 422
    assert anon.post(path, json=request_body(email="customer@example.com")).status_code == 201
    [req] = owner.get("/api/requests").json()
    assert req["email"] == "customer@example.com"
    reject = f"/api/requests/{req['id']}/reject"
    assert owner.post(reject, json={"send_email": True, "message": " "}).status_code == 422
    body = {"send_email": True, "message": "Já não há disponibilidade."}
    assert anon.post(reject, json=body).status_code == 401
    assert owner.post(reject, json=body).json() == {"email": "sent"}
    assert owner.post(reject, json=body).status_code == 404
    [message] = sent
    assert message["To"] == "customer@example.com"
    assert body["message"] in message.get_content()


def test_request_conflict_hides_other_client(owner, anon):
    book(owner, start=FUTURE, client_name="Segredo")
    token = share(owner)
    r = anon.post(f"/api/public/{token}/requests", json=request_body())
    assert r.status_code == 409 and "Segredo" not in r.text


def test_request_needs_phone_and_future_date(owner, anon):
    token = share(owner)
    assert anon.post(f"/api/public/{token}/requests", json=request_body(phone="")).status_code == 422
    assert anon.post(f"/api/public/{token}/requests", json=request_body(start="2000-01-01T21:00:00")).status_code == 400


def test_request_rate_limit(owner, anon):
    token = share(owner)
    for offset in range(1, 6):
        assert anon.post(f"/api/public/{token}/requests", json=request_body(start=day_at(offset))).status_code == 201
    assert anon.post(f"/api/public/{token}/requests", json=request_body(start=day_at(7))).status_code == 429


def test_honeypot_is_dropped(owner, anon):
    token = share(owner)
    assert anon.post(f"/api/public/{token}/requests", json=request_body(website="spam")).status_code == 201
    assert owner.get("/api/requests").json() == []


def test_approve_checks_clash(owner, anon):
    token = share(owner)
    anon.post(f"/api/public/{token}/requests", json=request_body())
    book(owner, start=FUTURE)
    [req] = owner.get("/api/requests").json()
    assert owner.post(f"/api/requests/{req['id']}/approve").status_code == 409


def test_allowed_origins_setting(owner, monkeypatch):
    monkeypatch.setenv("ALLOWED_ORIGINS", "https://reservas.example")
    r = owner.post("/api/share/rotate", headers={"origin": "https://reservas.example"})
    assert r.status_code == 200


def test_email_delivery_failure_is_visible_to_owner(owner, monkeypatch):
    monkeypatch.setenv("SMTP_HOST", "smtp.example")
    monkeypatch.setenv("SMTP_FROM", "studio@example.com")

    class BrokenSMTP:
        def __init__(self, *args, **kwargs):
            raise OSError("offline")

    monkeypatch.setattr("app.notifications.smtplib.SMTP", BrokenSMTP)
    send_request_notification(
        "owner@example.com", "big", DAY, DAY, "Banda C", "000000", ""
    )
    assert owner.get("/api/settings").json()["email_delivery_failed"] is True



def test_security_headers(client):  # noqa: F811
    headers = client.get("/api/health").headers
    assert "default-src 'self'" in headers["content-security-policy"]
    assert "frame-ancestors 'none'" in headers["content-security-policy"]
    assert headers["x-content-type-options"] == "nosniff"
