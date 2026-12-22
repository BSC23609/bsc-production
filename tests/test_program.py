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


def test_result_page_offers_program(c):
    r, wid = _push(c, "28530:0")
    ok(r, "Generate program", "CTL + Fold Back", "Slitting + NCTL")
    assert ">CTL<" not in re.search(r'<select name="process_type_id">(.*?)</select>', r.text, re.S).group(1)


def test_single_step_process_refused(c):
    _, wid = _push(c, "28531:0")
    r = c.post(f"/wo/{wid}/program", data={"process_type_id": _pt("CTL")}, follow_redirects=True)
    ok(r, "has only one step")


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
