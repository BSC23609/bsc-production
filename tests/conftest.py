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
