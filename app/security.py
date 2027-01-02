"""Login, password hashing and role checks."""
from __future__ import annotations

import hashlib
import hmac
import os

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import get_db
from .models import User

ROLES = {
    "admin": "Admin (everything)",
    "planner": "Planner (masters, work orders)",
    "production": "Production (issue, WIP)",
    "quality": "Quality (inspection)",
    "stores": "Stores (indent, issue, weight adjustment)",
    "accounts": "Accounts (view all, cancel WIP, adjustments, retries)",
    "viewer": "Viewer (read only)",
    "operator": "Operator (my cutting programs only)",
}

PERMS = {
    "masters": {"admin", "planner"},
    "plan": {"admin", "planner"},
    "issue": {"admin", "production", "stores", "planner"},
    "wip": {"admin", "production"},
    "wip_cancel": {"admin", "accounts"},
    "quality": {"admin", "quality"},
    "adjust": {"admin", "stores", "accounts"},
    "postings": {"admin", "accounts"},
    "users": {"admin"},
    "myjobs": {"admin", "production", "operator"},
}


def hash_password(pw: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, 200_000)
    return f"pbkdf2${salt.hex()}${dk.hex()}"


def verify_password(pw: str, stored: str) -> bool:
    try:
        _, salt, dk = stored.split("$")
        test = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 200_000)
        return hmac.compare_digest(test.hex(), dk)
    except Exception:
        return False


class NotLoggedIn(Exception):
    pass


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    uid = request.session.get("uid")
    user = db.get(User, uid) if uid else None
    if not user or not user.active:
        raise NotLoggedIn()
    if user.role == "operator" and not request.url.path.startswith(OPERATOR_PATHS):
        raise HTTPException(303, headers={"Location": "/my"})       # operators only see their cutting programs
    return user


OPERATOR_PATHS = ("/my", "/password", "/logout", "/api/", "/static", "/offline")


def can(user: User, perm: str) -> bool:
    return user.role in PERMS.get(perm, {"admin"})


def need(perm: str):
    def dep(user: User = Depends(current_user)) -> User:
        if not can(user, perm):
            raise HTTPException(403, f"Your role ({user.role}) cannot do this.")
        return user
    return dep


class SetupNeeded(RuntimeError):
    pass


def ensure_admin(db: Session):
    """First start: create the admin user. Locally admin / admin123 (must be changed); on a public
    host the password must come from ADMIN_PASSWORD, so the site never starts with a known password."""
    from .config import settings
    if db.execute(select(User)).first() is None:
        pw = settings.admin_password
        if not pw:
            if settings.on_vercel:
                raise SetupNeeded("Set the ADMIN_PASSWORD environment variable in Vercel (at least 10 characters), "
                                  "then redeploy.")
            pw = "admin123"
        if len(pw) < 6:
            raise SetupNeeded("ADMIN_PASSWORD is too short.")
        db.add(User(username="admin", name="Administrator", password_hash=hash_password(pw), role="admin"))
        db.commit()
