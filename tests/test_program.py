"""Generate program: process 2 work orders that take process 1's output automatically."""
import re

import pytest
from fastapi.testclient import TestClient

from app import services
from app.db import SessionLocal
from app.main import app
from app.models import ProcessType, WorkOrder
from app.sap import get_sap, set_sap
from app.sap.mock import MockSap
from tests.conftest import wo_form_data
from tests.test_web import ok


@pytest.fixture(scope="module")
def c():
    from tests.conftest import clean_production
    clean_production()
    set_sap(MockSap())
    from app.config import settings
    keep, settings.output_follows_input = settings.output_follows_input, False   # these flows post output to 11
    with TestClient(app) as client:
        client.post("/login", data={"username": "admin", "password": "admin123"})
        yield client
    settings.output_follows_input = keep


def _pt(code):
    s = SessionLocal()
    i = s.query(ProcessType).filter_by(code=code).one().id
    s.close()
    return i


def _push(c, pick):
    r = c.post("/sales/push", data={"pick": [pick]})
    ids = re.findall(r'href="/wo/(\d+)/edit"', r.text)
    assert ids, r.text[:500]
    return r, int(ids[0])


def _post_wip(wo_id, pcs):
    s = SessionLocal()
    wo = s.get(WorkOrder, wo_id)
    if wo.status == "Planning":
        b = get_sap().bins("11")[0]
        for o in wo.outputs:
            o.out_bin_abs, o.out_bin_code = o.out_bin_abs or b["abs"], o.out_bin_code or b["code"]
        s.commit()
        services.release_wo(s, get_sap(), wo, "admin")
        s.commit()
    w = services.new_wip_for(s, wo, "admin")
    rows = services.default_wip_rows(wo)
    rows[0]["pcs"] = pcs
    services.set_wip_outputs(w, rows)
    s.flush()
    res = services.post_wip(s, get_sap(), w, "admin")
    s.commit()
    wid = w.id
    s.close()
    return res, wid


def test_push_goes_to_ready_not_work_orders(c):
    r, wid = _push(c, "28530:0")
    ok(r, "Sent to production", "Ready for production", "RFP-")
    assert "Generate program" not in r.text                     # production does that, not sales
    ok(c.get("/ready"), "SO 28530", "RFP-", "Prepare")
    ok(c.get(f"/wo/{wid}/edit"), "Prepare RFP-", "Generate program", "Save preparation")
    assert f'href="/wo/{wid}"' not in c.get("/wo").text           # not a work order yet
    ok(c.get("/wo", params={"status": "Ready"}), "RFP-")


def test_single_step_generate_makes_work_order(c):
    _, wid = _push(c, "28531:0")
    r = c.post("/wo/save", data=wo_form_data(wid, process_type_id=_pt("CTL"), action="generate"), follow_redirects=True)
    ok(r, "is now work order WO-")
    s = SessionLocal()
    w = s.get(WorkOrder, wid)
    assert w.status == "Planning" and w.doc_no.startswith("WO-") and w.rfp_no.startswith("RFP-")
    assert s.query(WorkOrder).filter_by(root_wo_id=wid).count() == 0
    s.close()
    # a WO that is already planned, single step: the program button refuses
    ok(c.post(f"/wo/{wid}/program", data={"process_type_id": _pt("CTL")}, follow_redirects=True), "has only one step")


def test_prepare_with_process2_output_from_form(c):
    """CTL + Shearing / Blanking: process 2 output planned on the form (two blank sizes from P1 line 1)."""
    _, wid = _push(c, "28522:4")      # 12 x 1250 x 2500, 3 pcs
    ok(c.get(f"/wo/{wid}/edit"), "process 2", "Fill again from process 1")
    p2 = {"p2[0][from_line]": 1, "p2[0][item_code]": "HRC000000000208", "p2[0][grade]": "E250", "p2[0][thick]": 12,
          "p2[0][width]": 600, "p2[0][length]": 1200, "p2[0][planned_pcs]": 10, "p2[0][planned_qty]": 0.68,
          "p2[0][out_whs]": "11",
          "p2[1][from_line]": 1, "p2[1][item_code]": "HRC000000000208", "p2[1][grade]": "E250", "p2[1][thick]": 12,
          "p2[1][width]": 300, "p2[1][length]": 1250, "p2[1][planned_pcs]": 4, "p2[1][planned_qty]": 0.14,
          "p2[1][out_whs]": "11"}
    r = c.post("/wo/save", data=wo_form_data(wid, process_type_id=_pt("CTLSH"), action="generate", pcs_mode="manual",
                                             **p2), follow_redirects=True)
    ok(r, "is now work order WO-", "process 1: CTL", "Shearing / Blanking")
    ok(c.get(f"/wo/{wid}"), "Production program")
    s = SessionLocal()
    kid = s.query(WorkOrder).filter_by(root_wo_id=wid, stage_no=2).one()
    sizes = sorted((o.width, o.length, int(o.planned_pcs)) for o in kid.outputs)
    assert sizes == [(300, 1250, 4), (600, 1200, 10)] and kid.stage_name == "Shearing / Blanking"
    assert abs(kid.planned_qty - 0.82) < 0.001 and not kid.pcs_from_prev
    kid_id = kid.id
    s.close()
    # editing process 1 later keeps the link to process 2
    c.post("/wo/save", data=wo_form_data(wid, remarks="changed"))
    s = SessionLocal()
    w1 = s.get(WorkOrder, wid)
    assert s.get(WorkOrder, kid_id).from_output_id == w1.outputs[0].id
    s.close()
    res, _ = _post_wip(wid, 3)
    s = SessionLocal()
    assert s.get(WorkOrder, kid_id).input_batch.startswith("JW-012358-")
    assert sorted(int(o.planned_pcs) for o in s.get(WorkOrder, kid_id).outputs) == [4, 10]   # manual stays
    s.close()


