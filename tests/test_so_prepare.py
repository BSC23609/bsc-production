"""Prepare a whole sales order item by item; Fold Back output is the coil item."""
import re

import pytest
from fastapi.testclient import TestClient

from app.db import SessionLocal
from app.main import app
from app.models import ProcessType, WorkOrder
from app.sap import set_sap
from app.sap.mock import MockSap
from tests.conftest import wo_form_data
from tests.test_web import ok


@pytest.fixture(scope="module")
def c():
    from tests.conftest import clean_production
    clean_production()
    set_sap(MockSap())
    with TestClient(app) as client:
        client.post("/login", data={"username": "admin", "password": "admin123"})
        yield client


def _pt(code):
    with SessionLocal() as s:
        return s.query(ProcessType).filter_by(code=code).one().id


def _ready(so):
    with SessionLocal() as s:
        return [w.id for w in s.query(WorkOrder).filter_by(so_num=so, status="Ready").order_by(WorkOrder.id)]


def test_one_prepare_per_so_and_next_item(c):
    c.post("/sales/push", data={"pick": ["28522:0", "28522:1", "28522:2"]})
    ids = _ready(28522)
    assert len(ids) == 3
    r = ok(c.get("/ready"), 'href="/ready/so/28522"', "Prepare for production")
    assert r.text.count("Prepare for production") == 1
    r = c.get("/ready/so/28522", follow_redirects=False)
    assert r.headers["location"] == f"/wo/{ids[0]}/edit"
    r = ok(c.get(f"/wo/{ids[0]}/edit"), "item 1 of 3", "3 still to prepare", "Save &amp; next item")
    # generate item 1 with CTL + Fold Back -> goes to item 2, which now has the same process type
    fb = _pt("CTLFB")
    d = wo_form_data(ids[0], process_type_id=fb, action="generate")
    d.update({"p2[0][from_line]": 1, "p2[0][item_code]": "HR000000000143", "p2[0][item_name]": "SAIL HR COIL 3MMX1500/E250",
              "p2[0][grade]": "E250", "p2[0][thick]": 3, "p2[0][width]": 1500, "p2[0][planned_qty]": 10.7,
              "p2[0][out_whs]": "11"})
    r = c.post("/wo/save", data=d, follow_redirects=False)
    assert r.headers["location"] == f"/wo/{ids[0]}/sheet?next={ids[1]}"     # cutting program, then next item
    with SessionLocal() as s:
        assert s.get(WorkOrder, ids[1]).process_type_id == fb
        kid = s.query(WorkOrder).filter_by(root_wo_id=ids[0]).one()
        assert kid.outputs[0].item_code == "HR000000000143" and not kid.outputs[0].length
    ok(c.get(f"/wo/{ids[1]}/edit"), "item 2 of 3", "2 still to prepare", "✓ WO-")
    # save & next keeps it Ready and opens item 3
    r = c.post("/wo/save", data=wo_form_data(ids[1], action="save", next="1"), follow_redirects=False)
    assert r.headers["location"] == f"/wo/{ids[2]}/edit"
    for i in (ids[2], ids[1]):
        r = c.post("/wo/save", data=wo_form_data(i, process_type_id=_pt("CTL"), action="generate"), follow_redirects=False)
    assert r.headers["location"] == f"/wo/{ids[1]}/sheet"                   # last item: no next
    assert _ready(28522) == []
    ok(c.get("/wo?q=28522"), "WO-")


def test_coil_item_for_fold_back(c):
    j = c.get("/api/coil-item", params={"thick": 5.8, "width": 1250, "grade": "E250"}).json()
    assert j["code"] == "HR000000000140" and "COIL" in j["name"]
    assert c.get("/api/coil-item", params={"thick": 99, "width": 1250}).json() == {}
