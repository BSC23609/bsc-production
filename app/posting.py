"""Builds SAP documents from app documents and posts them safely.

Rules (agreed with BSC):
* Output is valued at the input batch's price per ton, whatever form it takes. GI price = GR price.
* Goods Issue qty = total of all output lines, so GI value = GR value.
* A WIP's GI and GR post in one Service Layer changeset: both or neither.
* Every SAP document carries a marker in Comments; a retry first looks for that marker in SAP,
  so a timeout can never cause a double posting.
"""
from __future__ import annotations

import json
from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from .calc import r3
from .config import posting_status, settings
from .errors import PostingOff
from .models import AuditLog, SapPosting
from .sap import SapError

KIND_NAMES = {"gi": "Goods Issue", "gr": "Goods Receipt", "wtr": "Stock Transfer", "wtq": "Transfer Request"}


def _s(v, n):
    return (str(v or ""))[:n]


def ref2(doc_no: str) -> str:
    """SAP Ref2 is 11 characters: WIP-2627-00012 -> WIP-00012."""
    parts = doc_no.split("-")
    return f"{parts[0]}-{parts[-1]}"[:11]


def marker_for(doc_type: str, doc_id: int) -> str:
    from .db import install_tag
    return f"[PRD{install_tag()}-{doc_type}-{doc_id}]"


def _header(kind, doc_no, marker, when: date | None, text):
    h = {"DocDate": (when or date.today()).isoformat(), "Ref2": ref2(doc_no),
         "Comments": _s(f"{text} {doc_no} {marker}", 254)}
    series = {"gi": settings.sl_series_gi, "gr": settings.sl_series_gr,
              "wtr": settings.sl_series_wtr, "wtq": settings.sl_series_wtq}[kind]
    if series:
        h["Series"] = series
    return h


def _bins(bin_abs, qty):
    if not bin_abs:
        return {}
    return {"DocumentLinesBinAllocations": [{"BinAbsEntry": int(bin_abs), "Quantity": r3(qty),
                                             "AllowNegativeQuantity": "tNO",
                                             "SerialAndBatchNumbersBaseLine": 0}]}


def _line_udfs(wo, thick=None, width=None, length=None, pcs=None, grade=None):
    d = {"U_SBaseEntry": _s(wo.id, 20), "U_SBaseNum": _s(wo.doc_no, 100), "U_CoilNo": _s(wo.coil_no, 72)}
    if grade is not None:
        d["U_Grade"] = _s(grade, 100)
    if thick:
        d["U_Thick"] = float(thick)
    if width:
        d["U_Width"] = float(width)
    if length:
        d["U_Length"] = float(length)
    if pcs:
        d["U_Pcs"] = int(round(float(pcs)))
    return d


def gi_line(item, batch, whs, bin_abs, qty, udfs=None):
    ln = {"ItemCode": item, "Quantity": r3(qty), "WarehouseCode": whs, "AccountCode": settings.offset_account,
          "BatchNumbers": [{"BatchNumber": batch, "Quantity": r3(qty)}]}
    ln.update(_bins(bin_abs, qty))
    ln.update(udfs or {})
    return ln


def gr_line(item, batch, whs, bin_abs, qty, price, udfs=None):
    ln = {"ItemCode": item, "Quantity": r3(qty), "UnitPrice": float(price), "WarehouseCode": whs,
          "AccountCode": settings.offset_account, "BatchNumbers": [{"BatchNumber": batch, "Quantity": r3(qty)}]}
    ln.update(_bins(bin_abs, qty))
    ln.update(udfs or {})
    return ln


def batch_fields_for_output(wo, out) -> dict:
    """Fields written onto each new output batch so coil, size and TC trace through to the invoice."""
    f = {"U_CoilNo": _s(wo.coil_no, 72), "U_Mothercoil": _s(wo.input_batch, 30), "U_Grade": _s(out.grade or wo.grade, 40),
         "U_HeatNo": _s(wo.heat_no, 50), "U_TestCertifiedNO": _s(wo.tc_no, 50)}
    if out.thick:
        f["U_Thick"] = float(out.thick)
    if out.width:
        f["U_Width"] = float(out.width)
    if out.length:
        f["U_Length"] = float(out.length)
    if out.pcs:
        f["U_Pcs"] = float(out.pcs)
        f["U_OutPcs"] = int(round(float(out.pcs)))
        f["U_ActRcpt"] = _s(int(round(float(out.pcs))), 100)
    if wo.card_code and wo.wo_type in ("MTO", "JOB"):
        f["U_CustCode"] = _s(wo.card_code, 20)
        f["U_CustName"] = _s(wo.card_name, 250)
    return f