def test_program_flow(c):
    _, w1 = _push(c, "28529:0")      # 4.8 x 1250 x 2500 E250, 20 pcs
    r = c.post(f"/wo/{w1}/program", data={"process_type_id": _pt("CTLFB"), "pcs": "copy"}, follow_redirects=True)
    ok(r, "Program made", "Production program", "Process 1", "Process 2", "Fold Back", "waiting for process 1")
    s = SessionLocal()
    wo1 = s.get(WorkOrder, w1)
    assert (wo1.stage_no, wo1.stage_name) == (1, "CTL")
    wo2 = s.query(WorkOrder).filter_by(root_wo_id=w1, stage_no=2).one()
    o2 = wo2.outputs[0]
    assert (o2.thick, o2.width, o2.length, o2.grade, int(o2.planned_pcs)) == (4.8, 1250, 2500, "E250", 20)
    assert wo2.so_num == 28529 and wo2.input_batch == "" and wo2.stage_name == "Fold Back"
    w2 = wo2.id
    s.close()
    # process 2 cannot be released yet, but it can be edited and saved
    ok(c.post(f"/wo/{w2}/release", follow_redirects=True), "gets its input when process 1 is posted")
    ok(c.get(f"/wo/{w2}"), "waiting for process 1", "Process 2 (Fold Back)")
    ok(c.get("/wo"), "P2 · Fold Back", "waiting for P1")
    # making it again is refused
    ok(c.post(f"/wo/{w1}/program", data={"process_type_id": _pt("CTLFB")}, follow_redirects=True),
       "already has a program")
    # process 1 posted with 18 pcs -> process 2 takes the batch and the 18 pcs
    res, wip1 = _post_wip(w1, 18)
    assert res["ok"] and res["program"] and "now takes" in res["program"][0]
    s = SessionLocal()
    wo2 = s.get(WorkOrder, w2)
    assert wo2.input_batch.startswith("JW-012338-") and wo2.input_whs == "11"
    assert int(wo2.outputs[0].planned_pcs) == 18 and wo2.planned_qty > 0
    assert wo2.mother_coil == "JW-012338"
    s.close()
    ok(c.post(f"/wo/{w2}/release", follow_redirects=True), "Released")
    # a second posting of process 1 gives process 2 one more work order
    res, _ = _post_wip(w1, 2)
    s = SessionLocal()
    more = s.query(WorkOrder).filter_by(root_wo_id=w1, stage_no=2).order_by(WorkOrder.id).all()
    assert len(more) == 2 and more[1].input_batch and more[1].input_batch != more[0].input_batch
    assert int(more[1].outputs[0].planned_pcs) == 2 and more[1].status == "Planning"
    s.close()


def test_manual_pieces_and_cancel_goes_back_to_waiting(c):
    _, w1 = _push(c, "28522:2")      # 8 x 1250 x 2500, 10 pcs
    c.post(f"/wo/{w1}/program", data={"process_type_id": _pt("CTLSH"), "pcs": "manual"})
    s = SessionLocal()
    wo2 = s.query(WorkOrder).filter_by(root_wo_id=w1, stage_no=2).one()
    assert int(wo2.outputs[0].planned_pcs) == 0 and wo2.stage_name == "Shearing / Blanking"
    w2 = wo2.id
    s.close()
    res, wip1 = _post_wip(w1, 10)
    s = SessionLocal()
    assert s.get(WorkOrder, w2).input_batch and int(s.get(WorkOrder, w2).outputs[0].planned_pcs) == 0
    from app.models import Wip
    services.cancel_wip(s, get_sap(), s.get(Wip, wip1), "admin")
    s.commit()
    assert s.get(WorkOrder, w2).input_batch == ""
    s.close()


def test_regenerate_while_waiting(c):
    _, w1 = _push(c, "28522:3")
    c.post(f"/wo/{w1}/program", data={"process_type_id": _pt("CTLFB")})
    r = c.post(f"/wo/{w1}/program", data={"process_type_id": _pt("CTLSH"), "replace": "1"}, follow_redirects=True)
    ok(r, "Program made", "Shearing / Blanking")
    s = SessionLocal()
    kids = s.query(WorkOrder).filter_by(root_wo_id=w1, stage_no=2).all()
    assert sorted(k.status for k in kids) == ["Cancelled", "Planning"]
    s.close()


def test_process_steps_editable(c):
    ok(c.get("/masters/process-types"), "Program steps", "CTL|Fold Back")
