"""Login, dashboard, users, SAP posting log, system check."""
from __future__ import annotations

import json
from datetime import date

from fastapi import APIRouter, Depends, Form, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import services
from ..posting import audit
from ..config import settings
from ..db import get_db
from ..models import (AuditLog, MaterialIndent, MaterialIssue, Quality, SapPosting, User, WeightAdjustment, Wip,
                      WorkOrder)
from ..sap import get_sap
from ..security import ROLES, current_user, hash_password, need, verify_password
from ..web import back, flash, render

router = APIRouter()


@router.get("/login")
def login_page(request: Request):
    return render(request, "login.html")


@router.post("/login")
def login(request: Request, username: str = Form(...), password: str = Form(...), db: Session = Depends(get_db)):
    key = username.strip().lower()
    u = db.execute(select(User).where(User.username == key)).scalar_one_or_none()
    if u is None and "@" in key:
        u = db.execute(select(User).where(func.lower(User.email) == key)).scalar_one_or_none()
    if not u or not u.active or not verify_password(password, u.password_hash):
        flash(request, "Wrong user name or password.", "err")
        return back("/login")
    nxt = request.session.get("next") or "/"
    request.session.clear()
    request.session["uid"] = u.id
    if password == "admin123":
        flash(request, "You are using the default password. Change it now under My password.", "warn")
    return back(nxt if nxt.startswith("/") and not nxt.startswith("//") else "/")


# ---------------------------------------------------------------- single sign-on from the group portal
_used_jti: dict[str, float] = {}


def _sso_fail(request: Request, msg: str):
    flash(request, msg, "err")
    return back("/login")


@router.get("/auth/sso")
def group_sso(request: Request, token: str = "", next: str = "", db: Session = Depends(get_db)):
    """The hub sends the browser here with a one-minute token signed with the secret only the hub and this
    app know (same hand-off as Work Tracker / QMS). We check it, find or create the user, start a session."""
    import secrets
    import time

    import jwt
    if not settings.sso_secret:
        return _sso_fail(request, "Group sign-in is not set up on this app yet.")
    try:
        claims = jwt.decode(token, settings.sso_secret, algorithms=["HS256"], issuer="bsg-hub",
                            audience=settings.sso_app_key, leeway=10)
    except jwt.ExpiredSignatureError:
        return _sso_fail(request, "That sign-in link expired. Open Production again from the group portal.")
    except Exception:
        return _sso_fail(request, "Group sign-in could not be verified.")
    now = time.time()
    for k in [k for k, t in _used_jti.items() if t < now]:
        _used_jti.pop(k, None)
    jti = str(claims.get("jti") or "")
    if jti:
        if jti in _used_jti:
            return _sso_fail(request, "That sign-in link was already used. Open Production again from the group portal.")
        _used_jti[jti] = now + 300
    ident = str(claims.get("sub") or claims.get("emp_no") or "").strip()
    email = str(claims.get("email") or "").strip().lower()
    name = str(claims.get("name") or "").strip()
    u = None
    if ident:
        u = db.execute(select(User).where(func.lower(User.username) == ident.lower())).scalar_one_or_none()
        if u is None and "@" in ident:
            u = db.execute(select(User).where(func.lower(User.email) == ident.lower())).scalar_one_or_none()
    if u is None and email:
        u = db.execute(select(User).where(func.lower(User.email) == email)).scalar_one_or_none()
    if u is None:
        if not settings.sso_auto_create or not (ident or email):
            return _sso_fail(request, "Your group account is not linked to a Production user. Ask IT to add you.")
        base = (email.split("@")[0] if email else ident).lower()[:50] or "user"
        uname, n = base, 1
        while db.execute(select(User).where(User.username == uname)).first():
            n += 1
            uname = f"{base}{n}"
        role = settings.sso_default_role if settings.sso_default_role in ROLES else "viewer"
        u = User(username=uname, name=name or uname, email=email or None, role=role,
                 password_hash=hash_password(secrets.token_urlsafe(24)))
        db.add(u)
        db.flush()
        audit(db, uname, "SSO_CREATE", "USER", u.id, f"created from group portal as {role}")
        db.commit()
        flash(request, f"Welcome {u.name}. Your Production account was created with the {role} role; "
                       "ask an admin if you need more access.", "warn")
    elif not u.active:
        return _sso_fail(request, "Your Production account is disabled. Ask IT.")
    else:
        changed = False
        if email and not u.email:
            u.email, changed = email, True
        if changed:
            db.commit()
    request.session.clear()
    request.session["uid"] = u.id
    request.session["sso"] = True
    target = next if (next.startswith("/") and not next.startswith("//") and "\\" not in next) else "/"
    resp = back(target)
    resp.headers["Referrer-Policy"] = "no-referrer"
    return resp


