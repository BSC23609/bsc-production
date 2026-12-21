"""End-to-end production flow against the mock SAP."""
import pytest

from app import services
from app.db import next_no
from app.models import MaterialIssue, SapPosting, WeightAdjustment, WoOutput, WorkOrder
from sqlalchemy import select


def make_wo(db, sap, wo_type="MTS", batch="JW-012301", whs="38", **kw):
    b = sap.batch("HR000000000136" if batch.startswith("JW-0123") else kw.pop("item"), batch, whs)
    bins = sap.batch_bins(b["abs_entry"], whs)
    wo = WorkOrder(doc_no=next_no(db, "WO"), wo_type=wo_type, input_item=b["item_code"], input_item_name=b["item_name"],
                   input_batch=batch, input_batch_abs=b["abs_entry"], input_whs=whs,
                   input_bin_abs=bins[0]["abs"] if bins else 0, input_bin_code=bins[0]["code"] if bins else "",
                   coil_no=b["coil_no"], heat_no=b["heat_no"], tc_no=b["tc_no"], grade=b["grade"], thick=b["thick"],
                   width=b["width"], planned_qty=b["on_hand"], **kw)
    bin11 = sap.bins("11")[0]
    wo.outputs.append(WoOutput(line_no=1, item_code="HRC000000000029", item_name="HR PLATE 10X1250X2500XE250",
                               grade="E250", thick=10, width=1250, length=2500, planned_pcs=24, out_whs="11",
                               out_bin_abs=bin11["abs"], out_bin_code=bin11["code"]))
    wo.outputs.append(WoOutput(line_no=2, item_code="HRC000000000031", item_name="HR PLATE 10X1250X6300XE250",
                               grade="E250", thick=10, width=1250, length=6300, planned_pcs=16, out_whs="11",
                               out_bin_abs=bin11["abs"], out_bin_code=bin11["code"]))
    db.add(wo)
    db.flush()
    services.release_wo(db, sap, wo, "t")
    return wo


def rows_for(wo, scrap=0.0):
    rows = [{"wo_output_id": o.id, "kind": "good", "item_code": o.item_code, "item_name": o.item_name, "grade": o.grade,
             "thick": o.thick, "width": o.width, "length": o.length, "pcs": o.planned_pcs, "qty": "",
             "out_whs": o.out_whs, "out_bin_abs": o.out_bin_abs} for o in wo.outputs]
    if scrap:
        rows.append({"kind": "scrap", "item_code": "OTH000000000218", "qty": scrap, "out_whs": "11",
                     "out_bin_abs": wo.outputs[0].out_bin_abs})
    return rows


def test_wip_posts_gi_and_gr_together_at_batch_price(db, sap):
    wo = make_wo(db, sap)
    wip = services.new_wip_for(db, wo, "t")
    services.set_wip_outputs(wip, rows_for(wo, scrap=0.054))
    db.flush()
    res = services.post_wip(db, sap, wip, "t")
    assert res["ok"], res
    assert len(sap.calls) == 1 and [k for k, _ in sap.calls[0]] == ["gi", "gr"]  # ONE changeset
    gi, gr = sap.calls[0][0][1], sap.calls[0][1][1]
    # GI qty = sum of GR qty, and every GR line at the batch price
    gi_qty = sum(l["Quantity"] for l in gi["DocumentLines"])
    gr_qty = sum(l["Quantity"] for l in gr["DocumentLines"])
    assert round(gi_qty, 3) == round(gr_qty, 3) == round(5.925 + 9.954 + 0.054, 3)
    assert {l["UnitPrice"] for l in gr["DocumentLines"]} == {62950.0}
    assert [l["BatchNumbers"][0]["BatchNumber"] for l in gr["DocumentLines"]] == \
        ["JW-012301-A", "JW-012301-B", "JW-012301-C"]
    assert gi["DocumentLines"][0]["DocumentLinesBinAllocations"][0]["BinAbsEntry"] == wo.input_bin_abs
    assert "-WIP-" in gi["Comments"] and gi["Comments"].count("[PRD") == 1 and len(gi["Ref2"]) <= 11
    assert all(l["AccountCode"] == "10040039" for l in gi["DocumentLines"] + gr["DocumentLines"])
    # stock moved, batch fields written, WO updated
    assert sap.batch("HR000000000136", "JW-012301", "38")["on_hand"] == round(25.412 - gi_qty, 3)
    assert sap.batch_fields[("HRC000000000029", "JW-012301-A")]["U_Mothercoil"] == "JW-012301"
    assert sap.batch_fields[("HRC000000000029", "JW-012301-A")]["U_TestCertifiedNO"] == "TC/SAIL/88213"
    assert wip.status == "Posted" and wip.gi_num and wip.gr_num and wip.batch_fields_ok
    assert wo.status == "In Production" and wo.good_qty == round(5.925 + 9.954, 3) and wo.scrap_qty == 0.054


