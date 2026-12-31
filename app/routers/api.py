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
def batches(q: str = "", whs: str = "", item: str = "", coil: int = 0, user=Depends(current_user)):
    """Batch search. coil=1 (work order input): scrap remainders below [app] min_coil_qty (1 t) are left out."""
    from ..config import settings
    def go():
        rows = get_sap().batches(q, whs, item)
        if coil:
            rows = [r for r in rows if (r.get("on_hand") or 0) >= settings.min_coil_qty]
        return rows
    return _safe(go)


@router.get("/coil-scope")
def coil_scope_api(type: str = "", name: str = "", user=Depends(current_user)):
    from ..config import coil_scope
    return coil_scope(type, name)


@router.get("/coil-options")
def coil_options(thick: float = 0, width: float = 0, grade: str = "", whs: str = "38", card: str = "",
                 user=Depends(current_user)):
    """Coils of this thickness x width in stock, oldest first (FIFO); same grade first.
    whs may list several warehouses (45,53,58). card: only that customer's coils where the batch records one."""
    from ..config import settings
    def go():
        from ..calc import coil_order
        from ..calc import is_coil, same_size
        sap = get_sap()
        rows = []
        for w in [x.strip() for x in (whs or "38").split(",") if x.strip()]:
            rows += [r for r in sap.batches("COIL", w, "", 5000) if is_coil(r)
                     and r["on_hand"] >= settings.min_coil_qty and same_size(r, thick, width)]
        if card:
            rows = [r for r in rows if not r.get("cust_code") or r["cust_code"] == card]
        g = (grade or "").upper()
        same = coil_order([r for r in rows if g and (r.get("grade") or "").upper().startswith(g)])
        return same + [r for r in coil_order(rows) if r not in same]
    return _safe(go)


@router.get("/cut-item")
def cut_item(thick: float = 0, width: float = 0, length: float = 0, grade: str = "", user=Depends(current_user)):
    """The SAP plate / sheet item of this size (CTL item of the same thickness x width when the length has none)."""
    from .sales import find_cut_item
    return _safe(lambda: find_cut_item(get_sap(), thick, width, length, grade) or {})


@router.get("/fifo-check")
def fifo_check(item: str, batch: str, whs: str = "", user=Depends(current_user)):
    """The coil that should be used first for this item in this warehouse (oldest first, then small to big), if it is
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