# ---------------------------------------------------------------- builders
def build_wip_ops(wip):
    wo = wip.wo
    marker = marker_for("WIP", wip.id)
    pt = wo.process_type.code if wo.process_type else ""
    gi = _header("gi", wip.doc_no, marker, wip.wip_date, "Goods Issue from WIP")
    gr = _header("gr", wip.doc_no, marker, wip.wip_date, "Goods Receipt from WIP")
    for h in (gi, gr):
        if pt and settings.udf_process_type:
            h["U_PROCESSTYPE"] = _s(pt, 10)
        if wo.wo_type == "JOB" and settings.udf_jobwork_flag:
            h["U_VSPWRKFLG"] = "Y"
        if wo.card_code and wo.wo_type in ("MTO", "JOB") and settings.udf_customer:
            h["U_CustCode"] = _s(wo.card_code, 20)
            h["U_CustName"] = _s(wo.card_name, 100)
    gi["DocumentLines"] = [gi_line(wip.input_item, wip.input_batch, wip.input_whs, wip.input_bin_abs, wip.input_qty,
                                   _line_udfs(wo, wo.thick, wo.width, None, None, wo.grade))]
    gr["DocumentLines"] = [gr_line(o.item_code, o.batch_no, o.out_whs, o.out_bin_abs, o.qty, wip.price,
                                   _line_udfs(wo, o.thick, o.width, o.length, o.pcs, o.grade or wo.grade))
                           for o in wip.outputs]
    return marker, [("gi", gi), ("gr", gr)]


def build_wip_cancel_ops(wip):
    """Reverse a posted WIP: GR the input back, GI every output, all at the original price."""
    wo = wip.wo
    marker = marker_for("WIPX", wip.id)
    gr = _header("gr", wip.doc_no, marker, date.today(), "Reversal of WIP")
    gi = _header("gi", wip.doc_no, marker, date.today(), "Reversal of WIP")
    gr["DocumentLines"] = [gr_line(wip.input_item, wip.input_batch, wip.input_whs, wip.input_bin_abs, wip.input_qty,
                                   wip.price, _line_udfs(wo))]
    gi["DocumentLines"] = [gi_line(o.item_code, o.batch_no, o.out_whs, o.out_bin_abs, o.qty, _line_udfs(wo))
                           for o in wip.outputs]
    return marker, [("gi", gi), ("gr", gr)]


def build_transfer_op(doc_type, doc_id, doc_no, item, batch, qty, from_whs, from_bin, to_whs, to_bin,
                      text="Production material issue", base_wtq_entry=0):
    marker = marker_for(doc_type, doc_id)
    h = _header("wtr", doc_no, marker, date.today(), text)
    h.update({"FromWarehouse": from_whs, "ToWarehouse": to_whs})
    ln = {"ItemCode": item, "Quantity": r3(qty), "FromWarehouseCode": from_whs, "WarehouseCode": to_whs,
          "BatchNumbers": [{"BatchNumber": batch, "Quantity": r3(qty)}]}
    allocs = []
    if from_bin:
        allocs.append({"BinAbsEntry": int(from_bin), "Quantity": r3(qty), "BinActionType": "batFromWarehouse",
                       "SerialAndBatchNumbersBaseLine": 0, "AllowNegativeQuantity": "tNO"})
    if to_bin:
        allocs.append({"BinAbsEntry": int(to_bin), "Quantity": r3(qty), "BinActionType": "batToWarehouse",
                       "SerialAndBatchNumbersBaseLine": 0, "AllowNegativeQuantity": "tNO"})
    if allocs:
        ln["StockTransferLinesBinAllocations"] = allocs
    if base_wtq_entry:
        ln.update({"BaseType": "InventoryTransferRequest", "BaseEntry": int(base_wtq_entry), "BaseLine": 0})
    h["StockTransferLines"] = [ln]
    return marker, [("wtr", h)]


def build_request_op(doc_id, doc_no, item, batch, qty, from_whs, to_whs, text="Job work material indent"):
    marker = marker_for("IND", doc_id)
    h = _header("wtq", doc_no, marker, date.today(), text)
    h.update({"FromWarehouse": from_whs, "ToWarehouse": to_whs})
    h["StockTransferLines"] = [{"ItemCode": item, "Quantity": r3(qty), "FromWarehouseCode": from_whs,
                                "WarehouseCode": to_whs, "BatchNumbers": [{"BatchNumber": batch, "Quantity": r3(qty)}]}]
    return marker, [("wtq", h)]


def build_adjust_ops(adj):
    marker = marker_for("ADJ", adj.id)
    qty = abs(adj.diff)
    if adj.direction == "GI":
        h = _header("gi", adj.doc_no, marker, date.today(), "Weight difference (short)")
        h["DocumentLines"] = [gi_line(adj.item_code, adj.batch, adj.whs, adj.bin_abs, qty)]
        return marker, [("gi", h)]
    h = _header("gr", adj.doc_no, marker, date.today(), "Weight difference (excess)")
    h["DocumentLines"] = [gr_line(adj.item_code, adj.batch, adj.whs, adj.bin_abs, qty, adj.price)]
    return marker, [("gr", h)]


