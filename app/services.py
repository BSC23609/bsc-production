"""Production business logic. Routers call these; tests call them directly too."""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import posting
from .calc import check_balance, child_batch_names, line_weight, r3
from .config import settings
from .db import next_no
from .models import (MaterialIndent, MaterialIssue, Quality, QualityLine, WeightAdjustment, Wip, WipOutput,
                     WorkOrder)


from .errors import BizError, PostingOff  # noqa: F401,E402  (re-exported for routers and tests)


def _f(v, default=0.0):
    try:
        return float(v) if v not in (None, "") else default
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------- work orders
def release_wo(db: Session, sap, wo: WorkOrder, user: str):
    if wo.status == "Ready":
        raise BizError("This is still in Ready for production. Prepare it and press Generate program first.")
    if wo.status != "Planning":
        raise BizError(f"Work order is {wo.status}; only a Planning work order can be released.")
    if not wo.outputs:
        raise BizError("Add at least one output item before releasing.")
    if wo.root_wo_id and (wo.stage_no or 1) > 1 and not wo.input_batch:
        raise BizError(f"This is process {wo.stage_no} ({wo.stage_name}). It gets its input when process "
                       f"{wo.stage_no - 1} is posted; release it after that.")
    b = sap.batch(wo.input_item, wo.input_batch, wo.input_whs)
    if not b or b["on_hand"] <= 0:
        raise BizError(f"Batch {wo.input_batch} has no stock in warehouse {wo.input_whs} in SAP.")
    if wo.wo_type == "MTO" and not wo.so_entry:
        raise BizError("Make-to-Order needs a sales order line.")
    if wo.wo_type == "SUB" and not wo.card_code:
        raise BizError("Subcontracting needs the subcontractor (vendor).")
    wo.status, wo.released_at = "Released", datetime.now()
    posting.audit(db, user, "RELEASE", "WO", wo.id, wo.doc_no)


def cancel_wo(db: Session, wo: WorkOrder, user: str):
    posted = db.execute(select(Wip).where(Wip.wo_id == wo.id, Wip.status.in_(["Posted", "Uncertain"]))).first()
    if posted:
        raise BizError("This work order has posted WIP. Cancel the WIP entries first.")
    wo.status = "Cancelled"
    posting.audit(db, user, "CANCEL", "WO", wo.id, wo.doc_no)


def close_wo(db: Session, wo: WorkOrder, user: str):
    if wo.status not in ("Released", "In Production"):
        raise BizError(f"Work order is {wo.status}; it cannot be closed.")
    pending = db.execute(select(Wip).where(Wip.wo_id == wo.id, Wip.status.in_(["Draft", "Failed", "Uncertain"]))).first()
    if pending:
        raise BizError("Finish or delete the unposted WIP entries before closing.")
    wo.status, wo.end_date = "Closed", date.today()
    posting.audit(db, user, "CLOSE", "WO", wo.id, wo.doc_no)


# ---------------------------------------------------------------- material indent / issue
def post_indent(db: Session, sap, ind: MaterialIndent, user: str) -> dict:
    marker, ops = posting.build_request_op(ind.id, ind.doc_no, ind.item_code, ind.batch, ind.qty, ind.from_whs,
                                           ind.to_whs)
    res = posting.execute(db, sap, "INDENT", ind.id, ind.doc_no, marker, ops, user)
    if res["ok"]:
        ind.sap_entry, ind.sap_num = res["docs"]["wtq"]
        ind.status = "Posted"
    else:
        ind.status = "Uncertain" if res["uncertain"] else "Failed"
    return res


