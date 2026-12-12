# Studio Bookings

[![CI](https://github.com/pedrosobral1/studio-bookings/actions/workflows/ci.yml/badge.svg)](https://github.com/pedrosobral1/studio-bookings/actions/workflows/ci.yml)

A booking system for a two-room rehearsal studio. Staff manage reservations in one calendar. Customers open a share link to see availability and request a slot, and the owner approves or declines each request. Approved musicians can also book by WhatsApp message.

**Stack:** React 19 + TypeScript + Vite + FullCalendar · FastAPI + SQLAlchemy 2 + Alembic · SQLite (Postgres-ready) · Docker · GitHub Actions.
The interface is in European Portuguese, built for a real studio in Porto. This repository is a demo copy with fictional data.

| Owner dashboard | Customer share link |
|---|---|
| ![Owner dashboard: week calendar with two rooms and pending requests](docs/screenshots/owner-dashboard.png) | ![Customer view: the same week, showing only busy slots](docs/screenshots/customer-share-link.png) |

The customer sees the same week with every slot marked only as *Reservado*: no names, phones or notes leave the server.

## Architecture

```mermaid
flowchart LR
    Owner([Owner browser]) -->|session cookie| Proxy
    Customer([Customer browser]) -->|share link| Proxy
    Meta([WhatsApp Cloud API]) -->|signed webhook| Proxy
    Proxy[TLS reverse proxy<br/>Caddy / Cloudflare] --> API

    subgraph Container [Docker container · non-root · read-only]
        API[FastAPI] --> Routers
        Routers[routers: auth · bookings · requests<br/>public · settings · whatsapp] --> Rules[booking_rules<br/>overlap check + lock]
        Rules --> DB[(SQLite WAL<br/>or Postgres)]
        API --> SPA[built React dashboard]
    end

    API -.->|optional| SMTP[SMTP: new-request email]
    API -.->|reply| Meta
```

```
backend/
  app/
    main.py            app factory, security headers, CSRF origin check
    routers/           one module per area of the API
    booking_rules.py   overlap check, run in the same transaction as the write
    schemas.py         Pydantic models: opening hours, half-hour starts, lengths
    auth.py            scrypt hashing, session tokens, database-backed rate limits
    db.py              models, SQLite write lock, Alembic upgrade on start
    whatsapp.py        message parser (Portuguese dates), signature check, sender
  migrations/          Alembic revisions
  tests/               tests: rules, access control, webhook, concurrency
frontend/src/          owner dashboard and public page (same SPA)
```

## Security design

Every protection is in place from the first deploy, not added after an incident.

| Threat | Defence |
|---|---|
| Password guessing | scrypt (N=2¹⁵) hashes, constant-time comparison, the hash check runs even for an unknown username (no timing oracle), 5 failed logins per IP per 15 min |
| Session theft | 256-bit random tokens, only their SHA-256 is stored, `HttpOnly` + `Secure` + `SameSite=Strict` cookies, server-side logout and expiry |
| CSRF | `SameSite=Strict` plus an `Origin` (or `Referer`) check on every write; a write from another site, or with neither header, gets 403 |
| Customer data leaks (GDPR) | the share link returns busy/free only; clash messages for customers hide who holds the slot; decided requests are deleted after 30 days; the email and WhatsApp code never logs message content or phone numbers |
| Share link leaked | the owner can rotate it at any time; the old link returns 404 |
| Request spam | 5 requests per IP per hour, a honeypot field, and a cap of 30 pending requests |
| Rate limits bypassed by restarts | hits are stored in the database (hashed address, pruned after the window), shared by all workers |
| Double booking under load | SQLite transactions take the write lock up front (`BEGIN IMMEDIATE`); Postgres uses a per-studio advisory lock. A test fires 8 parallel bookings for one slot and expects exactly one success |
| Forged WhatsApp webhooks | HMAC-SHA256 signature check with Meta's app secret, an allowlist of sender numbers, 64 KB body limit |
| Webhook retries | each message ID is processed once; the booking and the idempotency record commit together |
| API reconnaissance | no `/docs` or `/openapi.json` in production; a strict Content-Security-Policy, HSTS, `nosniff`, `DENY` framing and `no-referrer` headers |
| Container escape / lateral movement | non-root user, read-only root filesystem, all Linux capabilities dropped, `no-new-privileges`, memory and PID limits, port bound to loopback behind the proxy |
| Vulnerable dependencies and leaked secrets | CI runs pip-audit, npm audit, a Trivy image scan and gitleaks over the full history |

## Run it

You need either **Docker with Compose v2**, or **Node.js 24 and [uv](https://docs.astral.sh/uv/)**
(uv fetches Python 3.12+ itself). The dashboard is in Portuguese.

The app uses port **8010**. If something else already uses it, pick another port as shown below;
otherwise the dashboard would talk to that other program and sign-in would fail.

**With Docker**

```bash
cp backend/.env.example .env
docker compose build
docker compose run --rm app python -m app.auth   # asks for a demo password (12+ characters), prints its hash
```

Put the printed hash in `.env` as `OWNER_PASSWORD_HASH='...'` (single quotes), then:

```bash
docker compose up        # or: HOST_PORT=8020 docker compose up
```

Open [127.0.0.1:8010](http://127.0.0.1:8010) and sign in as `demo-owner` with that password.
Behind HTTPS, remove `COOKIE_SECURE=0` from `.env`.

**For development** (two terminals)

Once, create `backend/.env.local`. It asks for a demo password of at least 12 characters:

```bash
cd backend
uv sync --locked
umask 077
hash="$(uv run python -m app.auth)" && sed "s|^OWNER_PASSWORD_HASH=$|OWNER_PASSWORD_HASH='$hash'|" .env.example > .env.local
unset hash
```

Then start the API, and the dashboard in a second terminal:

```bash
cd backend
uv run uvicorn app.main:app --host 127.0.0.1 --port 8010 --env-file .env.local --no-access-log --no-proxy-headers
```

```bash
cd frontend
npm ci
npm run dev -- --host 127.0.0.1          # API on another port: API_PORT=8020 npm run dev -- --host 127.0.0.1
                                         # dashboard on another port: add --port 5174
```

Open [127.0.0.1:5173](http://127.0.0.1:5173) and sign in as `demo-owner`. E-mail, WhatsApp and
extra origins are optional; they are listed, commented out, in `backend/.env.example`.

## Walk through a booking

1. Sign in as the owner and copy the customer link with **Copiar link**.
2. Open it in a private window, pick a free slot and send a request with fictional details.
3. Back in the dashboard, approve it under **Pedidos por confirmar**. It appears in the calendar and shows as busy on the customer page.

## Design decisions

- **SQLite first.** One small studio, one server: SQLite in WAL mode is fast, needs no extra service and is backed up by copying one file. `DB_URL` switches to Postgres with no code change; the advisory lock is already there.
- **Write lock on every transaction (SQLite).** Simple and provably correct for this load. The cost is that requests touching the database run one at a time, which is fine at a few requests per second. At higher load, move to Postgres, where only bookings in the same studio wait for each other.
- **Naive local times.** The studio works in Lisbon time only, so bookings are stored as Lisbon wall-clock times. This avoids converting every value and keeps 21:00 meaning 21:00 across daylight-saving changes.
- **Limits by client address.** Login and request limits count per IP, so the app must see the visitor's real address and nothing else. uvicorn trusts `X-Forwarded-For` only from the addresses in `FORWARDED_ALLOW_IPS` (the proxy); the dev command turns proxy headers off. Behind Cloudflare, the proxy must pass Cloudflare's visitor address, for example in Caddy `reverse_proxy { header_up X-Forwarded-For {http.request.header.CF-Connecting-IP} }` with the origin firewalled to Cloudflare only; otherwise every visitor shares one address and five bad logins lock everyone out.
- **One owner account in the env file.** There's no user table to attack or manage. Multi-staff support would mean adding users with roles and moving to OIDC sign-in.

## Checks

```bash
(cd backend && uv run --locked pytest -q)
(cd backend && DB_URL=sqlite:///./check.db uv run alembic upgrade head && DB_URL=sqlite:///./check.db uv run alembic check)
(cd frontend && npm ci && npm run build)
```

Schema changes: edit `app/db.py`, then `uv run alembic revision --autogenerate -m "what changed"`.