@router.get("/logout")
def logout(request: Request):
    request.session.clear()
    return back("/login")


@router.get("/")
def dashboard(request: Request, user=Depends(current_user), db: Session = Depends(get_db)):
    wo_counts = dict(db.execute(select(WorkOrder.status, func.count()).group_by(WorkOrder.status)).all())
    today = date.today()
    wips_today = db.execute(select(Wip).where(Wip.wip_date == today, Wip.status == "Posted")).scalars().all()
    tons_today = round(sum(sum(o.qty for o in w.outputs if o.kind == "good") for w in wips_today), 3)
    problems = db.execute(select(SapPosting).where(SapPosting.status.in_(["Failed", "Uncertain"]))
                          .order_by(SapPosting.id.desc()).limit(10)).scalars().all()
    active = db.execute(select(WorkOrder).where(WorkOrder.status.in_(["Released", "In Production"]))
                        .order_by(WorkOrder.priority, WorkOrder.id.desc()).limit(15)).scalars().all()
    qc_pending = db.execute(select(func.count()).select_from(Wip).where(Wip.status == "Draft")).scalar()  # Execute
    recent = db.execute(select(Wip).order_by(Wip.id.desc()).limit(8)).scalars().all()
    return render(request, "dashboard.html", user, wo_counts=wo_counts, wips_today=len(wips_today),
                  tons_today=tons_today, problems=problems, active=active, qc_pending=qc_pending, recent=recent)


# ---------------------------------------------------------------- users
@router.get("/users")
def users_page(request: Request, user=Depends(need("users")), db: Session = Depends(get_db)):
    rows = db.execute(select(User).order_by(User.username)).scalars().all()
    edit = db.get(User, int(request.query_params["edit"])) if request.query_params.get("edit") else None
    from ..models import Operator
    ops = db.execute(select(Operator).where(Operator.active).order_by(Operator.name)).scalars().all()
    return render(request, "users.html", user, rows=rows, edit=edit, operators=ops)


@router.post("/users")
async def users_save(request: Request, user=Depends(need("users")), db: Session = Depends(get_db)):
    f = await request.form()
    uid = f.get("id")
    uname = (f.get("username") or "").strip().lower()
    if not uname or f.get("role") not in ROLES:
        flash(request, "User name and role are required.", "err")
        return back("/users")
    u = db.get(User, int(uid)) if uid else None
    dup = db.execute(select(User).where(User.username == uname)).scalar_one_or_none()
    if dup and (not u or dup.id != u.id):
        flash(request, f"User name {uname} is taken.", "err")
        return back("/users")
    if u is None:
        if not f.get("password"):
            flash(request, "Set a password for the new user.", "err")
            return back("/users")
        u = User(username=uname, name="", password_hash="")
        db.add(u)
    u.username, u.name, u.role = uname, f.get("name") or uname, f.get("role")
    u.sap_user = (f.get("sap_user") or "")[:40]
    u.operator_id = int(f.get("operator_id")) if (f.get("operator_id") or "").isdigit() else None
    u.email = (f.get("email") or "").strip().lower()[:150] or None
    u.active = f.get("active") == "on"
    if f.get("password"):
        u.password_hash = hash_password(f.get("password"))
    db.commit()
    flash(request, f"Saved user {uname}.")
    return back("/users")


@router.get("/password")
def password_page(request: Request, user=Depends(current_user)):
    return render(request, "password.html", user)