def test_fully_used_coil_books_balance_as_endcut(db, sap):
    wo = make_wo(db, sap, batch="JW-012317")
    wip = services.new_wip_for(db, wo, "t")
    services.set_wip_outputs(wip, rows_for(wo))
    wip.fully_used = True
    db.flush()
    assert services.post_wip(db, sap, wip, "t")["ok"]
    end = [o for o in wip.outputs if o.kind == "endcut"]
    assert len(end) == 1 and end[0].qty == round(24.876 - 5.925 - 9.954, 3)
    assert sap.batch("HR000000000136", "JW-012317", "38")["on_hand"] == 0


def test_cannot_post_more_than_stock(db, sap):
    wo = make_wo(db, sap, batch="JW-012301")
    wip = services.new_wip_for(db, wo, "t")
    services.set_wip_outputs(wip, [{"kind": "good", "item_code": "HRC000000000029", "qty": 99, "out_whs": "11",
                                    "out_bin_abs": wo.outputs[0].out_bin_abs}])
    with pytest.raises(services.BizError, match="more than the batch balance"):
        services.post_wip(db, sap, wip, "t")
    assert sap.calls == []


def test_bin_required_for_bin_warehouse(db, sap):
    wo = make_wo(db, sap)
    wip = services.new_wip_for(db, wo, "t")
    services.set_wip_outputs(wip, [{"kind": "good", "item_code": "HRC000000000029", "qty": 1, "out_whs": "11"}])
    with pytest.raises(services.BizError, match="pick a bin"):
        services.post_wip(db, sap, wip, "t")


def test_sap_rejection_marks_failed_and_retry_posts(db, sap):
    wo = make_wo(db, sap)
    wip = services.new_wip_for(db, wo, "t")
    services.set_wip_outputs(wip, rows_for(wo))
    db.flush()
    sap.fail_next = "Period is locked"
    res = services.post_wip(db, sap, wip, "t")
    assert not res["ok"] and wip.status == "Failed" and "Period is locked" in wip.error
    assert sap.batch("HR000000000136", "JW-012301", "38")["on_hand"] == 25.412  # nothing moved
    wip.status = "Draft"
    assert services.post_wip(db, sap, wip, "t")["ok"]
    assert len(sap.docs) == 2


def test_timeout_never_double_posts(db, sap):
    wo = make_wo(db, sap)
    wip = services.new_wip_for(db, wo, "t")
    services.set_wip_outputs(wip, rows_for(wo))
    db.flush()
    sap.uncertain_next = True          # SAP posts, but the reply is lost
    res = services.post_wip(db, sap, wip, "t")
    assert not res["ok"] and res["uncertain"] and wip.status == "Uncertain"
    assert len(sap.docs) == 2
    res = services.post_wip(db, sap, wip, "t")  # retry finds the documents instead of posting again
    assert res["ok"] and wip.status == "Posted"
    assert len(sap.docs) == 2 and len(sap.calls) == 1
    rec = db.execute(select(SapPosting).where(SapPosting.doc_id == wip.id, SapPosting.doc_type == "WIP")).scalar_one()
    assert rec.status == "Posted" and rec.attempts == 2


def test_cancel_wip_reverses_at_same_price(db, sap):
    wo = make_wo(db, sap)
    wip = services.new_wip_for(db, wo, "t")
    services.set_wip_outputs(wip, rows_for(wo))
    db.flush()
    services.post_wip(db, sap, wip, "t")
    res = services.cancel_wip(db, sap, wip, "t")
    assert res["ok"] and wip.status == "Cancelled"
    gi, gr = sap.calls[-1][0][1], sap.calls[-1][1][1]
    assert gr["DocumentLines"][0]["UnitPrice"] == 62950.0
    assert sap.batch("HR000000000136", "JW-012301", "38")["on_hand"] == 25.412
    assert wo.completed_qty == 0 and wo.good_qty == 0


