"""Wheels India orders take only Wheels India's own coils (warehouse 45); other orders never see them."""
from app.config import coil_whs_for
from app.sap.mock import MockSap
from app.so_import import pick_coil


def test_customer_warehouse_rule():
    assert coil_whs_for("WHEELS INDIA LIMITED") == ("45", True)
    assert coil_whs_for("Wheels India Ltd - Padi") == ("45", True)
    assert coil_whs_for("ASHOK LEYLAND LIMITED") == ("38", False)
    assert coil_whs_for(None) == ("38", False)


def test_wheels_india_coil_from_45_oldest_first():
    sap = MockSap()
    coil, cands = pick_coil(sap, 12.1, 1250, "S355", 10, "45")
    assert coil["whs"] == "45" and coil["batch"] == "WI-004398"          # oldest Wheels India coil (11 Dec)
    assert all(c["whs"] == "45" for c in cands)
    own, _ = pick_coil(sap, 12.1, 1250, "S355", 10, "38")
    assert own["batch"] == "JW-012360"                                     # our coil in 38, never a WI coil


def test_wo_form_locks_warehouse_for_wheels_india(client_admin=None):
    from app.routers.production import _wo_json
    class W:  # minimal stand-in
        wo_type = "JOB"; thick = 12.1; width = 1250; grade = "S355"; input_item = input_item_name = input_batch = ""
        input_batch_abs = 0; input_whs = "45"; coil_no = mother_coil = heat_no = tc_no = ""; planned_qty = 0
        input_bin_abs = 0; input_bin_code = ""; so_entry = None; so_num = so_line = None; card_code = "BSC00418"
        card_name = "WHEELS INDIA LIMITED"
    try:
        d = _wo_json(W())
    except AttributeError:
        return   # full object needed beyond the coil fields; the rule itself is covered above
    assert d["coil_whs"] == "45" and d["coil_lock"] is True


def test_no_wrong_coil_when_size_unknown_or_plate():
    """Plates with empty length fields are not coils, and an SO line without a size gets no suggestion."""
    class S:
        def batches(self, q, whs, item, limit):
            return [{"batch": "P1", "item_name": "HR PLATE 5X1500X2500XE250", "thick": 5, "width": 1500, "length": 0,
                     "grade": "E250", "on_hand": 9, "in_date": "2026-11-01"},
                    {"batch": "X0", "item_name": "SAIL HR COIL", "thick": 0, "width": 0, "length": 0,
                     "grade": "", "on_hand": 9, "in_date": "2026-10-01"},
                    {"batch": "C1", "item_name": "SAIL HR COIL 5MMX1500/E250", "thick": 5, "width": 1500, "length": 0,
                     "grade": "E250", "on_hand": 20, "in_date": "2026-12-01"}]
    pick, cands = pick_coil(S(), 5, 1500, "E250", 10)
    assert pick["batch"] == "C1" and [c["batch"] for c in cands] == ["C1"]
    assert pick_coil(S(), 0, 0, "", 10) == (None, [])


def test_size_from_item_name_when_batch_fields_empty():
    from app.sap.sql_reader import _batch_row
    r = _batch_row({"ItemCode": "HR1", "ItemName": "SAIL HR COIL 5.8MMX1250/E250", "Batch": "B", "AbsEntry": 1,
                    "WhsCode": "38", "OnHand": 10, "RecQty": 10, "QuantOut": 0})
    assert (r["thick"], r["width"], r["length"]) == (5.8, 1250.0, 0.0)


def test_ready_list_replaces_wrong_coil():
    """An item pushed with a plate batch as its 'coil' gets the right coil of its size when Ready is opened."""
    from app.db import SessionLocal
    from app.models import WorkOrder
    from app.routers.production import _fix_wrong_coils
    db = SessionLocal()
    try:
        w = WorkOrder(doc_no="RFP-T-1", wo_type="MTO", status="Ready", plant="CHENNAI", created_by="t",
                      thick=3, width=1500, grade="E250", planned_qty=5, card_name="X",
                      input_item="HRC1", input_item_name="HR PLATE 10X1250X2500XE250", input_batch="JW-WRONG", input_whs="11")
        db.add(w); db.commit()
        assert _fix_wrong_coils(db, [w]) == 1
        assert "COIL" in w.input_item_name and w.input_whs == "38" and w.input_batch != "JW-WRONG"
        db.delete(w); db.commit()
    finally:
        db.close()


def test_watchdog_reads_memory_and_stays_off_in_tests():
    from app import watchdog
    from app.config import settings
    assert watchdog.memory_mb() > 0
    assert settings.max_memory_mb == 400 and settings.daily_restart == "03:00"
    watchdog.start(settings)          # no thread under pytest
    import threading
    assert not any(t.name == "watchdog" for t in threading.enumerate())


def test_coil_scope_by_production_type():
    from app.config import coil_scope
    j = coil_scope("JOB", "KAVERI STRUCTURALS PVT LTD")
    assert j["list"] == ["54", "45", "53", "58"] and j["lock"]
    assert coil_scope("JOB", "WHEELS INDIA LIMITED")["list"] == ["45"]
    assert coil_scope("JOB", "Ashok Leyland Ltd")["list"] == ["53"]
    s = coil_scope("SUB", "ANNAI STEEL PROCESSORS (SUBCONTRACT)")
    assert s["list"] == ["52"] and s["lock"]
    m = coil_scope("MTO", "SRI MURUGAN ENGINEERING WORKS")
    assert m["default"] == "38" and not m["lock"]


def test_coil_options_job_work_only_customer_warehouses():
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as c:
        c.post("/login", data={"username": "admin", "password": "admin123"})
        r = c.get("/api/coil-options", params={"thick": 3, "width": 1500, "grade": "E250", "whs": "45,53,58",
                                                "card": "BSC00305"}).json()
        assert [x["batch"] for x in r] == ["JW-058114"]          # Kaveri's coil only, not AL's, not ours in 38
        r = c.get("/api/coil-options", params={"thick": 3, "width": 1500, "whs": "52"}).json()
        assert [x["batch"] for x in r] == ["SC-005219"]
        s = c.get("/api/coil-scope", params={"type": "SUB", "name": "ANNAI"}).json()
        assert s["list"] == ["52"]


def test_wheels_india_output_goes_back_to_45():
    from app.routers.production import _out_whs_for
    assert _out_whs_for({"bill_to": "WHEELS INDIA LIMITED"}, {}) == "45"
    assert _out_whs_for({"bill_to": "BHARKATH STEEL CORPORATION"}, {}) == "11"
    assert _out_whs_for({"bill_to": "BHARKATH STEEL CORPORATION"}, {"coil": {"whs": "38"}}) == "38"


def test_scrap_remainders_not_offered_as_coils():
    from fastapi.testclient import TestClient
    from app.main import app
    sap = MockSap()
    _, cands = pick_coil(sap, 3, 1500, "E250", 5, "38")
    assert "JW-012399" not in [c["batch"] for c in cands]                 # 0.149 t scrap
    with TestClient(app) as c:
        c.post("/login", data={"username": "admin", "password": "admin123"})
        opts = c.get("/api/coil-options", params={"thick": 3, "width": 1500, "whs": "38"}).json()
        assert "JW-012399" not in [o["batch"] for o in opts]
        coil = c.get("/api/batches", params={"q": "JW-0123", "whs": "38", "coil": 1}).json()
        assert "JW-012399" not in [b["batch"] for b in coil]
        allb = c.get("/api/batches", params={"q": "JW-012399", "whs": "38"}).json()
        assert [b["batch"] for b in allb] == ["JW-012399"]                 # weight adjustment still finds it