@router.post("/password")
def password_save(request: Request, current: str = Form(...), new: str = Form(...), user=Depends(current_user),
                  db: Session = Depends(get_db)):
    u = db.get(User, user.id)
    if not verify_password(current, u.password_hash):
        flash(request, "Current password is wrong.", "err")
        return back("/password")
    if len(new) < 8:
        flash(request, "Use at least 8 characters.", "err")
        return back("/password")
    u.password_hash = hash_password(new)
    db.commit()
    flash(request, "Password changed.")
    return back("/")


# ---------------------------------------------------------------- SAP postings
@router.get("/postings")
def postings(request: Request, user=Depends(current_user), db: Session = Depends(get_db)):
    st = request.query_params.get("status") or ""
    q = select(SapPosting).order_by(SapPosting.id.desc()).limit(300)
    if st:
        q = q.where(SapPosting.status == st)
    rows = db.execute(q).scalars().all()
    return render(request, "postings.html", user, rows=rows, status=st)


@router.get("/postings/{pid}")
def posting_detail(pid: int, request: Request, user=Depends(current_user), db: Session = Depends(get_db)):
    p = db.get(SapPosting, pid)
    pretty = lambda s: json.dumps(json.loads(s), indent=2) if s and s.strip().startswith(("[", "{")) else (s or "")
    return render(request, "posting_detail.html", user, p=p, req=pretty(p.request), resp=pretty(p.response))


DOC_LINKS = {"WIP": "/wip/{}", "WIP-CANCEL": "/wip/{}", "ISSUE": "/issue/{}", "INDENT": "/indent/{}",
             "QC": "/quality/{}", "ADJ": "/adjust/{}"}


@router.post("/postings/{pid}/retry")
def posting_retry(pid: int, request: Request, user=Depends(need("postings")), db: Session = Depends(get_db)):
    p = db.get(SapPosting, pid)
    sap = get_sap()
    try:
        if p.doc_type == "WIP":
            res = services.post_wip(db, sap, db.get(Wip, p.doc_id), user.username)
        elif p.doc_type == "WIP-CANCEL":
            res = services.cancel_wip(db, sap, db.get(Wip, p.doc_id), user.username)
        elif p.doc_type == "ISSUE":
            res = services.post_issue(db, sap, db.get(MaterialIssue, p.doc_id), user.username)
        elif p.doc_type == "INDENT":
            res = services.post_indent(db, sap, db.get(MaterialIndent, p.doc_id), user.username)
        elif p.doc_type == "QC":
            res = services.post_quality(db, sap, db.get(Quality, p.doc_id), user.username)
        elif p.doc_type == "ADJ":
            res = services.post_adjustment(db, sap, db.get(WeightAdjustment, p.doc_id), user.username)
        else:
            res = {"ok": False, "error": "Unknown document type"}
        db.commit()
        flash(request, "Posted to SAP." if res["ok"] else f"Still not posted: {res['error']}",
              "ok" if res["ok"] else "err")
    except services.BizError as e:
        db.rollback()
        flash(request, str(e), "err")
    return back(f"/postings/{pid}")


# ---------------------------------------------------------------- system check / audit
@router.get("/system")
def system(request: Request, user=Depends(need("users")), db: Session = Depends(get_db)):
    info = {"Mode": settings.mode.upper(), "App database": settings.appdb_url.split("@")[-1],
            "SAP SQL": f"{settings.sql_server} / {settings.sql_database} as {settings.sql_user}" if settings.mode == "live"
            else "mock data", "Service Layer": (settings.sl_url or "-") + ("" if settings.sl_enabled or settings.mode != "live" else " (posting off)"),
            "Group sign-in": "on" if settings.sso_secret else "off", "Offset account": settings.offset_account,
            "Density": settings.density, "End-cut item": settings.endcut_item, "Scrap item": settings.scrap_item,
            "Defective item": settings.defective_item}
    checks = None
    if request.query_params.get("test"):
        from ..db import engine
        from ..health import run_checks
        checks = run_checks(engine, get_sap())
    audit = db.execute(select(AuditLog).order_by(AuditLog.id.desc()).limit(100)).scalars().all()
    return render(request, "system.html", user, info=info, checks=checks, audit=audit)