def post_issue(db: Session, sap, iss: MaterialIssue, user: str) -> dict:
    """Moves the coil to where it will be processed. Same place = reservation only, nothing posted."""
    wo = iss.wo
    b = sap.batch(iss.item_code, iss.batch, iss.from_whs)
    if not b or b["on_hand"] + 1e-9 < iss.qty:
        raise BizError(f"Batch {iss.batch} has {b['on_hand'] if b else 0} t in {iss.from_whs}; issue needs {iss.qty} t.")
    iss.price = b["price"]
    same_place = iss.from_whs == iss.to_whs and (not iss.to_bin_abs or iss.from_bin_abs == iss.to_bin_abs)
    if same_place:
        iss.status = "Reserved"
        return {"ok": True, "docs": {}, "error": "", "uncertain": False}
    base = 0
    if iss.indent_id:
        ind = db.get(MaterialIndent, iss.indent_id)
        if not ind or ind.status != "Posted":
            raise BizError("The material indent is not posted to SAP yet.")
        base = ind.sap_entry
    marker, ops = posting.build_transfer_op("ISS", iss.id, iss.doc_no, iss.item_code, iss.batch, iss.qty,
                                            iss.from_whs, iss.from_bin_abs, iss.to_whs, iss.to_bin_abs,
                                            base_wtq_entry=base)
    res = posting.execute(db, sap, "ISSUE", iss.id, iss.doc_no, marker, ops, user)
    if res["ok"]:
        iss.sap_entry, iss.sap_num = res["docs"]["wtr"]
        iss.status = "Posted"
        wo.input_whs, wo.input_bin_abs, wo.input_bin_code = iss.to_whs, iss.to_bin_abs or 0, iss.to_bin_code or ""
        if iss.indent_id:
            ind = db.get(MaterialIndent, iss.indent_id)
            ind.status = "Closed"
    else:
        iss.status = "Uncertain" if res["uncertain"] else "Failed"
    return res


# ---------------------------------------------------------------- WIP
def new_wip_for(db: Session, wo: WorkOrder, user: str) -> Wip:
    if wo.status not in ("Released", "In Production"):
        raise BizError("Release the work order before entering production.")
    w = Wip(doc_no=next_no(db, "WIP"), wo_id=wo.id, wo=wo, machine_id=wo.machine_id, operator_id=wo.operator_id,
            input_item=wo.input_item, input_batch=wo.input_batch, input_whs=wo.input_whs,
            input_bin_abs=wo.input_bin_abs, input_bin_code=wo.input_bin_code, created_by=user)
    db.add(w)
    return w


def default_wip_rows(wo: WorkOrder) -> list[dict]:
    """Output lines for a new WIP, from the work order plan (pieces = what is still to make)."""
    return [{"wo_output_id": o.id, "kind": "good", "item_code": o.item_code, "item_name": o.item_name,
             "grade": o.grade, "thick": o.thick, "width": o.width, "length": o.length,
             "pcs": max(o.planned_pcs - o.done_pcs, 0) if o.planned_pcs else "", "qty": "",
             "out_whs": o.out_whs, "out_bin_abs": o.out_bin_abs, "out_bin_code": o.out_bin_code}
            for o in wo.outputs]


def set_wip_outputs(wip: Wip, rows: list[dict]):
    """Replace the output lines of a draft WIP from form rows."""
    if wip.status not in ("Draft", "Failed"):
        raise BizError(f"WIP is {wip.status}; outputs can no longer change.")
    wip.outputs.clear()
    n = 0
    for r in rows:
        item = (r.get("item_code") or "").strip()
        qty, pcs = r3(_f(r.get("qty"))), _f(r.get("pcs"))
        if not item and not qty:
            continue
        n += 1
        t, w, l = _f(r.get("thick")), _f(r.get("width")), _f(r.get("length"))
        formula = line_weight(t, w, l, pcs, settings.density) if pcs and l else 0.0
        if qty <= 0 and formula:
            qty = formula
        wip.outputs.append(WipOutput(
            line_no=n, kind=r.get("kind") or "good", wo_output_id=int(r["wo_output_id"]) if r.get("wo_output_id") else None,
            item_code=item, item_name=r.get("item_name") or "", grade=r.get("grade") or "",
            thick=t, width=w, length=l, pcs=pcs, formula_qty=formula, qty=qty,
            out_whs=(r.get("out_whs") or settings.default_output_whs).strip(),
            out_bin_abs=int(_f(r.get("out_bin_abs"))), out_bin_code=r.get("out_bin_code") or ""))


def _assign_batch_names(db: Session, sap, wip: Wip):
    todo = [o for o in wip.outputs if not o.batch_no]
    if not todo:
        return
    parent = wip.input_batch
    existing = set(sap.batch_names_like(parent))
    reserved = db.execute(select(WipOutput.batch_no).join(Wip).where(
        WipOutput.batch_no.like(parent + "%"), Wip.id != wip.id, Wip.status != "Cancelled")).scalars().all()
    existing |= {x for x in reserved if x}
    existing |= {o.batch_no for o in wip.outputs if o.batch_no}
    for o, name in zip(todo, child_batch_names(parent, len(todo), existing)):
        o.batch_no = name


