"""BSC Production app: FastAPI entry point."""
from __future__ import annotations

import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from .config import BASE_DIR, settings
from .db import SessionLocal, init_db
from .routers import api, core, floor, masters, notifications, production, reports, sales
from .security import NotLoggedIn, SetupNeeded, ensure_admin
from .web import render

_ready = False
_ready_lock = threading.Lock()


def ensure_ready():
    """Create/upgrade tables and the first admin once per process. Runs at start-up locally, and on the
    first request on Vercel (where start-up events are not guaranteed)."""
    global _ready
    if _ready:
        return
    with _ready_lock:
        if _ready:
            return
        if settings.on_vercel and (len(settings.secret_key) < 24 or settings.secret_key.lower().startswith("change-me")):
            raise SetupNeeded("Set the SECRET_KEY environment variable in Vercel (any random text, 32+ characters), "
                              "then redeploy.")
        init_db()
        with SessionLocal() as db:
            ensure_admin(db)
            masters.seed_masters(db)
        _ready = True


@asynccontextmanager
async def lifespan(_app):
    try:
        ensure_ready()
    except SetupNeeded:
        pass  # shown on every page until fixed
    from . import watchdog
    watchdog.start(settings)
    yield


app = FastAPI(title="BSC Production", docs_url=None, redoc_url=None, lifespan=lifespan)
app.add_middleware(SessionMiddleware, secret_key=settings.secret_key, session_cookie="bscprod",
                   max_age=12 * 3600, same_site="lax", https_only=settings.secure_cookies)
@app.middleware("http")
async def ready_gate(request: Request, call_next):
    from .watchdog import touch
    touch()
    if not _ready and not request.url.path.startswith("/static/"):
        from starlette.concurrency import run_in_threadpool
        try:
            await run_in_threadpool(ensure_ready)
        except SetupNeeded as e:
            return HTMLResponse(f"<h2>BSC Production: setup needed</h2><p>{e}</p>", status_code=503)
    sap = None
    if settings.mock_persist and settings.mode != "live" and not request.url.path.startswith("/static/"):
        from .sap import get_sap
        sap = get_sap()
        if hasattr(sap, "refresh"):
            from starlette.concurrency import run_in_threadpool
            await run_in_threadpool(sap.refresh)
    return await call_next(request)


app.mount("/static", StaticFiles(directory=str(BASE_DIR / "app" / "static")), name="static")
from . import pwa  # noqa: E402  installable app: manifest, service worker, offline page
app.include_router(pwa.router)
app.include_router(core.router)
app.include_router(reports.router)
app.include_router(sales.router)
app.include_router(notifications.router)
app.include_router(masters.router)
app.include_router(production.router)
app.include_router(api.router)
app.include_router(floor.router)
from .routers import operator as _operator  # noqa: E402  operators' own cutting programs
app.include_router(_operator.router)


@app.exception_handler(NotLoggedIn)
def not_logged_in(request: Request, exc: NotLoggedIn):
    if request.url.path.startswith("/api/"):
        return HTMLResponse("Not logged in", status_code=401)
    if request.method == "GET" and request.url.path not in ("/", "/login"):   # e.g. link from WhatsApp / mail
        request.session["next"] = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    return RedirectResponse("/login", status_code=303)


@app.exception_handler(HTTPException)
def http_error(request: Request, exc: HTTPException):
    if exc.status_code in (302, 303) and exc.headers and exc.headers.get("Location"):
        return RedirectResponse(exc.headers["Location"], status_code=303)
    if request.url.path.startswith("/api/"):
        return HTMLResponse(str(exc.detail), status_code=exc.status_code)
    resp = render(request, "error.html", None, code=exc.status_code, detail=exc.detail)
    resp.status_code = exc.status_code
    return resp