def test_cancel_refused_after_output_moved(db, sap):
    wo = make_wo(db, sap)
    wip = services.new_wip_for(db, wo, "t")
    services.set_wip_outputs(wip, rows_for(wo))
    db.flush()
    services.post_wip(db, sap, wip, "t")
    out = wip.outputs[0]
    sap._take(out.item_code, out.batch_no, out.out_whs, 1.0, None)  # part delivered
    with pytest.raises(services.BizError, match="cannot be reversed"):
        services.cancel_wip(db, sap, wip, "t")


def test_second_stage_sfg_to_fg_partial(db, sap):
    wo = make_wo(db, sap)
    wip = services.new_wip_for(db, wo, "t")
    services.set_wip_outputs(wip, rows_for(wo))
    db.flush()
    services.post_wip(db, sap, wip, "t")
    sfg = wip.outputs[1]  # 6300 plates, 9.954 t
    b = sap.batch(sfg.item_code, sfg.batch_no, "11")
    wo2 = WorkOrder(doc_no=next_no(db, "WO"), wo_type="MTO", input_item=sfg.item_code, input_batch=sfg.batch_no,
                    input_batch_abs=b["abs_entry"], input_whs="11", input_bin_abs=sfg.out_bin_abs, coil_no=b["coil_no"],
                    root_wo_id=wo.id, so_entry=36313, so_num=1036313, so_line=7, card_code="BSC00211",
                    card_name="SRI MURUGAN ENGINEERING WORKS", grade="E250", thick=10, width=1250)
    wo2.outputs.append(WoOutput(line_no=1, item_code="HRC000000000029", thick=10, width=1250, length=2500,
                                out_whs="11", out_bin_abs=sfg.out_bin_abs))
    db.add(wo2)
    db.flush()
    services.release_wo(db, sap, wo2, "t")
    w2 = services.new_wip_for(db, wo2, "t")
    services.set_wip_outputs(w2, [{"kind": "good", "item_code": "HRC000000000029", "thick": 10, "width": 1250,
                                   "length": 2500, "pcs": 8, "out_whs": "11", "out_bin_abs": sfg.out_bin_abs}])
    db.flush()
    assert services.post_wip(db, sap, w2, "t")["ok"]
    assert w2.outputs[0].batch_no == f"{sfg.batch_no}1"
    left = sap.batch(sfg.item_code, sfg.batch_no, "11")["on_hand"]
    assert left == round(9.954 - 1.975, 3)  # 8 x 2500 plates = 1.975 t; rest stays SFG
    assert sap.batch_fields[("HRC000000000029", w2.outputs[0].batch_no)]["U_CustCode"] == "BSC00211"


def test_issue_transfer_moves_location(db, sap):
    wo = make_wo(db, sap, wo_type="SUB", card_code="BSV00731", card_name="ANNAI")
    iss = MaterialIssue(doc_no=next_no(db, "ISS"), wo_id=wo.id, wo=wo, item_code=wo.input_item, batch=wo.input_batch,
                        from_whs="38", from_bin_abs=wo.input_bin_abs, to_whs="52", qty=25.412)
    db.add(iss)
    db.flush()
    res = services.post_issue(db, sap, iss, "t")
    assert res["ok"] and iss.status == "Posted" and wo.input_whs == "52" and wo.input_bin_abs == 0
    ln = sap.calls[-1][0][1]["StockTransferLines"][0]
    assert ln["StockTransferLinesBinAllocations"][0]["BinActionType"] == "batFromWarehouse"
    assert sap.batch("HR000000000136", "JW-012301", "52")["on_hand"] == 25.412


def test_issue_same_place_is_reservation_only(db, sap):
    wo = make_wo(db, sap)
    iss = MaterialIssue(doc_no=next_no(db, "ISS"), wo_id=wo.id, wo=wo, item_code=wo.input_item, batch=wo.input_batch,
                        from_whs="38", from_bin_abs=wo.input_bin_abs, to_whs="38", to_bin_abs=wo.input_bin_abs, qty=5)
    db.add(iss)
    db.flush()
    services.post_issue(db, sap, iss, "t")
    assert iss.status == "Reserved" and sap.calls == []


