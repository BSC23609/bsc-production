"""Sales: open SO from SAP -> push to production."""
import re

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.sap import set_sap
from app.sap.mock import MockSap
from tests.test_web import ok


@pytest.fixture(scope="module")
def c():
    from tests.conftest import clean_production
    clean_production()
    set_sap(MockSap())
    with TestClient(app) as client:
        client.post("/login", data={"username": "admin", "password": "admin123"})
        yield client


def test_menu(c):
    r = ok(c.get("/"), "Open SO (from SAP)", "Upload sales order")
    assert "Shop floor (tablet)" not in r.text


def test_open_so_lists_sap_orders(c):
    r = ok(c.get("/sales/open-so", params={"d1": "2026-12-01", "d2": "2026-12-31", "show": "all"}),
           "SO 28530", "ASHOK LEYLAND LIMITED", "6080026682", "HR PLATE 5.8X1250X2500XE250", "Not pushed",
           "No cutting (trading)", "Push to production")
    assert 'value="28505:3"' not in r.text          # the angle line cannot be ticked
    assert 'value="28522:7"' in r.text
    ok(c.get("/sales/open-so", params={"q": "BHARKATH", "d1": "2026-12-01", "d2": "2026-12-31"}), "SO 28522")


def test_push_one_order(c):
    r = ok(c.post("/sales/push", data={"pick": ["28530:0", "28522:0"], "only": "28530"}),
           "Sent to production", "SO 28530", "from SAP", "JW-012340", "Prepare", "Ready for production")
    assert "SO 28522" not in r.text                  # only the order whose button was pressed
    wid = re.findall(r'href="/wo/(\d+)/edit"', r.text)[0]
    v = ok(c.get(f"/wo/{wid}"), "Make to Order", "SO 28530 line 1", "6080026682", "HR PLATE 5.8X1250X2500XE250")
    # the line now shows its work order and is no longer offered
    lst = c.get("/sales/open-so", params={"d1": "2026-12-01", "d2": "2026-12-31", "show": "all"}).text
    assert 'value="28530:0"' not in lst and re.search(r"RFP-\d{4}-\d{5}", lst)
    assert "SO 28530" not in c.get("/sales/open-so", params={"d1": "2026-12-01", "d2": "2026-12-31"}).text
    # pushing it again makes nothing new
    again = ok(c.post("/sales/push", data={"pick": ["28530:0"]}), "already have work orders")
    assert "Prepare" not in again.text


def test_push_several_lines_groups_by_coil(c):
    picks = [f"28522:{i}" for i in range(8)]
    r = ok(c.post("/sales/push", data={"pick": picks}), "SO 28522", "BHARKATH STEEL CORPORATION")
    assert len(re.findall(r'href="/wo/(\d+)/edit"', r.text)) == 8    # 8 different coil sizes
    assert "No 20 x 1250 E250 coil in stock" in r.text


def test_push_nothing_ticked(c):
    r = c.post("/sales/push", data={}, follow_redirects=True)
    ok(r, "Tick at least one")


def test_viewer_cannot_push(c):
    from app.db import SessionLocal
    from app.models import User
    from app.security import hash_password
    s = SessionLocal()
    if not s.query(User).filter_by(username="v1").first():
        s.add(User(username="v1", name="Viewer", password_hash=hash_password("viewer123"), role="viewer"))
        s.commit()
    s.close()
    with TestClient(app) as v:
        v.post("/login", data={"username": "v1", "password": "viewer123"})
        assert v.get("/sales/open-so").status_code in (302, 303, 403)
        assert "Open SO (from SAP)" not in v.get("/").text
