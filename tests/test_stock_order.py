"""Sales > Stock order: cut stock already made, by size."""
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.routers.sales import stock_sizes
from app.sap import set_sap
from app.sap.mock import MockSap
from tests.test_web import ok


@pytest.fixture(scope="module")
def c():
    set_sap(MockSap())
    with TestClient(app) as client:
        client.post("/login", data={"username": "admin", "password": "admin123"})
        yield client


def test_page_groups_by_size_and_leaves_out_coils(c):
    r = ok(c.get("/sales/stock"), "Stock order", "5.8", "2500", "E350", 'href="/sales/stock"')
    assert "SAIL HR COIL" not in r.text and "JW-012340" not in r.text      # coils are not cut stock
    assert "JW-012240-C" in r.text and "JW-012262-C" in r.text              # both 5.8 x 1250 x 2500 batches
    rows = stock_sizes(MockSap().finished_stock(), 7.9)
    g = next(x for x in rows if (x["thick"], x["width"], x["length"]) == (5.8, 1250, 2500))
    assert g["pcs"] == 51 and abs(g["tons"] - 7.285) < 0.001 and len(g["batches"]) == 2


def test_filters_and_download(c):
    r = ok(c.get("/sales/stock", params={"thick": "12", "grade": "E250"}), "12 × 1250 × 2500", "12 × 1500 × 6300")
    assert "5.8 × 1250" not in r.text
    r = ok(c.get("/sales/stock", params={"width": "1500"}))
    assert "1250 × 2500" not in r.text
    r = c.get("/sales/stock", params={"thick": "16", "fmt": "csv"})
    assert r.headers["content-type"].startswith("text/csv")
    lines = r.text.strip().splitlines()
    assert lines[0].startswith("Grade,Thickness") and "E350,16.0,1500.0,6300.0,8,9.551" in lines[1] and lines[-1].startswith("Total")


def test_pieces_from_weight_when_batch_has_none():
    rows = stock_sizes([{"item_name": "HR PLATE 10X1250X2500XE250", "item_code": "X", "batch": "B1", "whs": "11",
                         "on_hand": 2.469, "grade": "E250", "pcs": 0}], 7.9)
    assert rows[0]["thick"] == 10 and rows[0]["pcs"] == 10 and rows[0]["pcs_est"]


def test_new_stock_order_goes_to_ready_for_production(c):
    from app.db import SessionLocal
    from app.models import WorkOrder
    from tests.conftest import clean_production, wo_form_data
    clean_production()
    r = ok(c.get("/sales/stock/new"), "New stock order", "Send to production")
    assert "Pieces" not in r.text and "[pcs]" not in r.text
    r = c.post("/sales/stock/new", data={"ln[0][grade]": "E250", "ln[0][thick]": "5.8", "ln[0][width]": "1250",
                                         "ln[0][length]": "2500", "ln[0][tons]": "5.728",
                                         "ln[1][grade]": "E250", "ln[1][thick]": "12", "ln[1][width]": "1250",
                                         "ln[1][length]": "2500", "ln[1][tons]": "5",
                                         "ln[2][thick]": "", "remarks": "January sizes"}, follow_redirects=True)
    ok(r, "Stock order STK-", "sent to production", "2 sizes", "Stock orders in production", "Ready for production")
    with SessionLocal() as s:
        wos = s.query(WorkOrder).filter(WorkOrder.stock_ref.isnot(None)).order_by(WorkOrder.id).all()
        assert len(wos) == 2 and all(w.status == "Ready" and w.wo_type == "MTS" and w.card_name == "STOCK" for w in wos)
        ref = wos[0].stock_ref
        o1, o2 = wos[0].outputs[0], wos[1].outputs[0]
        assert o1.item_code == "HRC000000000201" and int(o1.planned_pcs) == 40 and abs(o1.planned_qty - 5.728) < 0.001
        assert o2.item_code == "HRC000000000208" and int(o2.planned_pcs) == 17 and o2.planned_qty == 5
        assert wos[0].input_batch == "JW-012340"            # 5.8 x 1250 coil suggested
        ids = [w.id for w in wos]
    r = ok(c.get("/ready"), f"Stock order {ref}", f'href="/ready/stock/{ref}"', "Prepare for production")
    r = c.get(f"/ready/stock/{ref}", follow_redirects=False)
    assert r.headers["location"] == f"/wo/{ids[0]}/edit"
    ok(c.get(f"/wo/{ids[0]}/edit"), f"Stock order {ref}", "item 1 of 2")
    r = c.post("/wo/save", data=wo_form_data(ids[0], action="generate"), follow_redirects=False)
    assert r.headers["location"] == f"/wo/{ids[0]}/sheet?next={ids[1]}"
    r = c.post("/wo/save", data=wo_form_data(ids[1], action="generate"), follow_redirects=False)
    assert r.headers["location"] == f"/wo/{ids[1]}/sheet"
    ok(c.get(f"/wo?q={ref}"), "WO-")