def preview_wip(db: Session, sap, wip: Wip) -> dict:
    """What will be posted, without posting. Also used as the pre-post validation."""
    errors, warns = [], []
    wo = wip.wo
    if wo.status not in ("Released", "In Production"):
        errors.append(f"Work order {wo.doc_no} is {wo.status}.")
    b = sap.batch(wip.input_item, wip.input_batch, wip.input_whs)
    if not b:
        errors.append(f"Batch {wip.input_batch} not found in SAP warehouse {wip.input_whs}.")
        avail, price = 0.0, 0.0
    else:
        price = b["price"]
        avail = b["on_hand"]
        if wip.input_bin_abs:
            bins = sap.batch_bins(b["abs_entry"], wip.input_whs)
            avail = next((x["qty"] for x in bins if x["abs"] == wip.input_bin_abs), 0.0)
    whs_bins = {w["code"]: w["bins"] for w in sap.warehouses()}
    total = 0.0
    for o in wip.outputs:
        if o.qty <= 0:
            errors.append(f"Line {o.line_no}: quantity must be above zero.")
        if not o.item_code:
            errors.append(f"Line {o.line_no}: item missing.")
        if whs_bins.get(o.out_whs) and not o.out_bin_abs:
            errors.append(f"Line {o.line_no}: warehouse {o.out_whs} uses bins; pick a bin.")
        if o.out_whs not in whs_bins:
            errors.append(f"Line {o.line_no}: warehouse {o.out_whs} is not active in SAP.")
        if o.formula_qty and o.qty:
            dev = abs(o.qty - o.formula_qty) / o.formula_qty * 100
            if dev > settings.weight_warn_pct:
                warns.append(f"Line {o.line_no}: {o.qty} t is {dev:.1f}% off the formula weight {o.formula_qty} t.")
        total += o.qty
    total = r3(total)
    if not wip.outputs:
        errors.append("Enter at least one output line.")
    endcut = 0.0
    if wip.fully_used:
        endcut = r3(avail - total)
        if endcut < 0:
            errors.append(f"Outputs {total} t are more than the batch balance {avail} t.")
    elif total > avail + 1e-9:
        errors.append(f"Outputs {total} t are more than the batch balance {avail} t in this location.")
    if price <= 0 and wo.wo_type != "JOB":
        warns.append("SAP shows a zero price for this batch; outputs will be received at zero value.")
    input_qty = r3(total + max(endcut, 0))
    return {"errors": errors, "warnings": warns, "available": avail, "price": price, "outputs_total": total,
            "endcut": max(endcut, 0), "input_qty": input_qty, "value": round(input_qty * price, 2)}


def post_wip(db: Session, sap, wip: Wip, user: str) -> dict:
    if wip.status == "Posted":
        raise BizError("Already posted.")
    if wip.status == "Uncertain":
        return retry_wip(db, sap, wip, user)
    pv = preview_wip(db, sap, wip)
    if pv["errors"]:
        raise BizError(" ".join(pv["errors"]))
    if pv["endcut"] > 0:
        n = len(wip.outputs) + 1
        wip.outputs.append(WipOutput(line_no=n, kind="endcut", item_code=settings.endcut_item,
                                     item_name="Coil balance / end cut", qty=pv["endcut"],
                                     out_whs=wip.outputs[0].out_whs, out_bin_abs=wip.outputs[0].out_bin_abs,
                                     out_bin_code=wip.outputs[0].out_bin_code, grade=wip.wo.grade,
                                     thick=wip.wo.thick, width=wip.wo.width))
    wip.price = pv["price"]
    wip.input_qty = r3(sum(o.qty for o in wip.outputs))
    ok, diff = check_balance(wip.input_qty, sum(o.qty for o in wip.outputs))
    if not ok:  # cannot happen by construction; guard anyway
        raise BizError(f"Issue and receipt quantities differ by {diff} t.")
    _assign_batch_names(db, sap, wip)
    db.flush()
    return _do_post_wip(db, sap, wip, user)


def _do_post_wip(db, sap, wip, user):
    marker, ops = posting.build_wip_ops(wip)
    res = posting.execute(db, sap, "WIP", wip.id, wip.doc_no, marker, ops, user)
    if not res["ok"]:
        wip.status = "Uncertain" if res["uncertain"] else "Failed"
        wip.error = res["error"]
        return res
    wip.gi_entry, wip.gi_num = res["docs"]["gi"]
    wip.gr_entry, wip.gr_num = res["docs"]["gr"]
    wip.status, wip.error, wip.posted_at = "Posted", "", datetime.now()
    _apply_wip_to_wo(wip, +1)
    write_batch_fields(sap, wip)
    from . import program
    res["program"] = program.on_wip_posted(db, sap, wip, user)
    return res


