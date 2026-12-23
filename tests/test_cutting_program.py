"""Generate program -> cutting program sheet -> Save & print -> WIP / completion with status Execute."""
import pytest
from fastapi.testclient import TestClient

from app.db import SessionLocal
from app.main import app
from app.models import Machine, Wip, WorkOrder
from app.sap import set_sap
from app.sap.mock import MockSap
from tests.conftest import clean_production, wo_form_data
from tests.test_web import ok


@pytest.fixture(scope="module")
def c():
    clean_production()
    set_sap(MockSap())
    with TestClient(app) as client:
        client.post("/login", data={"username": "admin", "password": "admin123"})
        yield client
    clean_production()


def test_generate_opens_sheet_print_releases_and_opens_wip(c):
    c.post("/sales/push", data={"pick": ["28531:0"]})
    with SessionLocal() as s:
        wid = s.query(WorkOrder).filter(WorkOrder.so_num == 28531).first().id
    r = c.post("/wo/save", data=wo_form_data(wid, action="generate"), follow_redirects=False)
    assert r.headers["location"] == f"/wo/{wid}/sheet"
    r = ok(c.get(f"/wo/{wid}/sheet"), "Cutting program", "Cut to Length", "MDS-OWN", "NOCOLOR (BSC)", "Save &amp; print")
    with SessionLocal() as s:
        w = s.get(WorkOrder, wid)
        mach = w.machine.name
        assert w.status == "Planning" and w.op_type == "Cut to Length"
    assert mach in ("CTL 6-25 MM", "CTL 01-06 MM")
    d = {"machine_id": "", "operator_id": "", "op_type": "Cut to Length", "location": "MDS-OWN", "vendor_code": "BSV00400",
         "vendor_name": "AGARWAL STEEL ENTERPRISES (P)", "painting": "N", "printing": "N", "colour": "DARK BLUE",
         "prog_remarks": "urgent", "action": "print"}
    with SessionLocal() as s:
        d["machine_id"] = str(s.get(WorkOrder, wid).machine_id)
    r = c.post(f"/wo/{wid}/sheet", data=d, follow_redirects=False)
    assert r.status_code == 303, (r.status_code, r.text[:3000])
    assert r.headers["location"] == f"/wo/{wid}/sheet/print?auto=1"
    with SessionLocal() as s:
        w = s.get(WorkOrder, wid)
        assert w.status == "Released" and w.prog_no.startswith("BSCQMS-PRD-CTP-") and w.colour == "DARK BLUE"
        wip = s.query(Wip).filter_by(wo_id=wid).one()
        assert wip.status == "Draft" and len(wip.outputs) == len(w.outputs)
        prog, wipno = w.prog_no, wip.doc_no
    r = ok(c.get(f"/wo/{wid}/sheet/print?auto=1"), "CUTTING PROGRAM", prog, "AGARWAL STEEL ENTERPRISES (P)", "Cut to Length",
           "DARK BLUE", "Setting Time", "Good Materials", wipno, "window.print()", "Go to WIP / completion")
    ok(c.get("/wip"), wipno, "Execute")
    # printing again does not make a second WIP
    c.post(f"/wo/{wid}/sheet", data=d)
    with SessionLocal() as s:
        assert s.query(Wip).filter_by(wo_id=wid).count() == 1
    ok(c.get(f"/wo/{wid}"), "Print cutting program", "Execute")


def test_shearing_step_gets_sheet_to_sheet_and_shearing_machine():
    from app.routers.masters import default_machine
    from app.routers.production import default_op_type
    assert default_op_type("Shearing / Blanking") == "Sheet to Sheet" and default_op_type("CTL") == "Cut to Length"
    with SessionLocal() as s:
        assert default_machine(s, "Shearing / Blanking", 12).name == "Shearing 06-25 MM"
        assert default_machine(s, "CTL", 8).name == "CTL 6-25 MM"
        assert default_machine(s, "CTL", 3).name == "CTL 01-06 MM"


def test_old_machine_names_are_renamed():
    from app.routers.masters import seed_masters
    with SessionLocal() as s:
        for m in s.query(Machine).filter(Machine.code.in_(["CTL-1", "CTL-2", "SHEAR"])).all():
            s.delete(m)
        s.commit()
        s.add_all([Machine(code="CTL-6-25", name="CTL 6-25 MM"), Machine(code="CTL-2", name="CTL-2"),
                   Machine(code="SHEAR", name="Shearing")])
        s.commit()
        seed_masters(s)
        got = {m.code: m.name for m in s.query(Machine).all()}
    assert got["CTL-1"] == "CTL 6-25 MM" and got["CTL-2"] == "CTL 01-06 MM" and got["SHEAR"] == "Shearing 06-25 MM"