def test_quality_rejection_moves_to_defective_batch(db, sap):
    wo = make_wo(db, sap)
    wip = services.new_wip_for(db, wo, "t")
    services.set_wip_outputs(wip, rows_for(wo))
    db.flush()
    services.post_wip(db, sap, wip, "t")
    q = services.new_quality(db, wip, "t")
    db.flush()
    ln = q.lines[0]  # 24 pcs, 5.925 t
    services.set_quality_lines(q, {str(ln.id): {"actual_pcs": 24, "defective_pcs": 2, "scrap_pcs": 0}})
    assert ln.good_pcs == 22 and ln.defective_qty == round(5.925 / 24 * 2, 3)
    res = services.post_quality(db, sap, q, "t")
    assert res["ok"] and q.status == "Posted"
    gi, gr = sap.calls[-1][0][1], sap.calls[-1][1][1]
    assert gi["DocumentLines"][0]["BatchNumbers"][0]["BatchNumber"] == "JW-012301-A"
    assert gr["DocumentLines"][0]["ItemCode"] == "ENDCUT"
    assert gr["DocumentLines"][0]["BatchNumbers"][0]["BatchNumber"] == "JW-012301-A1"
    assert gr["DocumentLines"][0]["UnitPrice"] == 62950.0
    assert wo.rejected_qty == ln.defective_qty


def test_weight_adjustment(db, sap):
    b = sap.batch("HRC000000000031", "JW-011997-C", "11")
    bins = sap.batch_bins(b["abs_entry"], "11")
    adj = WeightAdjustment(doc_no=next_no(db, "ADJ"), item_code="HRC000000000031", batch="JW-011997-C", whs="11",
                           bin_abs=bins[0]["abs"], actual_qty=8.851)
    db.add(adj)
    db.flush()
    res = services.post_adjustment(db, sap, adj, "t")
    assert res["ok"] and adj.direction == "GR" and adj.diff == 0.3 and adj.price == 62950.0
    assert sap.batch("HRC000000000031", "JW-011997-C", "11")["on_hand"] == 8.851
    adj2 = WeightAdjustment(doc_no=next_no(db, "ADJ"), item_code="HRC000000000031", batch="JW-011997-C", whs="11",
                            bin_abs=bins[0]["abs"], actual_qty=8.551)
    db.add(adj2)
    db.flush()
    assert services.post_adjustment(db, sap, adj2, "t")["ok"] and adj2.direction == "GI"


def test_job_work_zero_price_and_customer(db, sap):
    b = sap.batch("JW000000000262", "WI-004412", "45")
    bins = sap.batch_bins(b["abs_entry"], "45")
    wo = WorkOrder(doc_no=next_no(db, "WO"), wo_type="JOB", input_item=b["item_code"], input_batch="WI-004412",
                   input_batch_abs=b["abs_entry"], input_whs="45", input_bin_abs=bins[0]["abs"], card_code="BSC00418",
                   card_name="WHEELS INDIA LIMITED", grade="S355", thick=12.1, width=1250)
    fg = sap.bins("45")[1]
    wo.outputs.append(WoOutput(line_no=1, item_code="RDU000000000268", thick=12.1, width=105, length=2486,
                               out_whs="45", out_bin_abs=fg["abs"]))
    db.add(wo)
    db.flush()
    services.release_wo(db, sap, wo, "t")
    wip = services.new_wip_for(db, wo, "t")
    services.set_wip_outputs(wip, [{"kind": "good", "item_code": "RDU000000000268", "qty": 7.55, "pcs": 300,
                                    "out_whs": "45", "out_bin_abs": fg["abs"]}])
    db.flush()
    assert services.post_wip(db, sap, wip, "t")["ok"]
    gi, gr = sap.calls[-1][0][1], sap.calls[-1][1][1]
    assert gr["DocumentLines"][0]["UnitPrice"] == 0.0 and gi["U_VSPWRKFLG"] == "Y"
    assert gr["U_CustCode"] == "BSC00418"
