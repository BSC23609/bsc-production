"""Sales order PDF -> draft work orders."""
import glob
import os
import re

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.sap import set_sap
from app.sap.mock import MockSap
from app.so_import import parse_size, parse_so_text, read_document
from tests.test_web import ok

SAMPLES = os.path.join(os.path.dirname(__file__), "samples")


def _pdf(name):
    return os.path.join(SAMPLES, name)


def test_parse_size():
    a = parse_size("HR PLATE 16X1500XCTLXE350 / X12000")
    assert (a["thick"], a["width"], a["length"], a["grade"], a["ctl"], a["cuttable"]) == (16, 1500, 12000, "E350", True, True)
    b = parse_size("HR PLATE 05X1500XCTLXE250 / 3000")
    assert b["length"] == 3000 and b["thick"] == 5
    c = parse_size("HR PLATE 5.8X1250X2500XE250 / Material No - R8011042")
    assert (c["thick"], c["length"], c["material_no"]) == (5.8, 2500, "R8011042")
    assert not parse_size("VIZAG MS ANGLE 50X50X6MM /")["cuttable"]
    assert not parse_size("HR PLATE 05X1500XCTLXE250 /")["cuttable"]   # CTL without a length


@pytest.mark.parametrize("name,num,lines,tons,bill,po", [
    ("SO_28530.pdf", 28530, 1, 5.976, "ASHOK LEYLAND LIMITED", "6080026682"),
    ("SO_28531.pdf", 28531, 1, 2.296, "ASHOK LEYLAND LIMITED", "6080026683"),
    ("SO_28529.pdf", 28529, 1, 2.355, "ASHOK LEYLAND LIMITED", "6080026681"),
    ("SO_28522.pdf", 28522, 8, 29.08, "BHARKATH STEEL CORPORATION", "57"),
    ("SO_28505.pdf", 28505, 5, 55.27, "G D ENGINEERS AND CONTRACTORS PRIVATE LIMITED", "GD/BS/2627/10(R)"),
])
def test_read_samples(name, num, lines, tons, bill, po):
    so, how = read_document(open(_pdf(name), "rb").read(), name)
    assert how == "text" and so["so_num"] == num and len(so["lines"]) == lines
    assert abs(so["total_qty"] - tons) < 0.001 and so["bill_to"] == bill and so["po_no"] == po
    assert sum(ln["pcs"] for ln in so["lines"]) > 0


def test_not_a_sales_order():
    from app.so_import import SoReadError
    with pytest.raises(SoReadError):
        parse_so_text("Some other document")


@pytest.fixture(scope="module")
def c():
    set_sap(MockSap())
    with TestClient(app) as client:
        client.post("/login", data={"username": "admin", "password": "admin123"})
        yield client


def _upload(c, *names, again=False):
    files = [("files", (n, open(_pdf(n), "rb").read(), "application/pdf")) for n in names]
    return c.post("/wo/from-so", files=files, data={"again": "on"} if again else {})


def test_upload_creates_drafts(c):
    r = ok(_upload(c, "SO_28530.pdf", "SO_28505.pdf", again=True), "SO/MA/028530/26-27", "ASHOK LEYLAND LIMITED",
           "JW-012340", "Prepare", "Ready for production", "VIZAG MS ANGLE")
    wos = re.findall(r'href="/wo/(\d+)/edit"', r.text)
    assert len(wos) == 1 + 4   # 28505: 16x1500 shared over two coils, 20x1500, 20x2000
    assert "shared over several drafts" in r.text
    v = ok(c.get(f"/wo/{wos[0]}"), "Ready for production", "HR PLATE 5.8X1250X2500XE250", "From SO/MA/028530/26-27",
           "R8011042", "SO_28530.pdf")
    assert "Make to Order" in v.text
    # the 16x1500 group holds both 16 mm lines and picked a 16x1500 E350 coil
    # 16x1500 needs two coils: smaller coil first (JW-012361, 24.3 t), then the bigger one; both 16 mm lines covered
    g16 = c.get(f"/wo/{wos[1]}").text
    g16b = c.get(f"/wo/{wos[2]}").text
    assert "JW-012361" in g16 and "JW-012362" in g16b
    assert "HR PLATE 16X1500XCTLXE350" in g16 and "HR PLATE 16X1500X6300XE350" in g16 + g16b
    # 20x2000 has no coil in stock
    assert "No 20 x 2000 E350 coil in stock" in r.text
    # second upload of the same SO makes nothing new
    ok(_upload(c, "SO_28530.pdf"), "already has work orders")
    assert 'href="/wo/' in _upload(c, "SO_28530.pdf", again=True).text


def test_draft_saves_releases_and_prints(c):
    r = _upload(c, "SO_28531.pdf", again=True)
    wid = re.findall(r'href="/wo/(\d+)/edit"', r.text)[0]
    ok(c.get(f"/wo/{wid}/edit"), "JW-012344", "HR PLATE 7.8X1250X2500XE250")
    ok(c.get(f"/wo/{wid}/card"), "JOB CARD", "JW-012344", "SO/MA/028531/26-27")
    # still Ready for production: cannot be released, and not in the work order list
    ok(c.post(f"/wo/{wid}/release", follow_redirects=True), "Generate program first")
    assert f'href="/wo/{wid}"' not in c.get("/wo").text
    ok(c.get("/ready"), "Ready for production", "RFP-", "Prepare")
    from tests.conftest import wo_form_data
    r = c.post("/wo/save", data=wo_form_data(int(wid), action="generate"), follow_redirects=True)
    ok(r, "is now work order WO-", "Planning")
    ok(c.post(f"/wo/{wid}/release", follow_redirects=True), "Released")


def test_bad_file(c):
    r = c.post("/wo/from-so", files=[("files", ("x.pdf", b"%PDF-1.4 not really", "application/pdf"))])
    ok(r, "x.pdf")
    assert "Could not" in r.text or "no readable text" in r.text


def test_coil_order_fifo_then_small():
    from app.calc import coil_order
    rows = [{"batch": "A", "on_hand": 20.0, "in_date": "2026-11-01"}, {"batch": "B", "on_hand": 5.0, "in_date": "2026-12-10"},
            {"batch": "C", "on_hand": 5.0, "in_date": "2026-10-05"}, {"batch": "D", "on_hand": 12.0, "in_date": ""}]
    assert [r["batch"] for r in coil_order(rows)] == ["C", "A", "B", "D"]   # oldest first; no date last
    same_day = [{"batch": "X", "on_hand": 9.0, "in_date": "2026-12-03"}, {"batch": "Y", "on_hand": 4.0, "in_date": "2026-12-03"}]
    assert [r["batch"] for r in coil_order(same_day)] == ["Y", "X"]          # same day: small first


def test_batch_search_is_oldest_first(c):
    rows = c.get("/api/batches", params={"whs": "38"}).json()
    dates = [r["in_date"] for r in rows]
    assert dates == sorted(dates) and all(dates)


def test_fifo_check(c):
    j = c.get("/api/fifo-check", params={"item": "HR000000000136", "batch": "JW-012317", "whs": "38"}).json()
    assert j["first"]["batch"] == "JW-012301" and j["rank"] == 2      # JW-012301 came in earlier
    assert c.get("/api/fifo-check", params={"item": "HR000000000136", "batch": "JW-012301", "whs": "38"}).json()["first"] is None
