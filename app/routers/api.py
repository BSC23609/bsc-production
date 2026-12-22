"""JSON lookups for the screens (batch pickers, items, bins, sales orders). Read-only."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from ..calc import line_weight, piece_weight, r3
from ..config import settings
from ..sap import get_sap
from ..security import current_user

router = APIRouter(prefix="/api")


def _safe(fn):
    try:
        return JSONResponse(fn())
    except Exception as e:
        return JSONResponse({"error": f"SAP lookup failed: {e}"}, status_code=502)


@router.get("/warehouses")
def warehouses(user=Depends(current_user)):
    return _safe(lambda: get_sap().warehouses())


@router.get("/bins")
def bins(whs: str, user=Depends(current_user)):
    return _safe(lambda: get_sap().bins(whs))


@router.get("/items")
def items(q: str = "", user=Depends(current_user)):
    return _safe(lambda: get_sap().items(q))


@router.get("/coil-item")
def coil_item(thick: float = 0, width: float = 0, grade: str = "", prefer: str = "", user=Depends(current_user)):
    """The coil item of this thickness x width (and grade), e.g. for a Fold Back / Recoiling output.
    prefer = the input coil's item code: used when it is the same size."""
    def go():
        rows = [r for r in get_sap().items("COIL", 500) if "COIL" in r["name"].upper() and not r.get("length")
                and abs((r.get("thick") or 0) - thick) < 0.001 and abs((r.get("width") or 0) - width) < 0.5]
        if not rows:
            return {}
        rows.sort(key=lambda r: (r["code"] != prefer, (r.get("grade") or "").upper() != (grade or "").upper(), r["code"]))
        return rows[0]
    return _safe(go)


@router.get("/batches")
def batches(q: str = "", whs: str = "", item: str = "", user=Depends(current_user)):
    return _safe(lambda: get_sap().batches(q, whs, item))


@router.get("/fifo-check")
def fifo_check(item: str, batch: str, whs: str = "", user=Depends(current_user)):
    """The coil that should be used first for this item in this warehouse (small to big, then oldest), if it is
    not the one chosen. Same item code = same size and grade."""
    def go():
        rows = get_sap().batches("", whs, item, 300)
        rows = [r for r in rows if r["on_hand"] > 0]
        if not rows or (rows[0]["batch"] == batch):
            return {"first": None}
        return {"first": rows[0], "count": len(rows),
                "rank": next((i + 1 for i, r in enumerate(rows) if r["batch"] == batch), None)}
    return _safe(go)


@router.get("/batch")
def batch(item: str, batch: str, whs: str = "", user=Depends(current_user)):
    def go():
        sap = get_sap()
        b = sap.batch(item, batch, whs)
        if b and whs:
            b["bins"] = sap.batch_bins(b["abs_entry"], whs)
        return b or {}
    return _safe(go)


@router.get("/so-lines")
def so_lines(q: str = "", user=Depends(current_user)):
    return _safe(lambda: get_sap().so_lines(q))


@router.get("/partners")
def partners(q: str = "", type: str = "", user=Depends(current_user)):
    return _safe(lambda: get_sap().partners(q, type))


@router.get("/weight")
def weight(thick: float = 0, width: float = 0, length: float = 0, pcs: float = 0, user=Depends(current_user)):
    return {"piece": r3(piece_weight(thick, width, length, settings.density)),
            "total": line_weight(thick, width, length, pcs, settings.density), "density": settings.density}
