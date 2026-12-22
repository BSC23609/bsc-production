"""Click-through of every screen over HTTP, against the mock SAP."""
import re

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.sap import get_sap, set_sap
from app.sap.mock import MockSap


@pytest.fixture(scope="module")
def c():
    set_sap(MockSap())
    with TestClient(app) as client:
        r = client.post("/login", data={"username": "admin", "password": "admin123"}, follow_redirects=True)
        assert r.status_code == 200 and "Dashboard" in r.text
        yield client


def ok(r, *needles):
    assert r.status_code == 200, r.text[:2000]
    for n in needles:
        assert n in r.text, f"{n!r} not in page"
    return r


def test_login_required():
    with TestClient(app) as anon:
        r = anon.get("/wo", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/login"
        assert anon.get("/api/batches").status_code == 401


def test_masters_and_bom(c):
    ok(c.get("/masters/process-types"), "CTL + Fold Back", "Slitting + NCTL")
    r = c.post("/masters/machines", data={"code": "ctl1", "name": "CTL Line 1", "machine_type": "CTL",
                                         "cycle_uom": "Minutes", "active": "on"}, follow_redirects=True)
    ok(r, "CTL1", "Saved")
    ok(c.post("/masters/operators", data={"code": "OP1", "name": "Yuvaraj", "active": "on"}, follow_redirects=True), "Yuvaraj")
    ok(c.post("/masters/stop-reasons", data={"code": "BLD", "name": "Blade change", "active": "on"},
              follow_redirects=True), "Blade change")
    ok(c.post("/masters/rates", data={"card_code": "BSC00418", "card_name": "WHEELS INDIA", "rate": "850",
                                      "uom": "Per Ton", "active": "on"}, follow_redirects=True), "850")
    dup = c.post("/masters/machines", data={"code": "CTL1", "name": "dup"}, follow_redirects=True)
    ok(dup, "already exists")
    for k in ("machines", "operators", "stop-reasons", "rates", "resources"):
        ok(c.get(f"/masters/{k}"))
    ok(c.get("/bom/new"), "Output items")
    r = c.post("/bom/save", data={"name": "10x1250 plates", "input_item": "HR000000000136", "input_item_name": "coil",
                                  "grade": "E250", "thick": "10", "width": "1250", "to_whs": "11",
                                  "out[0][item_code]": "HRC000000000029", "out[0][length]": "2500",
                                  "out[1][item_code]": "HRC000000000031", "out[1][length]": "6300"},
               follow_redirects=True)
    ok(r, "BOM-", "10x1250 plates")


def test_api_lookups(c):
    b = c.get("/api/batches", params={"q": "JW-0123", "whs": "38"}).json()
    assert any(x["batch"] == "JW-012301" for x in b)
    assert c.get("/api/bins", params={"whs": "11"}).json()
    assert c.get("/api/items", params={"q": "PLATE"}).json()
    assert c.get("/api/so-lines").json()
    assert c.get("/api/weight", params={"thick": 10, "width": 1250, "length": 2500, "pcs": 24}).json()["total"] == 5.925


def _create_wo(c, batch="JW-012301"):
    sap = get_sap()
    b = sap.batch("HR000000000136", batch, "38")
    bins = sap.batch_bins(b["abs_entry"], "38")
    bin11 = sap.bins("11")[0]
    data = {"wo_type": "MTS", "input_item": b["item_code"], "input_item_name": b["item_name"], "input_batch": batch,
            "input_batch_abs": b["abs_entry"], "input_whs": "38", "input_bin_abs": bins[0]["abs"],
            "input_bin_code": bins[0]["code"], "coil_no": b["coil_no"], "tc_no": b["tc_no"], "grade": "E250",
            "thick": "10", "width": "1250", "planned_qty": b["on_hand"], "priority": "1",
            "stage[0][on]": "on", "stage[0][process_type_id]": "2", "stage[0][priority]": "1",
            "out[0][item_code]": "HRC000000000029", "out[0][thick]": "10", "out[0][width]": "1250",
            "out[0][length]": "2500", "out[0][planned_pcs]": "24", "out[0][out_whs]": "11",
            "out[0][out_bin_abs]": bin11["abs"], "out[0][out_bin_code]": bin11["code"],
            "out[1][item_code]": "HRC000000000031", "out[1][thick]": "10", "out[1][width]": "1250",
            "out[1][length]": "6300", "out[1][planned_pcs]": "16", "out[1][out_whs]": "11",
            "out[1][out_bin_abs]": bin11["abs"], "out[1][out_bin_code]": bin11["code"]}
    r = c.post("/wo/save", data=data, follow_redirects=True)
    ok(r, "Planning", "5.925")
    return int(re.search(r'action="/wo/(\d+)/release"', r.text).group(1))


def test_full_flow(c):
    ok(c.get("/wo/new"), "Input coil")
    wid = _create_wo(c)
    ok(c.post(f"/wo/{wid}/release", follow_redirects=True), "released", "Enter production")
    ok(c.get(f"/issue/new?wo={wid}"), "Material issue")
    ok(c.post("/issue/save", data={"wo_id": wid, "to_whs": "38", "qty": "25.412"}, follow_redirects=True), "reserved")
    r = c.post(f"/wip/new?wo={wid}", follow_redirects=True)
    ok(r, "What will post to SAP", "Post to SAP")
    wip_id = int(re.search(r'action="/wip/(\d+)/save"', r.text).group(1))
    bin11 = get_sap().bins("11")[0]["abs"]
    form = {"wip_date": "2026-12-11", "shift": "A", "process_start": "09:10", "process_end": "11:40",
            "out[0][kind]": "good", "out[0][item_code]": "HRC000000000029", "out[0][thick]": "10",
            "out[0][width]": "1250", "out[0][length]": "2500", "out[0][pcs]": "24", "out[0][qty]": "",
            "out[0][out_whs]": "11", "out[0][out_bin_abs]": bin11,
            "out[1][kind]": "scrap", "out[1][item_code]": "OTH000000000218", "out[1][qty]": "0.054",
            "out[1][out_whs]": "11", "out[1][out_bin_abs]": bin11}
    ok(c.post(f"/wip/{wip_id}/save", data={**form, "action": "save"}, follow_redirects=True), "Draft saved", "5.979")
    r = c.post(f"/wip/{wip_id}/save", data={**form, "action": "post"}, follow_redirects=True)
    ok(r, "posted to SAP", "Goods Issue", "JW-012301-A", "JW-012301-B", "62,950.00")
    ok(c.get(f"/wo/{wid}"), "In Production", "Next stage: JW-012301-A")
    ok(c.get("/wip"), "Posted")
    # quality
    ok(c.get("/quality"), "Inspect")
    r = c.post(f"/quality/new?wip={wip_id}", follow_redirects=True)
    ok(r, "Produced pcs")
    qid = int(re.search(r'action="/quality/(\d+)/save"', r.text).group(1))
    line_id = re.search(r'name="ln\[0\]\[id\]" value="(\d+)"', r.text).group(1)
    r = c.post(f"/quality/{qid}/save", data={"ln[0][id]": line_id, "ln[0][actual_pcs]": "24",
                                            "ln[0][defective_pcs]": "1", "action": "post"}, follow_redirects=True)
    ok(r, "posted to SAP", "JW-012301-A1")
    # next stage form prefilled from the SFG batch
    ok(c.get("/wo/new?from_batch=JW-012301-A&item=HRC000000000029&whs=11&root=%d" % wid), "JW-012301-A")
    # cancel is refused after QC moved part of the batch out
    ok(c.post(f"/wip/{wip_id}/cancel", follow_redirects=True), "cannot be reversed")
    ok(c.get("/postings"), "Posted")
    ok(c.get("/dashboard") if False else c.get("/"), "Latest WIP entries")


def test_failed_then_retry_from_log(c):
    wid = _create_wo(c, "JW-012317")
    c.post(f"/wo/{wid}/release")
    r = c.post(f"/wip/new?wo={wid}", follow_redirects=True)
    wip_id = int(re.search(r'action="/wip/(\d+)/save"', r.text).group(1))
    bin11 = get_sap().bins("11")[0]["abs"]
    form = {"out[0][kind]": "good", "out[0][item_code]": "HRC000000000029", "out[0][thick]": "10",
            "out[0][width]": "1250", "out[0][length]": "2500", "out[0][pcs]": "10", "out[0][out_whs]": "11",
            "out[0][out_bin_abs]": bin11, "action": "post"}
    get_sap().uncertain_next = True
    ok(c.post(f"/wip/{wip_id}/save", data=form, follow_redirects=True), "did not confirm")
    r = ok(c.get("/postings?status=Uncertain"), "Uncertain")
    pid = int(re.search(r'href="/postings/(\d+)"', r.text).group(1))
    ok(c.get(f"/postings/{pid}"), "Sent to SAP", "InventoryGenExits" if False else "DocumentLines")
    ok(c.post(f"/postings/{pid}/retry", follow_redirects=True), "Posted to SAP")
    n = len([d for d in get_sap().docs if d["payload"]["Comments"].endswith("-WIP-%d]" % wip_id)])
    assert n == 2  # one GI + one GR, never doubled


def test_adjust_and_admin_pages(c):
    ok(c.get("/adjust/new"), "Weighment weight")
    b = get_sap().batch("HRC000000000031", "JW-011997-C", "11")
    bins = get_sap().batch_bins(b["abs_entry"], "11")
    r = c.post("/adjust/save", data={"item_code": "HRC000000000031", "batch": "JW-011997-C", "whs": "11",
                                     "bin_abs": bins[0]["abs"], "actual_qty": "8.851", "reason": "weighment"},
               follow_redirects=True)
    ok(r, "GR 0.3", "Posted")
    ok(c.get("/users"), "admin")
    ok(c.post("/users", data={"username": "ravi", "name": "Ravi", "role": "production", "password": "secret123",
                              "active": "on"}, follow_redirects=True), "ravi")
    ok(c.get("/system?test=1"), "Connection check", "Demo mode")
    ok(c.get("/password"), "Change my password")


def test_role_limits():
    with TestClient(app) as u:
        u.post("/login", data={"username": "ravi", "password": "secret123"})
        assert u.get("/wip").status_code == 200
        assert u.get("/wo/new").status_code == 403
        assert u.get("/users").status_code == 403