def test_stock_order_needs_a_size(c):
    r = c.post("/sales/stock/new", data={"ln[0][thick]": "5"}, follow_redirects=True)
    ok(r, "Enter at least one size")


def test_grade_list_comes_from_sap(c):
    g = MockSap().grades()
    assert "E250" in g and "E350" in g and "S355" in g and "E450" in g and g == sorted(g)
    r = ok(c.get("/sales/stock/new"), "<option>E250</option>", "<option>E550</option>", "<option>S355</option>",
           f"all grades on HR and structural items in SAP ({len(g)})")


def test_ready_tabs_separate_sales_and_stock_orders(c):
    from tests.conftest import clean_production
    clean_production()
    c.post("/sales/push", data={"pick": ["28531:0"]})
    c.post("/sales/stock/new", data={"ln[0][grade]": "E250", "ln[0][thick]": "8", "ln[0][width]": "1250",
                                     "ln[0][length]": "2500", "ln[0][tons]": "3"})
    r = ok(c.get("/ready"), "Sales orders <span class=\"cnt\">1</span>", "Stock orders <span class=\"cnt\">1</span>", "SO 28531")
    assert "Stock order STK-" not in r.text
    r = ok(c.get("/ready?tab=stock"), "Stock order STK-", "Prepare for production")
    assert "SO 28531" not in r.text


def test_machines_coil_options_and_output_item(c):
    from app.db import SessionLocal
    from app.models import Machine, WorkOrder
    from tests.conftest import clean_production
    with SessionLocal() as s:
        names = {m.name for m in s.query(Machine).all()}
    assert {"CTL 01-06 MM", "CTL 6-25 MM", "Shearing 06-25 MM"} <= names
    j = c.get("/api/coil-options", params={"thick": 16, "width": 1500, "grade": "E350"}).json()
    assert [r["batch"] for r in j] == ["JW-012361", "JW-012362"]                 # oldest first
    it = c.get("/api/cut-item", params={"thick": 5, "width": 1500, "length": 3000, "grade": "E250"}).json()
    assert it["code"] == "HRC000000000205"                                       # no 3000 item: the CTL item
    clean_production()
    c.post("/sales/stock/new", data={"ln[0][grade]": "E250", "ln[0][thick]": "5", "ln[0][width]": "1500",
                                     "ln[0][length]": "3000", "ln[0][tons]": "4"})
    c.post("/sales/push", data={"pick": ["28531:0"]})
    with SessionLocal() as s:
        stk = s.query(WorkOrder).filter(WorkOrder.stock_ref.isnot(None)).one()
        so = s.query(WorkOrder).filter(WorkOrder.so_num == 28531).first()
        assert stk.outputs[0].item_code == "HRC000000000205" and stk.machine.name == "CTL 01-06 MM"   # 5 mm
        assert so.wo_type == "MTO" and stk.wo_type == "MTS"
        thick_so = so.thick
        mname = so.machine.name if so.machine else ""
    assert mname == ("CTL 6-25 MM" if thick_so >= 6 else "CTL 01-06 MM")
    r = ok(c.get(f"/wo/{stk.id}/edit"), "Suggested coils of this size", "oldest first (FIFO)", "Received")


def test_edit_item_without_machine_suggests_one(c):
    """Items made before machines existed have no machine: the form must open and suggest one."""
    from app.db import SessionLocal
    from app.models import Machine, WorkOrder
    from tests.conftest import clean_production
    clean_production()
    c.post("/sales/push", data={"pick": ["28531:0"]})
    with SessionLocal() as s:
        w = s.query(WorkOrder).filter(WorkOrder.so_num == 28531).first()
        w.machine_id = None
        s.commit()
        wid, thick = w.id, w.thick
        want = s.query(Machine).filter_by(name="CTL 6-25 MM" if thick >= 6 else "CTL 01-06 MM").one().id
    r = ok(c.get(f"/wo/{wid}/edit"), "Machine")
    assert f'<option value="{want}" selected' in r.text
    ok(c.get("/wo/new"))


def test_suggested_coil_is_always_the_oldest():
    """Coils from 2, 3 and 4 Dec: the 2 Dec one is suggested even when it is smaller than the order."""
    from app.so_import import pick_coil

    class S:
        def batches(self, q, whs, item, limit):
            return [{"batch": b, "item_name": "HR COIL 5X1500", "thick": 5, "width": 1500, "length": 0, "grade": "E250", "on_hand": t, "in_date": d}
                    for b, t, d in [("C4", 20.0, "2026-12-04"), ("C2", 3.0, "2026-12-02"), ("C3", 15.0, "2026-12-03")]]
    pick, cands = pick_coil(S(), 5, 1500, "E250", 10)
    assert pick["batch"] == "C2" and [c["batch"] for c in cands] == ["C2", "C3", "C4"]