def retry_wip(db, sap, wip, user):
    return _do_post_wip(db, sap, wip, user)


def write_batch_fields(sap, wip):
    wo, ok = wip.wo, True
    for o in wip.outputs:
        try:
            sap.set_batch_fields(o.item_code, o.batch_no, posting.batch_fields_for_output(wo, o))
        except Exception as e:  # posting stays valid; fields can be re-sent from the WIP screen
            ok = False
            wip.error = f"Posted, but batch fields not written for {o.batch_no}: {e}"
    wip.batch_fields_ok = ok
    return ok


def _apply_wip_to_wo(wip, sign):
    wo = wip.wo
    for o in wip.outputs:
        q = sign * o.qty
        wo.completed_qty = r3(wo.completed_qty + q)
        if o.kind == "good":
            wo.good_qty = r3(wo.good_qty + q)
        elif o.kind == "defective":
            wo.defective_qty = r3(wo.defective_qty + q)
        else:
            wo.scrap_qty = r3(wo.scrap_qty + q)
        if o.wo_output_id:
            wo_out = next((x for x in wo.outputs if x.id == o.wo_output_id), None)
            if wo_out:
                wo_out.done_qty = r3(wo_out.done_qty + q)
                wo_out.done_pcs = wo_out.done_pcs + sign * (o.pcs or 0)
    if sign > 0 and wo.status == "Released":
        wo.status = "In Production"


def cancel_wip(db: Session, sap, wip: Wip, user: str) -> dict:
    if wip.status != "Posted":
        raise BizError("Only a posted WIP can be cancelled.")
    for o in wip.outputs:
        b = sap.batch(o.item_code, o.batch_no, o.out_whs)
        have = b["on_hand"] if b else 0
        if o.out_bin_abs and b:
            have = next((x["qty"] for x in sap.batch_bins(b["abs_entry"], o.out_whs) if x["abs"] == o.out_bin_abs), 0)
        if have + 1e-9 < o.qty:
            raise BizError(f"Batch {o.batch_no} has only {have} t left ({o.qty} t was produced); "
                           "it has been delivered, moved or used. The WIP cannot be reversed.")
    marker, ops = posting.build_wip_cancel_ops(wip)
    res = posting.execute(db, sap, "WIP-CANCEL", wip.id, wip.doc_no, marker, ops, user)
    if res["ok"]:
        wip.rev_gi_num, wip.rev_gr_num = res["docs"]["gi"][1], res["docs"]["gr"][1]
        wip.status = "Cancelled"
        _apply_wip_to_wo(wip, -1)
        from . import program
        program.on_wip_cancelled(db, wip, user)
        posting.audit(db, user, "CANCEL", "WIP", wip.id, wip.doc_no)
    return res


# ---------------------------------------------------------------- quality
def new_quality(db: Session, wip: Wip, user: str) -> Quality:
    if wip.status != "Posted":
        raise BizError("Quality inspection is done on a posted WIP.")
    q = Quality(doc_no=next_no(db, "QC"), wip_id=wip.id, wip=wip, created_by=user)
    for o in wip.outputs:
        if o.kind == "good":
            q.lines.append(QualityLine(wip_output_id=o.id, output=o, actual_pcs=o.pcs, good_pcs=o.pcs, good_qty=o.qty))
    db.add(q)
    return q


def set_quality_lines(q: Quality, rows: dict):
    """rows: {line_id: {defective_pcs, scrap_pcs, scrap_qty, actual_pcs}}"""
    if q.status == "Posted":
        raise BizError("Quality document is already posted.")
    for ln in q.lines:
        r = rows.get(str(ln.id)) or rows.get(ln.id) or {}
        o = ln.output
        per_pc = (o.qty / o.pcs) if o.pcs else 0
        ln.actual_pcs = _f(r.get("actual_pcs"), ln.actual_pcs)
        ln.defective_pcs = _f(r.get("defective_pcs"))
        ln.scrap_pcs = _f(r.get("scrap_pcs"))
        ln.remarks = (r.get("remarks") or "")[:250]
        if per_pc:
            ln.defective_qty = r3(ln.defective_pcs * per_pc)
            ln.scrap_qty = r3(_f(r.get("scrap_qty")) or ln.scrap_pcs * per_pc)
        else:
            ln.defective_qty = r3(_f(r.get("defective_qty")))
            ln.scrap_qty = r3(_f(r.get("scrap_qty")))
        ln.good_pcs = ln.actual_pcs - ln.defective_pcs - ln.scrap_pcs
        ln.good_qty = r3(o.qty - ln.defective_qty - ln.scrap_qty)
        if ln.good_pcs < 0 or ln.good_qty < -1e-9:
            raise BizError(f"{o.batch_no}: rejected pieces/quantity are more than what was produced.")


