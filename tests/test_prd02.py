"""PRD-02: group sign-in, posting switched off, shop-floor screens, stock, register, prints."""
import re
import time
from datetime import date
import uuid

import jwt
import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from app.sap import get_sap, set_sap
from app.sap.mock import MockSap
from tests.test_web import _create_wo, ok

SECRET = "test-group-secret-0123456789abcdef"


def _tok(**over):
    now = int(time.time())
    c = {"iss": "bsg-hub", "aud": "production", "sub": "E1042", "email": "kumar@bharatsteels.in",
         "name": "Kumar S", "company": "BSC", "jti": uuid.uuid4().hex, "iat": now, "exp": now + 60}
    c.update(over)
    return jwt.encode(c, SECRET, algorithm="HS256")


@pytest.fixture()
def sso(monkeypatch):
    monkeypatch.setattr(settings, "sso_secret", SECRET)
    monkeypatch.setattr(settings, "sso_app_key", "production")
    monkeypatch.setattr(settings, "sso_auto_create", True)
    monkeypatch.setattr(settings, "sso_default_role", "viewer")


def test_sso_creates_user_then_reuses(sso):
    with TestClient(app) as c:
        ok(c.get("/login"), "Sign in with Bharat Steel Group")
        r = c.get("/auth/sso", params={"token": _tok(), "next": "/wo"}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/wo"
        ok(c.get("/"), "Kumar S", "viewer")
    with TestClient(app) as c2:  # second launch finds the same user by email
        r = c2.get("/auth/sso", params={"token": _tok(sub="something-else")}, follow_redirects=False)
        assert r.headers["location"] == "/"
        ok(c2.get("/"), "Kumar S")


def test_sso_rejects_bad_tokens(sso):
    with TestClient(app) as c:
        for bad in (_tok(aud="qms"), _tok(iss="evil"), _tok(exp=int(time.time()) - 120),
                    jwt.encode({"iss": "bsg-hub", "aud": "production", "sub": "x", "exp": int(time.time()) + 60},
                               "wrong-key-wrong-key-wrong-key-00", algorithm="HS256"), "garbage"):
            r = c.get("/auth/sso", params={"token": bad}, follow_redirects=False)
            assert r.headers["location"] == "/login"
            assert c.get("/wo", follow_redirects=False).headers["location"] == "/login"
        t = _tok()
        assert c.get("/auth/sso", params={"token": t}, follow_redirects=False).headers["location"] == "/"
        c.get("/logout")
        # the same token cannot be used twice
        assert c.get("/auth/sso", params={"token": t}, follow_redirects=False).headers["location"] == "/login"
        # open redirect is ignored
        r = c.get("/auth/sso", params={"token": _tok(), "next": "//evil.com/x"}, follow_redirects=False)
        assert r.headers["location"] == "/"


def test_sso_off_without_secret(monkeypatch):
    monkeypatch.setattr(settings, "sso_secret", "")
    with TestClient(app) as c:
        assert "Sign in with Bharat Steel Group" not in c.get("/login").text
        assert c.get("/auth/sso", params={"token": _tok()}, follow_redirects=False).headers["location"] == "/login"


@pytest.fixture(scope="module")
def c():
    set_sap(MockSap())
    with TestClient(app) as client:
        client.post("/login", data={"username": "admin", "password": "admin123"})
        yield client


def _released(c, batch):
    wid = _create_wo(c, batch)
    c.post(f"/wo/{wid}/release")
    return wid


def test_floor_flow(c):
    ok(c.post("/masters/machines", data={"code": "CTL2", "name": "CTL Line 2", "active": "on"}, follow_redirects=True))
    wid = _released(c, "JW-012317")
    # attach the job to the machine
    from app.db import SessionLocal
    from app.models import Machine, WorkOrder
    s = SessionLocal()
    m = s.query(Machine).filter_by(code="CTL2").one()
    s.get(WorkOrder, wid).machine_id = m.id
    s.commit()
    mid = m.id
    s.close()
    ok(c.get("/floor"), "Choose your machine", "CTL2")
    r = ok(c.get(f"/floor/m/{mid}"), "Start")
    assert f'/floor/start/{wid}' in r.text
    r = c.post(f"/floor/start/{wid}", follow_redirects=True)
    ok(r, "Coil balance", "Setting started", "Finish and post to SAP")
    fid = int(re.search(r'/floor/wip/(\d+)/save', r.text).group(1))
    # second Start resumes the same entry
    assert f"/floor/wip/{fid}/save" in c.post(f"/floor/start/{wid}", follow_redirects=True).text
    for f in ("setting_start", "setting_end", "process_start", "process_end"):
        j = c.post(f"/floor/wip/{fid}/stamp", params={"field": f}).json()
        assert j["ok"] and re.match(r"\d\d:\d\d", j["time"])
    assert c.post(f"/floor/wip/{fid}/stamp", params={"field": "gi_entry"}).status_code == 400
    ok(c.post(f"/floor/wip/{fid}/save", data={"pcs0": "10", "pcs1": "", "scrap": "0.02", "action": "save"},
              follow_redirects=True), "Saved")
    r = c.post(f"/floor/wip/{fid}/save", data={"pcs0": "10", "pcs1": "4", "scrap": "0.02", "action": "post"},
               follow_redirects=True)
    ok(r, "posted to SAP", "JW-012317-A", "JW-012317-B", "Next job")
    # 10 x 2500 = 2.469 t, 4 x 6300 = 2.489 t
    ok(c.get(f"/wip/{fid}"), "2.469", "2.489")
    ok(c.get(f"/wip/{fid}/slip"), "PRODUCTION SLIP", "JW-012317-A")
    ok(c.get(f"/wo/{wid}/card"), "JOB CARD", "Cutting plan", "Posted so far")
    ok(c.get(f"/floor/m/{mid}"), "10/24 pcs")


def test_floor_empty_save_refused(c):
    wid = _released(c, "JW-012301")
    r = c.post(f"/floor/start/{wid}", follow_redirects=True)
    fid = int(re.search(r'/floor/wip/(\d+)/save', r.text).group(1))
    ok(c.post(f"/floor/wip/{fid}/save", data={"pcs0": "", "pcs1": "", "action": "save"}, follow_redirects=True),
       "Enter the pieces made")


def test_stock_and_register(c):
    ok(c.get("/stock"), "Type a batch")
    ok(c.get("/stock", params={"q": "JW-0123"}), "JW-012301", "Value")
    ok(c.get("/stock", params={"whs": "11"}), "JW-011997")
    r = ok(c.get("/reports/production", params={"d1": date.today().replace(day=1).isoformat(), "d2": date.today().isoformat()}), "By machine", "CTL2")
    assert "Yield" in r.text
    csv = c.get("/reports/production.csv", params={"d1": date.today().replace(day=1).isoformat(), "d2": date.today().isoformat()})
    assert csv.status_code == 200 and "text/csv" in csv.headers["content-type"]
    assert "JW-012317" in csv.text and csv.text.count("\n") >= 2


def test_posting_off_keeps_draft(c, monkeypatch):
    monkeypatch.setattr(settings, "mode", "live")
    monkeypatch.setattr(settings, "sl_enabled", False)
    wid = _released(c, "JW-012301")
    r = c.post(f"/floor/start/{wid}", follow_redirects=True)
    ok(r, "Posting to SAP is off", "Posting off")
    fid = int(re.search(r'/floor/wip/(\d+)/save', r.text).group(1))
    n_before = len(get_sap().docs)
    r = c.post(f"/floor/wip/{fid}/save", data={"pcs0": "3", "action": "post"}, follow_redirects=True)
    ok(r, "switched off")
    assert len(get_sap().docs) == n_before
    ok(c.get(f"/wip/{fid}"), "Execute")
