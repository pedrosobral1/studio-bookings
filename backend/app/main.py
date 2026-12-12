"""Studio bookings API (FastAPI). Serves the built dashboard from ./static in production."""
import os
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse

from .db import init_db
from .deps import cookie_secure
from .routers import auth, bookings, public, requests, settings, whatsapp

WEBHOOK_PATH = "/api/whatsapp/webhook"


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


# No /docs or /openapi.json in production: nothing to map for an attacker.
app = FastAPI(title="Studio Bookings", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def same_origin_writes(request: Request, call_next):
    """Refuse cross-site writes (CSRF defence on top of SameSite=strict cookies).

    The WhatsApp webhook is checked by Meta's signature instead.
    """
    if request.method not in ("GET", "HEAD", "OPTIONS") and request.url.path != WEBHOOK_PATH:
        # Browsers send Origin on every POST/PUT/DELETE; fall back to Referer, and refuse a write that has neither.
        source = request.headers.get("origin") or request.headers.get("referer")
        allowed = {o.strip().rstrip("/") for o in os.getenv("ALLOWED_ORIGINS", "").split(",") if o.strip()}
        parts = urlsplit(source or "")
        if not source or (parts.netloc != request.headers.get("host", "")
                          and f"{parts.scheme}://{parts.netloc}" not in allowed):
            return JSONResponse({"detail": "Pedido de outra origem recusado."}, status_code=403)
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Content-Security-Policy", CSP)
    if cookie_secure():
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
    return response


# Only the app's own files may load. Inline styles are allowed for the studio colour dots.
CSP = ("default-src 'self'; base-uri 'none'; object-src 'none'; frame-ancestors 'none'; form-action 'self'; "
       "script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; connect-src 'self'")

for module in (auth, settings, public, requests, bookings, whatsapp):
    app.include_router(module.router)


@app.get("/api/health")
def health():
    return {"ok": True}


# Production: the built dashboard is copied to backend/static (see Dockerfile).
STATIC = Path(__file__).resolve().parent.parent / "static"
if STATIC.is_dir():
    @app.get("/p/{token}", include_in_schema=False)
    def public_page(token: str):  # the customers' page is the same single-page app
        return FileResponse(STATIC / "index.html")

    from fastapi.staticfiles import StaticFiles

    app.mount("/", StaticFiles(directory=STATIC, html=True), name="dashboard")
