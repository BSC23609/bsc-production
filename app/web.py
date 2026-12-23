"""Template rendering, flash messages and form helpers shared by the routers."""
from __future__ import annotations

import re
from datetime import date, datetime

from fastapi import Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates

from .config import BASE_DIR, posting_status, settings
from .security import ROLES, can

templates = Jinja2Templates(directory=str(BASE_DIR / "app" / "templates"))

BUILD = "PRD-21.3"

STATUS_CLASS = {
    "Ready": "s-amber", "Planning": "s-grey", "Released": "s-blue", "In Production": "s-amber", "Closed": "s-green",
    "Cancelled": "s-red", "Draft": "s-grey", "Posted": "s-green", "Failed": "s-red", "Uncertain": "s-amber",
    "Reserved": "s-blue", "Open": "s-blue", "Pending": "s-amber", "Passed": "s-green", "Partly rejected": "s-amber",
}
WO_TYPES = {"MTS": "Make to Stock", "MTO": "Make to Order", "JOB": "Job Work (customer material)",
            "SUB": "Subcontracting"}


def fmt_qty(v):
    try:
        return f"{float(v):,.3f}"
    except (TypeError, ValueError):
        return ""


def fmt_amt(v):
    try:
        return f"{float(v):,.2f}"
    except (TypeError, ValueError):
        return ""


def fmt_dt(v):
    if isinstance(v, datetime):
        return v.strftime("%d-%m-%Y %H:%M")
    if isinstance(v, date):
        return v.strftime("%d-%m-%Y")
    return v or ""


def fmt_n(v):
    """10.0 -> 10, 12.10 -> 12.1, 0 -> ''."""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return v or ""
    if f == 0:
        return ""
    return f"{f:.3f}".rstrip("0").rstrip(".")


templates.env.filters.update(qty=fmt_qty, amt=fmt_amt, dt=fmt_dt, n=fmt_n,
                             wst=lambda s: "Execute" if s == "Draft" else s)   # WIP waiting on the machine
def ready_count() -> int:
    """Items waiting in Ready for production (menu badge)."""
    try:
        from sqlalchemy import func, select

        from .db import SessionLocal
        from .models import WorkOrder
        with SessionLocal() as db:
            return db.execute(select(func.count()).select_from(WorkOrder).where(WorkOrder.status == "Ready")).scalar() or 0
    except Exception:
        return 0


templates.env.globals.update(ready_count=ready_count, STATUS_CLASS=STATUS_CLASS, WO_TYPES=WO_TYPES, ROLES=ROLES, settings=settings,
                             BUILD=BUILD, posting=lambda: posting_status(settings))


def flash(request: Request, msg: str, kind: str = "ok"):
    request.session.setdefault("flash", []).append([kind, msg])


def render(request: Request, name: str, user=None, **ctx):
    msgs = request.session.pop("flash", [])
    ctx.update(request=request, user=user, flashes=msgs, can=(lambda p: can(user, p)) if user else (lambda p: False),
               demo=settings.mode != "live")
    return templates.TemplateResponse(request, name, ctx)


def back(url: str):
    return RedirectResponse(url, status_code=303)


_ROW = re.compile(r"^(\w+)\[(\d+)\]\[(\w+)\]$")


def form_rows(form, prefix: str) -> list[dict]:
    """Collect fields named prefix[0][field] into a list of dicts, in index order."""
    rows: dict[int, dict] = {}
    for k, v in form.multi_items():
        m = _ROW.match(k)
        if m and m.group(1) == prefix:
            rows.setdefault(int(m.group(2)), {})[m.group(3)] = v
    return [rows[i] for i in sorted(rows)]


def fnum(v, default=0.0):
    try:
        return float(v) if v not in (None, "") else default
    except (TypeError, ValueError):
        return default


def fint(v, default=0):
    try:
        return int(float(v)) if v not in (None, "") else default
    except (TypeError, ValueError):
        return default