def post_quality(db: Session, sap, q: Quality, user: str) -> dict:
    wip = q.wip
    for ln in q.lines:
        rej = ln.defective_qty + ln.scrap_qty
        if rej <= 0:
            continue
        o = ln.output
        b = sap.batch(o.item_code, o.batch_no, o.out_whs)
        if not b or b["on_hand"] + 1e-9 < rej:
            raise BizError(f"Batch {o.batch_no} has {b['on_hand'] if b else 0} t; cannot reject {rej} t.")
        names = child_batch_names(o.batch_no, 2, set(sap.batch_names_like(o.batch_no)))
        if ln.defective_qty and not ln.defective_batch:
            ln.defective_batch = names[0]
        if ln.scrap_qty and not ln.scrap_batch:
            ln.scrap_batch = names[1] if ln.defective_qty else names[0]
    marker, ops = posting.build_quality_ops(q, wip.price)
    if not ops:
        q.status = "Posted"
        for ln in q.lines:
            ln.output.qc_status = "Passed"
        return {"ok": True, "docs": {}, "error": "", "uncertain": False}
    res = posting.execute(db, sap, "QC", q.id, q.doc_no, marker, ops, user)
    if res["ok"]:
        q.gi_num, q.gr_num = res["docs"]["gi"][1], res["docs"]["gr"][1]
        q.status, q.error = "Posted", ""
        wo = wip.wo
        for ln in q.lines:
            ln.output.qc_status = "Passed" if not (ln.defective_qty or ln.scrap_qty) else "Partly rejected"
            wo.rejected_qty = r3(wo.rejected_qty + ln.defective_qty + ln.scrap_qty)
            wo.good_qty = r3(wo.good_qty - ln.defective_qty - ln.scrap_qty)
            for bn, qty, pcs in ((ln.defective_batch, ln.defective_qty, ln.defective_pcs),
                                 (ln.scrap_batch, ln.scrap_qty, ln.scrap_pcs)):
                if bn and qty:
                    try:
                        sap.set_batch_fields(settings.defective_item if bn == ln.defective_batch else settings.scrap_item,
                                             bn, {"U_Mothercoil": ln.output.batch_no[:30],
                                                  "U_CoilNo": (wo.coil_no or "")[:72]})
                    except Exception:
                        pass
    else:
        q.status, q.error = ("Uncertain" if res["uncertain"] else "Failed"), res["error"]
    return res


# ---------------------------------------------------------------- weight adjustment
def prepare_adjustment(sap, adj: WeightAdjustment):
    b = sap.batch(adj.item_code, adj.batch, adj.whs)
    if not b:
        raise BizError(f"Batch {adj.batch} not found in warehouse {adj.whs}.")
    on_hand = b["on_hand"]
    if adj.bin_abs:
        on_hand = next((x["qty"] for x in sap.batch_bins(b["abs_entry"], adj.whs) if x["abs"] == adj.bin_abs), 0)
    adj.item_name, adj.price, adj.session_qty = b["item_name"], b["price"], r3(on_hand)
    adj.diff = r3(adj.actual_qty - adj.session_qty)
    if adj.diff == 0:
        raise BizError("Actual weight equals the stock weight; nothing to adjust.")
    adj.direction = "GR" if adj.diff > 0 else "GI"


def post_adjustment(db: Session, sap, adj: WeightAdjustment, user: str) -> dict:
    if adj.status == "Posted":
        raise BizError("Already posted.")
    if adj.status != "Uncertain":
        prepare_adjustment(sap, adj)
    marker, ops = posting.build_adjust_ops(adj)
    res = posting.execute(db, sap, "ADJ", adj.id, adj.doc_no, marker, ops, user)
    if res["ok"]:
        adj.sap_entry, adj.sap_num = res["docs"][ops[0][0]]
        adj.status, adj.error = "Posted", ""
    else:
        adj.status, adj.error = ("Uncertain" if res["uncertain"] else "Failed"), res["error"]
    return res
