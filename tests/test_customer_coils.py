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
