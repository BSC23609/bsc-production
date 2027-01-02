"""Cutting program sent to the operator's login, filled in and submitted back."""
import pytest
from fastapi.testclient import TestClient

from app.db import SessionLocal
from app.main import app
from app.models import Operator, User, Wip, WorkOrder
from app.security import hash_password


@pytest.fixture()
def setup():
    db = SessionLocal()
    op = db.query(Operator).filter_by(code="OPT1").first() or Operator(code="OPT1", name="Ravi K")
    db.add(op); db.commit()
    u = db.query(User).filter_by(username="opravi").first() or User(username="opravi", name="Ravi K", password_hash="")
    u.role, u.active, u.operator_id, u.password_hash = "operator", True, op.id, hash_password("ravi12345")
    db.add(u); db.commit()
    yield op.id
    db.close()


def test_send_fill_submit(setup):
    op_id = setup
    from app.sap import set_sap
    from app.sap.mock import MockSap
    from tests.conftest import clean_production, wo_form_data
    clean_production(); set_sap(MockSap())
    with TestClient(app) as admin:
        admin.post("/login", data={"username": "admin", "password": "admin123"})
        admin.post("/sales/push", data={"pick": ["28531:0"]})
        db = SessionLocal()
        wo = db.query(WorkOrder).filter(WorkOrder.so_num == 28531).first()
        admin.post("/wo/save", data=wo_form_data(wo.id, action="generate"))
        db.expire_all(); wo = db.get(WorkOrder, wo.id)
        r = admin.post(f"/wo/{wo.id}/sheet", data={"action": "send", "operator_id": op_id, "machine_id": wo.machine_id or "",
                                                  "op_type": "Cut to Length"}, follow_redirects=True)
        assert "sent to Ravi K" in r.text, r.text[:600]
        db.expire_all()
        wo = db.get(WorkOrder, wo.id)
        wip = db.query(Wip).filter(Wip.wo_id == wo.id).first()
        assert wip.op_status == "Sent" and wip.operator_id == op_id
    with TestClient(app) as opr:
        opr.post("/login", data={"username": "opravi", "password": "ravi12345"})
        home = opr.get("/", follow_redirects=True)
        assert "My cutting programs" in home.text and (wo.prog_no or wip.doc_no) in home.text
        assert opr.get("/wo", follow_redirects=False).headers["location"] == "/my"       # nothing else for operators
        line = [o for o in wip.outputs if o.kind == "good"][0]
        data = {"action": "submit", "setting_start": "09:00", "setting_end": "09:20", "process_start": "09:20",
                "process_end": "11:05", "op_remarks": "edge wavy on last 2 sheets",
                f"l{line.id}_actual": "42", f"l{line.id}_good": "40", f"l{line.id}_def": "2", f"l{line.id}_scrap": "35"}
        for o in wip.outputs:
            if o.kind == "good" and o.id != line.id:
                data[f"l{o.id}_good"] = str(int(o.pcs or 0))
        r = opr.post(f"/my/{wip.id}", data=data, follow_redirects=True)
        assert "Submitted" in r.text
    db.expire_all(); wip = db.get(Wip, wip.id)
    assert wip.op_status == "Submitted" and wip.setting_start == "09:00"
    good = [o for o in wip.outputs if o.kind == "good"][0]
    assert good.pcs == 40 and any(o.kind == "defective" and o.pcs == 2 for o in wip.outputs)
    with TestClient(app) as admin:
        admin.post("/login", data={"username": "admin", "password": "admin123"})
        assert "Submitted · review" in admin.get("/wip").text
        assert "Submitted by the operator" in admin.get(f"/wip/{wip.id}/edit").text
    db.close()
    clean_production()
