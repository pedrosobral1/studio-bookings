import os

assert "test.db" in os.environ["DB_URL"], "tests must run on the throwaway database (see conftest.py)"
OWNER_PASSWORD = "test-password-123"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import auth  # noqa: E402
from app.main import app  # noqa: E402
from app.routers.auth import LOGIN_LIMIT  # noqa: E402
from app.routers.public import REQUEST_LIMIT  # noqa: E402

os.environ["OWNER_PASSWORD_HASH"] = auth.hash_password(OWNER_PASSWORD)


# What a browser on the app's own page sends with every write.
BROWSER = {"Origin": "http://testserver"}


@pytest.fixture()
def client():
    with TestClient(app, headers=BROWSER) as c:  # startup runs the migrations
        LOGIN_LIMIT.reset()
        REQUEST_LIMIT.reset()
        assert c.post("/api/auth/login", json={"username": "demo-owner", "password": OWNER_PASSWORD}).status_code == 204
        for b in c.get("/api/bookings", params={"start": "2000-01-01T00:00", "end": "2100-01-01T00:00"}).json():
            c.delete(f"/api/bookings/{b['id']}")
        yield c


def book(c, **kw):
    body = {"studio": "big", "start": "2026-12-12T21:00:00", "hours": 2, "client_name": "Banda A"} | kw
    return c.post("/api/bookings", json=body)


def test_create_and_list(client):
    r = book(client, phone="912345678", note="bateria")
    assert r.status_code == 201
    assert r.json()["end"] == "2026-12-12T23:00:00"
    listed = client.get("/api/bookings", params={"start": "2026-12-01T00:00", "end": "2027-01-01T00:00"}).json()
    assert [b["client_name"] for b in listed] == ["Banda A"]


def test_half_hour_start_ok_other_minutes_rejected(client):
    assert book(client, start="2026-12-12T20:30:00").status_code == 201
    assert book(client, start="2026-12-13T21:15:00").status_code == 422


def test_whole_hours_minimum_one(client):
    assert book(client, hours=0).status_code == 422
    assert book(client, hours=1.5).status_code == 422


def test_overlap_same_studio_rejected(client):
    assert book(client).status_code == 201
    r = book(client, start="2026-12-12T20:00:00", client_name="Banda B")
    assert r.status_code == 409
    assert "Estúdio Grande" in r.json()["detail"]


def test_back_to_back_and_other_studio_ok(client):
    assert book(client).status_code == 201
    assert book(client, start="2026-12-12T19:00:00", client_name="Banda B").status_code == 201
    assert book(client, studio="small", client_name="Banda C").status_code == 201


def test_opening_hours_09_to_23(client):
    assert book(client, start="2026-12-12T09:00:00", hours=1).status_code == 201
    assert book(client, start="2026-12-12T22:00:00", hours=1).status_code == 201
    assert book(client, start="2026-12-12T08:30:00", hours=1).status_code == 422
    assert book(client, start="2026-12-12T22:30:00", hours=1).status_code == 422  # would end 23:30
    assert book(client, start="2026-12-12T23:00:00", hours=1).status_code == 422


def test_update_does_not_clash_with_itself_and_delete(client):
    b = book(client).json()
    r = client.put(f"/api/bookings/{b['id']}", json={"studio": "big", "start": "2026-12-12T20:00:00", "hours": 3, "client_name": "Banda A"})
    assert r.status_code == 200 and r.json()["hours"] == 3
    assert client.delete(f"/api/bookings/{b['id']}").status_code == 204
    assert client.delete(f"/api/bookings/{b['id']}").status_code == 404
