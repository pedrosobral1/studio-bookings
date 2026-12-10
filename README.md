# Studio HR · Studio Bookings

A booking dashboard for a two-room rehearsal studio. Staff manage reservations in one calendar. Customers open a share link to see availability and request a slot. The owner approves or declines each request from the dashboard.

The interface is in European Portuguese. The frontend uses React, TypeScript, Vite, and FullCalendar. The FastAPI backend uses SQLAlchemy and SQLite.

## Run the demo

Install Node.js 24 and uv. Use two terminals from the repo root.

**Backend**

```bash
cd backend
uv sync --locked
umask 077
demo_hash="$(uv run python -m app.auth)" &&
  sed "s/^OWNER_PASSWORD_HASH=$/OWNER_PASSWORD_HASH='${demo_hash}'/" .env.example > .env.local &&
  uv run python -m uvicorn app.main:app --host 127.0.0.1 --port 8010 --env-file .env.local --no-access-log
unset demo_hash
```

Choose a local demo password of at least 12 characters when prompted. The example uses a local SQLite database and allows session cookies over loopback HTTP.

**Frontend**

```bash
cd frontend
npm ci
npm run dev -- --host 127.0.0.1
```

Open [localhost:5173](http://127.0.0.1:5173) and sign in as `demo-owner` with the password you just chose. The calendar starts empty. SMTP and WhatsApp credentials are optional for this workflow.

## Walk through a booking

1. Sign in as the owner and copy the customer link with **Copiar link**.
2. Open it in a private window. Pick a future date and submit a request with fictional customer details.
3. Back in the owner dashboard, approve it under **Pedidos por confirmar**. The approved booking appears in the calendar and its time slot shows as busy on the customer page.

## How it works

- The FastAPI backend enforces booking hours, half-hour start times, and overlap rules per room.
- Owner sessions store token hashes server-side. The share link exposes room availability without customer names, phone numbers, or notes, and the owner can rotate the link.
- Requests wait for owner approval before becoming reservations. Optional adapters support email notifications and WhatsApp booking messages.

## Checks

```bash
(cd backend && uv run --locked pytest -q)
(cd frontend && npm ci && npm run build)
```
