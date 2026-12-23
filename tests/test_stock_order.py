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
