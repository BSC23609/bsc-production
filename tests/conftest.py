import os
import sys
import tempfile
from pathlib import Path

_tmp = tempfile.mkdtemp()
cfg = Path(_tmp) / "test.ini"
cfg.write_text(f"[app]\nmode = mock\nsecret_key = test\nattachments_dir = {_tmp}/att\n"
               f"[appdb]\nurl = sqlite:///{_tmp}/test.db\n", encoding="utf-8")
os.environ["PRODAPP_CONFIG"] = str(cfg)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from app.db import SessionLocal, init_db  # noqa: E402
from app.sap import set_sap  # noqa: E402
from app.sap.mock import MockSap  # noqa: E402

init_db()


@pytest.fixture()
def sap():
    m = MockSap()
    set_sap(m)
    return m


@pytest.fixture()
def db():
    s = SessionLocal()
    yield s
    s.rollback()
    s.close()


def clean_production():
    """Start a test module with no work orders / WIP (keeps users and masters)."""
    from sqlalchemy import delete
    from app.models import (Attachment, MaterialIndent, MaterialIssue, Quality, QualityLine, SapPosting, Wip,
                            WipOutput, WoOutput, WoStage, WorkOrder)
    with SessionLocal() as s:
        for m in (QualityLine, Quality, WipOutput, Wip, MaterialIssue, MaterialIndent, WoOutput, WoStage, WorkOrder,
                  SapPosting, Attachment):
            s.execute(delete(m))
        s.commit()


def wo_form_data(wo_id: int, **extra) -> dict:
    """The fields the work order form posts, filled from the saved work order (tests change what they need)."""
    from app.models import WorkOrder
    with SessionLocal() as s:
        w = s.get(WorkOrder, wo_id)
        d = {"id": w.id, "wo_type": w.wo_type, "process_type_id": w.process_type_id or "", "priority": w.priority,
             "input_item": w.input_item, "input_item_name": w.input_item_name, "input_batch": w.input_batch,
             "input_batch_abs": w.input_batch_abs, "input_whs": w.input_whs, "input_bin_abs": w.input_bin_abs,
             "input_bin_code": w.input_bin_code, "coil_no": w.coil_no, "heat_no": w.heat_no, "tc_no": w.tc_no,
             "grade": w.grade, "thick": w.thick, "width": w.width, "planned_qty": w.planned_qty,
             "so_entry": w.so_entry or "", "so_num": w.so_num or "", "so_line": w.so_line if w.so_line is not None else "",
             "card_code": w.card_code, "card_name": w.card_name, "remarks": w.remarks,
             "root_wo_id": w.root_wo_id or ""}
        for i, o in enumerate(w.outputs):
            for k in ("item_code", "item_name", "grade", "thick", "width", "length", "planned_pcs", "planned_qty",
                      "out_whs", "out_bin_abs", "out_bin_code", "so_line"):
                v = getattr(o, k)
                d[f"out[{i}][{k}]"] = "" if v is None else v
    d.update(extra)
    return d