def build_quality_ops(qdoc, price):
    """Rejected quantity moves out of the good batch (GI) into defective / scrap batches (GR), same price."""
    marker = marker_for("QC", qdoc.id)
    wo = qdoc.wip.wo
    gi = _header("gi", qdoc.doc_no, marker, qdoc.doc_date, "Quality rejection")
    gr = _header("gr", qdoc.doc_no, marker, qdoc.doc_date, "Quality rejection")
    gi_lines, gr_lines = [], []
    for ln in qdoc.lines:
        o = ln.output
        rej = r3((ln.defective_qty or 0) + (ln.scrap_qty or 0))
        if rej <= 0:
            continue
        gi_lines.append(gi_line(o.item_code, o.batch_no, o.out_whs, o.out_bin_abs, rej, _line_udfs(wo)))
        if ln.defective_qty:
            gr_lines.append(gr_line(settings.defective_item, ln.defective_batch, o.out_whs, o.out_bin_abs,
                                    ln.defective_qty, price, _line_udfs(wo, pcs=ln.defective_pcs)))
        if ln.scrap_qty:
            gr_lines.append(gr_line(settings.scrap_item, ln.scrap_batch, o.out_whs, o.out_bin_abs,
                                    ln.scrap_qty, price, _line_udfs(wo, pcs=ln.scrap_pcs)))
    if not gi_lines:
        return marker, []
    gi["DocumentLines"], gr["DocumentLines"] = gi_lines, gr_lines
    return marker, [("gi", gi), ("gr", gr)]


# ---------------------------------------------------------------- executor
def audit(db: Session, user: str, action: str, doc_type: str, doc_id: int, detail: str = ""):
    db.add(AuditLog(username=user, action=action, doc_type=doc_type, doc_id=doc_id, detail=detail[:4000]))


def execute(db: Session, sap, doc_type: str, doc_id: int, doc_no: str, marker: str, ops, user: str) -> dict:
    """Post ops to SAP once. Returns {'ok': bool, 'docs': {kind: (entry, num)}, 'error': str, 'uncertain': bool}."""
    can_post, why = posting_status(settings)
    if not can_post:
        raise PostingOff(why)
    kinds = [k for k, _ in ops]
    rec = db.execute(select(SapPosting).where(SapPosting.marker == marker)).scalar_one_or_none()
    if rec and rec.status == "Posted":
        return {"ok": True, "docs": {k: tuple(v) for k, v in json.loads(rec.response or "{}").items()},
                "error": "", "uncertain": False}
    if rec is None:
        rec = SapPosting(doc_type=doc_type, doc_id=doc_id, doc_no=doc_no, marker=marker, kinds=",".join(kinds),
                         created_by=user)
        db.add(rec)
    rec.request = json.dumps(ops, default=str)
    rec.attempts = (rec.attempts or 0) + 1
    rec.updated_at = datetime.now()

    # Retry safety: if an earlier attempt may have reached SAP, look for it before posting again.
    if rec.attempts > 1:
        try:
            found = {k: sap.find_doc(k, marker) for k in kinds}
        except Exception as e:  # SAP unreachable: don't risk a double post
            rec.status, rec.error = "Uncertain", f"Could not check SAP before retry: {e}"
            db.flush()
            return {"ok": False, "docs": {}, "error": rec.error, "uncertain": True}
        if all(found.values()):
            docs = {k: found[k] for k in kinds}
            rec.status, rec.error, rec.response = "Posted", "", json.dumps(docs)
            db.flush()
            return {"ok": True, "docs": docs, "error": "", "uncertain": False}
        if any(found.values()):
            rec.status = "Uncertain"
            rec.error = f"Only part of this posting is in SAP ({found}). Check SAP before doing anything else."
            db.flush()
            return {"ok": False, "docs": {}, "error": rec.error, "uncertain": True}

    try:
        res = sap.post_changeset(ops)
    except SapError as e:
        rec.status = "Uncertain" if e.uncertain else "Failed"
        rec.error = str(e)
        rec.response = json.dumps(e.detail, default=str)[:20000] if e.detail else ""
        db.flush()
        return {"ok": False, "docs": {}, "error": str(e), "uncertain": e.uncertain}
    docs = {k: (r["entry"], r["num"]) for k, r in zip(kinds, res)}
    rec.status, rec.error, rec.response = "Posted", "", json.dumps(docs)
    db.flush()
    audit(db, user, "SAP_POST", doc_type, doc_id,
          ", ".join(f"{KIND_NAMES[k]} {v[1]}" for k, v in docs.items()))
    return {"ok": True, "docs": docs, "error": "", "uncertain": False}
