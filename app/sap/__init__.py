"""Single access point to SAP: reads over SQL, writes through the Service Layer (or the mock)."""
from __future__ import annotations

from ..config import settings
from .service_layer import SapError  # noqa: F401  (re-export)


class LiveSap:
    def __init__(self, s):
        from .service_layer import ServiceLayer
        from .sql_reader import SqlReader
        self.reader = SqlReader(s)
        self.writer = ServiceLayer(s)

    def __getattr__(self, name):
        if name in ("post_changeset", "set_batch_fields", "login"):
            return getattr(self.writer, name)
        return getattr(self.reader, name)

    def ping(self):
        return {"sql": self.reader.ping(), "service_layer": self.writer.ping()}


_sap = None


def get_sap():
    global _sap
    if _sap is None:
        if settings.mode == "live":
            _sap = LiveSap(settings)
        elif settings.mock_persist:
            from ..db import SessionLocal
            from .mock import PersistentMock
            _sap = PersistentMock(SessionLocal)
            _sap.refresh()
        else:
            from .mock import MockSap
            _sap = MockSap()
    return _sap


def set_sap(obj):
    """For tests."""
    global _sap
    _sap = obj
