"""Work orders, indent, issue, WIP, quality, weight adjustment, attachments."""
from __future__ import annotations

import os
import re
import uuid
from datetime import date
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from .. import services
from ..calc import line_weight, r3
from ..config import settings
from ..db import get_db, next_no
from ..models import (Attachment, Machine, MaterialIndent, MaterialIssue, Operator, ProcessType,
                      Quality, StopReason, WeightAdjustment, Wip, WoOutput, WoStage, WorkOrder)
from ..posting import audit
from ..sap import get_sap
from ..security import can, current_user, need
from ..web import back, flash, fint, fnum, form_rows, render

router = APIRouter()
BizError = services.BizError


def multi_types(db):
    from ..program import steps_of
    return [p for p in db.execute(select(ProcessType).where(ProcessType.active).order_by(ProcessType.seq)).scalars()
            if len(steps_of(p)) > 1]


def _masters(db):
    return dict(
        process_types=db.execute(select(ProcessType).where(ProcessType.active).order_by(ProcessType.seq)).scalars().all(),
        machines=db.execute(select(Machine).where(Machine.active).order_by(Machine.code)).scalars().all(),
        operators=db.execute(select(Operator).where(Operator.active).order_by(Operator.name)).scalars().all(),
        stop_reasons=db.execute(select(StopReason).where(StopReason.active).order_by(StopReason.name)).scalars().all(),
    )


def _attachments(db, doc_type, doc_id):
    return db.execute(select(Attachment).where(Attachment.doc_type == doc_type, Attachment.doc_id == doc_id)
                      .order_by(Attachment.id)).scalars().all()


def _posting_msg(request, res, what):
    if res["ok"]:
        nums = ", ".join(f"{ {'gi': 'Goods Issue', 'gr': 'Goods Receipt', 'wtr': 'Transfer', 'wtq': 'Transfer Request'}[k]} {v[1]}"
                         for k, v in res["docs"].items())
        flash(request, f"{what} posted to SAP{': ' + nums if nums else ''}.")
    elif res["uncertain"]:
        flash(request, f"SAP did not confirm the posting ({res['error']}). Do NOT re-enter it; use Retry, which "
                       "checks SAP first.", "warn")
    else:
        flash(request, f"SAP rejected the posting: {res['error']}", "err")


# ====================================================================== work orders
@router.get("/wo")
def wo_list(request: Request, user=Depends(current_user), db: Session = Depends(get_db)):
    st, ty, q = (request.query_params.get(k, "") for k in ("status", "type", "q"))
    s = select(WorkOrder).order_by(WorkOrder.id.desc()).limit(300)
    if st:
        s = s.where(WorkOrder.status == st)
    else:
        s = s.where(WorkOrder.status != "Ready")   # those are in Ready for production
    if ty:
        s = s.where(WorkOrder.wo_type == ty)
    if q:
        like = f"%{q}%"
        s = s.where(or_(WorkOrder.doc_no.like(like), WorkOrder.input_batch.like(like), WorkOrder.coil_no.like(like),
                        WorkOrder.card_name.like(like), WorkOrder.input_item_name.like(like),
                        WorkOrder.rfp_no.like(like), WorkOrder.stock_ref.like(like),
                        *([WorkOrder.so_num == int(q)] if q.strip().isdigit() else [])))
    return render(request, "wo_list.html", user, rows=db.execute(s).scalars().all(), status=st, type=ty, q=q)


def _wo_json(wo):
    from ..config import coil_scope
    if not wo:
        return {"wo_type": "MTS", "outputs": [], "stages": [], "scope": coil_scope("MTS", ""),
                "default_out_whs": settings.default_output_whs, "out_follows": settings.output_follows_input}
    return {
        "default_out_whs": settings.default_output_whs, "out_follows": settings.output_follows_input,
        "scope": coil_scope(wo.wo_type, wo.card_name),
        "wo_type": wo.wo_type,
        "size": {"thick": wo.thick, "width": wo.width, "grade": wo.grade},
        "input": {"item_code": wo.input_item, "item_name": wo.input_item_name, "batch": wo.input_batch,
                  "abs_entry": wo.input_batch_abs, "whs": wo.input_whs, "coil_no": wo.coil_no,
                  "mother_coil": wo.mother_coil, "heat_no": wo.heat_no, "tc_no": wo.tc_no, "grade": wo.grade,
                  "thick": wo.thick, "width": wo.width, "on_hand": wo.planned_qty},
        "bin_abs": wo.input_bin_abs, "bin_code": wo.input_bin_code, "planned_qty": wo.planned_qty,
        "so": {"entry": wo.so_entry, "num": wo.so_num, "line": wo.so_line, "card_code": wo.card_code,
               "card_name": wo.card_name} if wo.so_entry else None,
        "card_code": wo.card_code, "card_name": wo.card_name,
        "stages": [{"process_type_id": s.process_type_id, "priority": s.priority} for s in wo.stages],
        "outputs": [{c: getattr(o, c) for c in ("item_code", "item_name", "grade", "thick", "width", "length",
                                                 "planned_pcs", "planned_qty", "out_whs", "out_bin_abs", "out_bin_code", "so_line")}
                    for o in wo.outputs],
    }


@router.get("/wo/new")
@router.get("/wo/{wid}/edit")
def wo_form(request: Request, wid: int | None = None, user=Depends(need("plan")), db: Session = Depends(get_db)):
    wo = db.get(WorkOrder, wid) if wid else None
    if wo and wo.status not in ("Planning", "Ready"):
        flash(request, "A released work order cannot be changed.", "err")
        return back(f"/wo/{wo.id}")
    data = _wo_json(wo)
    if wo and wo.input_batch:   # show the coil's real balance, not the planned quantity
        try:
            b = get_sap().batch(wo.input_item, wo.input_batch, wo.input_whs)
            if b:
                data["input"]["on_hand"] = b["on_hand"]
        except Exception:
            pass
    # second-stage (SFG -> FG) shortcut: /wo/new?from_batch=..&item=..&whs=..&root=..
    qp = request.query_params
    if not wo and qp.get("from_batch"):
        b = get_sap().batch(qp.get("item", ""), qp["from_batch"], qp.get("whs", ""))
        if b:
            data["input"] = b
            data["planned_qty"] = b["on_hand"]
            data["root_wo_id"] = fint(qp.get("root"))
    from .. import program
    m = _masters(db)
    data["steps"] = {str(p.id): program.steps_of(p) for p in m["process_types"]}
    data["pt"] = str(wo.process_type_id) if wo and wo.process_type_id else ""
    data["has_program"] = bool(wo and len(program.chain(db, wo)) > 1)
    data["is_child"] = bool(wo and (wo.stage_no or 1) > 1)
    sugg_machine = None
    if wo and not wo.machine_id:   # suggest the line for step 1 of the process and this thickness
        from .masters import default_machine
        first = (wo.stage_name or (program.steps_of(wo.process_type)[0] if wo.process_type else "CTL"))
        mach = default_machine(db, first, wo.thick or 0)
        sugg_machine = mach.id if mach else None
    so_items = _so_items(db, wo)
    so_pos = next((i + 1 for i, w in enumerate(so_items) if w.id == wo.id), 0) if so_items else 0
    return render(request, "wo_form.html", user, wo=wo, data=data, so_items=so_items, sugg_machine=sugg_machine,
                  so_pos=so_pos, so_left=sum(1 for w in so_items if w.status == "Ready"), **m)


def _so_items(db, wo) -> list:
    """All items Sales pushed for this sales order (still Ready, or already made into work orders), in order."""
    if not wo or not (wo.so_num or wo.stock_ref) or (wo.status != "Ready" and not wo.rfp_no):
        return []
    key = WorkOrder.so_num == wo.so_num if wo.so_num else WorkOrder.stock_ref == wo.stock_ref
    return db.execute(select(WorkOrder).where(key, WorkOrder.status != "Cancelled",
                                              or_(WorkOrder.status == "Ready", WorkOrder.rfp_no.isnot(None)),
                                              or_(WorkOrder.stage_no.is_(None), WorkOrder.stage_no <= 1))
                      .order_by(WorkOrder.id)).scalars().all()


def order_label(wo) -> str:
    return f"SO {wo.so_num}" if wo.so_num else f"stock order {wo.stock_ref}"


def _next_in_so(db, wo):
    """After preparing one item of a sales order: the next one still waiting (after this one, else from the top).
    It gets the same process type if it still has the default one, so a whole SO is quick to prepare."""
    items = [w for w in _so_items(db, wo) if w.status == "Ready" and w.id != wo.id]
    if not items:
        return None
    nxt = next((w for w in items if w.id > wo.id), items[0])
    if wo.process_type_id and nxt.process_type_id != wo.process_type_id and nxt.process_type_id in (None, _default_pt(db)):
        nxt.process_type_id = wo.process_type_id
        db.commit()
    return nxt


def _default_pt(db):
    pt = db.execute(select(ProcessType).where(ProcessType.name == "CTL")).scalars().first()
    return pt.id if pt else None


@router.post("/wo/save")
async def wo_save(request: Request, user=Depends(need("plan")), db: Session = Depends(get_db)):
    f = await request.form()
    wo = db.get(WorkOrder, int(f["id"])) if f.get("id") else None
    if wo and wo.status not in ("Planning", "Ready"):
        flash(request, "A released work order cannot be changed.", "err")
        return back(f"/wo/{wo.id}")
    action = f.get("action") or "save"
    errs = []
    if f.get("wo_type") not in ("MTS", "MTO", "JOB", "SUB"):
        errs.append("Pick the production type.")
    waiting_prev = bool(wo and wo.root_wo_id and (wo.stage_no or 1) > 1 and not f.get("input_batch"))
    if action == "generate" and not f.get("process_type_id"):
        errs.append("Pick the process type.")
    draft_ready = bool(wo and wo.status == "Ready" and action != "generate")   # production saving its preparation
    if not waiting_prev and not draft_ready and (not f.get("input_item") or not f.get("input_batch") or not f.get("input_whs")):
        errs.append("Pick the input batch.")
    rows = [r for r in form_rows(f, "out") if r.get("item_code")]
    if not rows:
        errs.append("Add at least one output item.")
    if f.get("wo_type") == "MTO" and not f.get("so_entry"):
        errs.append("Make to Order needs a sales order line.")
    if errs:
        flash(request, " ".join(errs), "err")
        return back(f"/wo/{wo.id}/edit" if wo else "/wo/new")
    if wo is None:
        wo = WorkOrder(doc_no=next_no(db, "WO"), wo_type=f["wo_type"], input_item="", input_batch="", input_whs="",
                       plant=settings.plant, created_by=user.username)
        db.add(wo)
    wo.wo_type = f["wo_type"]
    wo.process_type_id = fint(f.get("process_type_id")) or None
    wo.machine_id = fint(f.get("machine_id")) or None
    wo.operator_id = fint(f.get("operator_id")) or None
    wo.priority = fint(f.get("priority"), 1)
    wo.input_item, wo.input_item_name = f.get("input_item") or "", (f.get("input_item_name") or "")[:200]
    wo.input_batch, wo.input_batch_abs = f.get("input_batch") or "", fint(f.get("input_batch_abs"))
    wo.input_whs = f.get("input_whs") or ""
    wo.input_bin_abs, wo.input_bin_code = fint(f.get("input_bin_abs")), f.get("input_bin_code") or ""
    for k in ("coil_no", "mother_coil", "heat_no", "tc_no", "grade"):
        setattr(wo, k, (f.get(k) or "")[:100])
    wo.thick, wo.width, wo.planned_qty = fnum(f.get("thick")), fnum(f.get("width")), fnum(f.get("planned_qty"))
    wo.card_code, wo.card_name = (f.get("card_code") or "")[:30], (f.get("card_name") or "")[:120]
    wo.so_entry, wo.so_num, wo.so_line = fint(f.get("so_entry")), fint(f.get("so_num")), fint(f.get("so_line"), -1)
    wo.root_wo_id = fint(f.get("root_wo_id")) or None
    wo.remarks = (f.get("remarks") or "")[:500]
    old_lines = {o.id: o.line_no for o in wo.outputs}   # keep the program links (process 2 points at a line)
    wo.outputs.clear()
    for i, r in enumerate(rows, start=1):
        pcs, t, w, l = fnum(r.get("planned_pcs")), fnum(r.get("thick")), fnum(r.get("width")), fnum(r.get("length"))
        qty = fnum(r.get("planned_qty")) or (line_weight(t, w, l, pcs, settings.density) if pcs and l else 0)
        wo.outputs.append(WoOutput(line_no=i, item_code=r["item_code"], item_name=r.get("item_name") or "",
                                   grade=r.get("grade") or "", thick=t, width=w, length=l, planned_pcs=pcs,
                                   planned_qty=r3(qty), out_whs=r.get("out_whs") or settings.default_output_whs,
                                   out_bin_abs=fint(r.get("out_bin_abs")), out_bin_code=r.get("out_bin_code") or "",
                                   so_line=fint(r.get("so_line")) if str(r.get("so_line") or "").strip() != "" else None))
    if old_lines and wo.id:
        db.flush()
        new_by_line = {o.line_no: o.id for o in wo.outputs}
        for ch in db.execute(select(WorkOrder).where(WorkOrder.root_wo_id == wo.id,
                                                     WorkOrder.from_output_id.in_(list(old_lines)))).scalars():
            ch.from_output_id = new_by_line.get(old_lines.get(ch.from_output_id), ch.from_output_id)
    # the stage list is no longer entered by hand: it follows the process type (and the program, if generated)
    wo.stages.clear()
    if wo.process_type_id:
        wo.stages.append(WoStage(process_type_id=wo.process_type_id, priority=wo.stage_no or 1))
    if action == "generate":
        from .. import program
        db.flush()
        rfp = wo.doc_no if wo.status == "Ready" else ""
        try:
            made = program.generate(db, wo, wo.process_type_id, f.get("pcs_mode") != "manual", user.username,
                                    p2_rows=form_rows(f, "p2"))
        except BizError as e:
            db.rollback()
            flash(request, str(e), "err")
            return back(f"/wo/{wo.id}/edit" if wo.id else "/wo/new")
        db.commit()
        msg = (f"{rfp} is now work order {wo.doc_no}" if rfp else f"Work order {wo.doc_no}") + \
              (f" (process 1: {wo.stage_name})" if made else "") + "."
        if made:
            msg += " Process 2: " + ", ".join(f"{w.doc_no} ({w.stage_name})" for w in made) + \
                   ". It takes its input automatically when process 1 is posted."
        nxt = _next_in_so(db, wo) if rfp else None
        flash(request, msg + " Fill the cutting program and press Save & print: it then goes to WIP / completion.")
        return back(f"/wo/{wo.id}/sheet" + (f"?next={nxt.id}" if nxt else ""))
    db.commit()
    if wo.status == "Ready":
        flash(request, f"{wo.doc_no} saved. It stays in Ready for production until you press Generate program.")
        if f.get("next") and (nxt := _next_in_so(db, wo)):
            return back(f"/wo/{nxt.id}/edit")
    else:
        flash(request, f"Work order {wo.doc_no} saved (Planning). Release it when the plan is final.")
    return back(f"/wo/{wo.id}")


# ====================================================================== ready for production
@router.get("/go/{code}")
def go(code: str, user=Depends(current_user)):
    """Target of the WhatsApp button (https://<app>/go/w12 or /go/s28522)."""
    from ..notify import go_target
    return back(go_target(code))


@router.get("/ready/so/{num}")
def ready_so(num: int, user=Depends(need("plan")), db: Session = Depends(get_db)):
    """Prepare a whole sales order: opens its first waiting item; Generate program moves on to the next one."""
    w = db.execute(select(WorkOrder).where(WorkOrder.so_num == num, WorkOrder.status == "Ready")
                   .order_by(WorkOrder.id)).scalars().first()
    return back(f"/wo/{w.id}/edit" if w else f"/wo?q={num}")


@router.get("/ready/stock/{ref}")
def ready_stock(ref: str, user=Depends(need("plan")), db: Session = Depends(get_db)):
    """Prepare a whole stock order, item by item (same as a sales order)."""
    w = db.execute(select(WorkOrder).where(WorkOrder.stock_ref == ref, WorkOrder.status == "Ready")
                   .order_by(WorkOrder.id)).scalars().first()
    return back(f"/wo/{w.id}/edit" if w else f"/wo?q={ref}")


@router.get("/ready")
def ready_list(request: Request, q: str = "", so: int = 0, tab: str = "", user=Depends(current_user),
               db: Session = Depends(get_db)):
    """Sales orders and stock orders pushed by Sales, waiting for Production to prepare them (two tabs)."""
    base = select(WorkOrder).where(WorkOrder.status == "Ready")
    n_stock = len(db.execute(base.where(WorkOrder.stock_ref.isnot(None))).scalars().all())
    n_so = len(db.execute(base).scalars().all()) - n_stock
    if tab not in ("so", "stock"):
        tab = "stock" if (n_stock and not n_so) else "so"
    s = base.where(WorkOrder.stock_ref.isnot(None) if tab == "stock" else WorkOrder.stock_ref.is_(None)) \
        .order_by(WorkOrder.id)
    if so:
        s = s.where(WorkOrder.so_num == so)
    if q:
        like = f"%{q}%"
        s = s.where(or_(WorkOrder.doc_no.like(like), WorkOrder.card_name.like(like), WorkOrder.remarks.like(like),
                        WorkOrder.input_batch.like(like), WorkOrder.stock_ref.like(like)))
    rows = db.execute(s).scalars().all()
    try:
        _fix_wrong_coils(db, rows)
    except Exception:
        db.rollback()
    groups: dict = {}
    for w in rows:
        g = groups.setdefault(w.so_num or w.stock_ref or 0, {"so_num": w.so_num, "stock_ref": w.stock_ref,
                                                              "card_name": w.card_name, "items": [], "tons": 0.0,
                                                              "first": w.created_at})
        g["items"].append(w)
        g["tons"] = r3(g["tons"] + (w.planned_qty or 0))
    return render(request, "ready_list.html", user, groups=list(groups.values()), q=q, count=len(rows),
                  tons=r3(sum(w.planned_qty or 0 for w in rows)), tab=tab, n_so=n_so, n_stock=n_stock)


# ====================================================================== work orders from a sales order PDF
SO_FILE_MAX = 15 * 1024 * 1024


@router.get("/wo/from-so")
def wo_from_so_form(request: Request, user=Depends(need("plan"))):
    return render(request, "wo_from_so.html", user, results=None)


def _save_so_file(db, wo_id: int, data: bytes, filename: str, username: str):
    try:
        folder = Path(settings.attachments_dir) / "WO" / str(wo_id)
        folder.mkdir(parents=True, exist_ok=True)
        name = SAFE.sub("_", os.path.basename(filename or "sales_order.pdf"))[:150]
        stored = folder / f"{uuid.uuid4().hex[:8]}_{name}"
        stored.write_bytes(data)
        db.add(Attachment(doc_type="WO", doc_id=wo_id, filename=name, stored_as=str(stored), uploaded_by=username))
    except OSError:
        pass  # the drafts matter more than the copy of the file


def _out_whs_for(so: dict, g: dict) -> str:
    """Output warehouse for a pushed SO line: a customer with its own coil warehouse (Wheels India 45) gets its
    output back there; everyone else the default output warehouse (11)."""
    from ..config import coil_whs_for
    whs, own = coil_whs_for(so.get("bill_to") or so.get("customer") or so.get("card_name"))
    if own:
        return whs
    coil = (g or {}).get("coil")
    if settings.output_follows_input and coil and coil.get("whs"):
        return coil["whs"]                     # same warehouse as the coil
    return settings.default_output_whs


def _set_coil(wo, sap, coil):
    """Put this SAP coil batch on the work order (or clear the coil when None)."""
    if not coil:
        wo.input_item = wo.input_batch = wo.input_whs = ""
        wo.input_item_name, wo.input_batch_abs, wo.input_bin_abs, wo.input_bin_code = "", 0, 0, ""
        wo.coil_no = wo.mother_coil = wo.heat_no = wo.tc_no = ""
        return
    wo.input_item, wo.input_item_name = coil["item_code"], (coil.get("item_name") or "")[:200]
    wo.input_batch, wo.input_batch_abs, wo.input_whs = coil["batch"], coil.get("abs_entry") or 0, coil["whs"]
    try:
        bins = sap.batch_bins(coil.get("abs_entry") or 0, coil["whs"])
    except Exception:
        bins = []
    if bins:
        b = max(bins, key=lambda x: x.get("qty") or 0)
        wo.input_bin_abs, wo.input_bin_code = b["abs"], b["code"]
    wo.coil_no, wo.mother_coil = (coil.get("coil_no") or "")[:100], (coil.get("mother_coil") or "")[:60]
    wo.heat_no, wo.tc_no = (coil.get("heat_no") or "")[:60], (coil.get("tc_no") or "")[:100]


def _fix_wrong_coils(db, rows) -> int:
    """Items pushed earlier whose suggested coil is not a coil of the item's size get the right coil (oldest of that
    size, customer warehouse rule applied), or none."""
    from ..calc import size_from_name, is_coil
    from ..config import coil_whs_for
    from ..so_import import pick_coil
    bad = []
    for w in rows:
        if not w.input_batch:
            continue
        t, wd, _l = size_from_name(w.input_item_name or "")
        if not is_coil({"item_name": w.input_item_name, "length": _l}) or (t and wd and (
                abs(t - (w.thick or 0)) >= 0.01 or abs(wd - (w.width or 0)) >= 0.5)) or not w.thick or not w.width:
            bad.append(w)
    if not bad:
        return 0
    sap = get_sap()
    cache: dict = {}
    for w in bad:
        whs, _own = coil_whs_for(w.card_name)
        key = (w.thick, w.width, w.grade, whs)
        if key not in cache:
            cache[key] = pick_coil(sap, w.thick or 0, w.width or 0, w.grade or "", w.planned_qty or 0, whs)[0]
        _set_coil(w, sap, cache[key])
    db.commit()
    return len(bad)


def _draft_from_group(db, sap, so: dict, g: dict, user, ctl_id: int | None) -> WorkOrder:
    coil = g["coil"]
    first_sl = next((ln["sap_line"] for ln in g["lines"] if ln.get("sap_line")), None)
    # Sales sends it; production prepares it. It becomes a work order (WO number) at Generate program.
    wo = WorkOrder(doc_no=next_no(db, "RFP"), wo_type="MTO", status="Ready", plant=settings.plant,
                   created_by=user.username, input_item="", input_batch="", input_whs="")
    if coil:
        _set_coil(wo, sap, coil)
    wo.grade, wo.thick, wo.width = g["grade"], g["thick"], g["width"]
    wo.planned_qty = r3(g["need"])
    wo.process_type_id = ctl_id
    from .masters import default_machine
    m = default_machine(db, "CTL", g["thick"])
    wo.machine_id = m.id if m else None
    if first_sl:
        wo.so_entry, wo.so_num, wo.so_line = first_sl["entry"], first_sl["num"], first_sl["line"]
        wo.card_code, wo.card_name = first_sl["card_code"][:30], first_sl["card_name"][:120]
    else:
        wo.so_num, wo.card_name = so["so_num"], so["bill_to"][:120]
    mats = ", ".join(sorted({ln["material_no"] for ln in g["lines"] if ln.get("material_no")}))
    bits = [f"From {so['so_ref']}", f"PO {so['po_no']}" if so["po_no"] else "",
            f"Exec {so['executive']}" if so["executive"] else "",
            f"Ship to {so['ship_to']}" if so["ship_to"] and so["ship_to"] != so["bill_to"] else "",
            f"Material No {mats}" if mats else "",
            "SO lines " + ", ".join(str(ln["sno"]) for ln in g["lines"])]
    wo.remarks = " · ".join(b for b in bits if b)[:500]
    db.add(wo)
    for i, ln in enumerate(g["lines"], start=1):
        it = ln.get("item") or {}
        wo.outputs.append(WoOutput(line_no=i, item_code=it.get("code", ""), item_name=(it.get("name") or ln["description"])[:200],
                                   grade=ln["grade"], thick=ln["thick"], width=ln["width"], length=ln["length"],
                                   planned_pcs=ln["pcs"], planned_qty=r3(ln["qty"]),
                                   out_whs=_out_whs_for(so, g),
                                   so_line=(ln.get("sap_line") or {}).get("line")))
    if ctl_id:
        wo.stages.append(WoStage(process_type_id=ctl_id, priority=1))
    return wo


def make_drafts(db, sap, so: dict, user, how: str, file: tuple | None = None) -> dict:
    """Plan and create the draft work orders for one sales order (from a PDF or from SAP). Caller commits."""
    from ..so_import import plan_drafts
    ctl = db.execute(select(ProcessType).where(ProcessType.code == "CTL")).scalar_one_or_none()
    plan = plan_drafts(sap, so, settings.density, settings.weight_warn_pct)
    drafts = []
    for g in plan["groups"]:
        wo = _draft_from_group(db, sap, so, g, user, ctl.id if ctl else None)
        db.flush()
        if file:
            _save_so_file(db, wo.id, file[0], file[1], user.username)
        audit(db, user.username, "CREATE_FROM_SO", "WO", wo.id, f"{so['so_ref']} ({how})")
        checks = []
        if not g["coil"] and g.get("split"):
            checks.append("Stock coils do not cover these pieces: pick another coil when it arrives.")
        elif not g["coil"]:
            checks.append(f"No {g['thick']:g} x {g['width']:g} {g['grade']} coil in stock: pick the input coil.")
        elif g["coil_short"]:
            checks.append(f"Picked coil has {g['coil_short']:.3f} t less than needed: plan a second coil.")
        if g.get("split"):
            checks.append("The order needs more than one coil, so it was shared over several drafts (one per coil). "
                          "Check the pieces on each.")
        elif g["coil_count"] > 1:
            checks.append(f"{g['coil_count']} matching coils in stock; the oldest (FIFO) that covers the order was picked.")
        for ln in g["lines"]:
            if not ln.get("item"):
                checks.append(f"SO line {ln['sno']}: no SAP item named \"{ln['description']}\"; pick the output item.")
            if ln.get("warn"):
                checks.append(f"SO line {ln['sno']}: {ln['warn']}.")
            if not ln["pcs"]:
                checks.append(f"SO line {ln['sno']}: no piece count on the order; enter the pieces.")
        if not wo.so_entry:
            checks.append("SAP sales order not found: link it before release.")
        checks.append("Pick the output bin for each line.")
        drafts.append({"wo": wo, "group": g, "checks": checks})
    return {"drafts": drafts, "skipped": plan["skipped"], "sap_found": plan["sap_found"]}


@router.post("/wo/from-so")
async def wo_from_so(request: Request, files: list[UploadFile] = File(...),
                     user=Depends(need("plan")), db: Session = Depends(get_db)):
    from starlette.concurrency import run_in_threadpool

    from ..so_import import SoReadError, read_document
    form = await request.form()
    again = form.get("again") == "on"
    sap = get_sap()
    results = []
    for up in files[:10]:
        data = await up.read()
        res = {"file": up.filename, "error": "", "so": None, "drafts": [], "skipped": [], "existing": [],
               "how": ""}
        results.append(res)
        if not data:
            res["error"] = "Empty file."
            continue
        if len(data) > SO_FILE_MAX:
            res["error"] = "File is over 15 MB."
            continue
        try:
            so, how = await run_in_threadpool(read_document, data, up.filename or "")
        except SoReadError as e:
            res["error"] = str(e)
            continue
        res["so"], res["how"] = so, how
        existing = []
        if so["so_num"]:
            existing = db.execute(select(WorkOrder).where(
                or_(WorkOrder.so_num == so["so_num"], WorkOrder.remarks.like(f"From {so['so_ref']}%")),
                WorkOrder.status != "Cancelled")).scalars().all()
        if existing and not again:
            res["existing"] = existing
            continue
        plan = make_drafts(db, sap, so, user, how, (data, up.filename or "sales_order.pdf"))
        res.update(plan)
        db.commit()
        from .. import notify
        res["notified"] = notify.notify_push(db, so, res["drafts"], notify.base_url_of(request), user.name,
                                             "SO upload")
        db.commit()
    return render(request, "wo_from_so.html", user, results=results, multi_types=multi_types(db))


@router.post("/wo/{wid}/program")
async def wo_program(wid: int, request: Request, user=Depends(need("plan")), db: Session = Depends(get_db)):
    """Generate program: make the process 2.. work orders from this one (process 1)."""
    from .. import program
    wo = db.get(WorkOrder, wid) or _404()
    f = await request.form()
    try:
        made = program.generate(db, wo, fint(f.get("process_type_id")), f.get("pcs") != "manual", user.username,
                                replace=f.get("replace") == "1")
        db.commit()
        flash(request, f"Program made: {wo.doc_no} is process 1 ({wo.stage_name}); "
                       + ", ".join(f"{w.doc_no} is process {w.stage_no} ({w.stage_name})" for w in made)
                       + ". They take their input automatically when the previous process is posted.")
    except BizError as e:
        db.rollback()
        flash(request, str(e), "err")
    return back(f.get("back") or f"/wo/{wid}")


@router.get("/wo/{wid}")
def wo_view(wid: int, request: Request, user=Depends(current_user), db: Session = Depends(get_db)):
    wo = db.get(WorkOrder, wid) or _404()
    wips = db.execute(select(Wip).where(Wip.wo_id == wid).order_by(Wip.id)).scalars().all()
    issues = db.execute(select(MaterialIssue).where(MaterialIssue.wo_id == wid).order_by(MaterialIssue.id)).scalars().all()
    indents = db.execute(select(MaterialIndent).where(MaterialIndent.wo_id == wid)
                         .order_by(MaterialIndent.id)).scalars().all()
    children = db.execute(select(WorkOrder).where(WorkOrder.root_wo_id == wid)).scalars().all()
    root = db.get(WorkOrder, wo.root_wo_id) if wo.root_wo_id else None
    stock = None
    if wo.input_batch:
        try:
            stock = get_sap().batch(wo.input_item, wo.input_batch, wo.input_whs)
        except Exception as e:
            flash(request, f"Could not read SAP stock: {e}", "warn")
    from .. import program
    prog = program.chain(db, wo)
    multi = multi_types(db)
    return render(request, "wo_view.html", user, wo=wo, wips=wips, issues=issues, indents=indents, stock=stock,
                  children=children, root=root, files=_attachments(db, "WO", wid), prog=prog if len(prog) > 1 else [],
                  multi_types=multi, waiting=program.waiting(wo))


def _404():
    raise HTTPException(404, "Not found")


# ====================================================================== cutting program (after Generate program)
OP_TYPES = ["Cut to Length", "Sheet to Sheet", "Slitting", "Fold Back", "Recoiling", "NCTL"]
COLOURS = ["NOCOLOR (BSC)", "DARK BLUE", "RED", "GREEN", "YELLOW", "WHITE", "BLACK"]


def _first_step(wo) -> str:
    from .. import program
    return wo.stage_name or (program.steps_of(wo.process_type)[0] if wo.process_type else "CTL")


def default_op_type(step: str) -> str:
    s = (step or "").upper()
    if "SHEAR" in s or "BLANK" in s:
        return "Sheet to Sheet"
    if "NCTL" in s:
        return "NCTL"
    if "SLIT" in s:
        return "Slitting"
    if "FOLD" in s:
        return "Fold Back"
    if "RECOIL" in s:
        return "Recoiling"
    return "Cut to Length"


def _sheet_defaults(db, wo):
    """Fill the empty sheet fields the first time: operation from the process, location, colour, vendor."""
    if not wo.op_type:
        wo.op_type = default_op_type(_first_step(wo))
    if not wo.location:
        wo.location = (wo.card_name or "")[:60] if wo.wo_type == "JOB" and wo.card_name else "MDS-OWN"
    if not wo.colour:
        wo.colour = "NOCOLOR (BSC)"
    if wo.wo_type == "JOB" and not wo.vendor_code:
        wo.vendor_code, wo.vendor_name = wo.card_code, wo.card_name
    if not wo.machine_id:
        from .masters import default_machine
        m = default_machine(db, _first_step(wo), wo.thick or 0)
        wo.machine_id = m.id if m else None


def _open_wip(db, wo):
    from ..models import Wip
    return db.execute(select(Wip).where(Wip.wo_id == wo.id, Wip.status.in_(("Draft", "Failed")))
                      .order_by(Wip.id.desc())).scalars().first()


@router.get("/wo/{wid}/sheet")
def program_sheet(request: Request, wid: int, next: int = 0, user=Depends(need("plan")),
                  db: Session = Depends(get_db)):
    wo = db.get(WorkOrder, wid) or _404()
    if wo.status == "Ready":
        flash(request, "Press Generate program first.", "err")
        return back(f"/wo/{wid}/edit")
    _sheet_defaults(db, wo)
    db.commit()
    on_hand = None
    try:
        b = get_sap().batch(wo.input_item, wo.input_batch, wo.input_whs) if wo.input_batch else None
        on_hand = b["on_hand"] if b else None
    except Exception:
        pass
    nxt = db.get(WorkOrder, next) if next else None
    return render(request, "program_sheet.html", user, wo=wo, on_hand=on_hand, nxt=nxt, op_types=OP_TYPES,
                  colours=COLOURS, wip=_open_wip(db, wo), **_masters(db))


@router.post("/wo/{wid}/sheet")
async def program_sheet_save(request: Request, wid: int, user=Depends(need("plan")), db: Session = Depends(get_db)):
    from datetime import datetime
    wo = db.get(WorkOrder, wid) or _404()
    f = await request.form()
    nxt = fint(f.get("next"))
    q = f"?next={nxt}" if nxt else ""
    wo.machine_id = fint(f.get("machine_id")) or None
    wo.operator_id = fint(f.get("operator_id")) or None
    wo.op_type = (f.get("op_type") or "")[:40]
    wo.location = (f.get("location") or "")[:60]
    wo.vendor_code, wo.vendor_name = (f.get("vendor_code") or "")[:30], (f.get("vendor_name") or "")[:120]
    wo.painting, wo.printing = f.get("painting") == "Y", f.get("printing") == "Y"
    wo.colour = (f.get("colour") or "")[:40]
    wo.prog_remarks = (f.get("prog_remarks") or "")[:250]
    action = f.get("action")
    if action not in ("print", "send"):
        db.commit()
        flash(request, "Cutting program saved.")
        return back(f"/wo/{wid}/sheet{q}")
    if action == "send":
        from ..models import User
        if not wo.operator_id:
            flash(request, "Choose the operator to send the cutting program to.", "err")
            db.commit()
            return back(f"/wo/{wid}/sheet{q}")
        login = db.execute(select(User).where(User.operator_id == wo.operator_id, User.active)).scalars().first()
        if not login:
            flash(request, f"{wo.operator.name if wo.operator else 'This operator'} has no login yet. Admin → Users: "
                           "add a user with role Operator and link it to this operator, then send again.", "err")
            db.commit()
            return back(f"/wo/{wid}/sheet{q}")
    if not wo.prog_no:
        wo.prog_no = "BSCQMS-PRD-" + next_no(db, "CTP")
    wo.prog_at, wo.prog_by = datetime.now(), user.name or user.username
    try:   # printed = handed to the machine: release it and open the WIP entry (status Execute)
        if wo.status == "Planning":
            services.release_wo(db, get_sap(), wo, user.username)
        if wo.status in ("Released", "In Production") and not _open_wip(db, wo):
            wip = services.new_wip_for(db, wo, user.username)
            services.set_wip_outputs(wip, services.default_wip_rows(wo))
    except BizError as e:
        db.rollback()
        flash(request, f"Not {'sent' if action == 'send' else 'printed'}: {e}", "err")
        return back(f"/wo/{wid}/sheet{q}")
    if action == "send":
        db.flush()
        wip = _open_wip(db, wo)
        if wip:
            wip.operator_id, wip.machine_id = wo.operator_id, wo.machine_id or wip.machine_id
            wip.op_status, wip.op_sent_at, wip.op_sent_by = "Sent", datetime.now(), user.name or user.username
        db.commit()
        flash(request, f"Cutting program {wo.prog_no} sent to {wo.operator.name if wo.operator else 'the operator'}. "
                       "It comes back here when the operator submits it.")
        return back(f"/wip?sent={wip.id}" if wip else "/wip")
    db.commit()
    return back(f"/wo/{wid}/sheet/print?auto=1" + (f"&next={nxt}" if nxt else ""))


@router.get("/wo/{wid}/sheet/print")
def program_print(request: Request, wid: int, auto: int = 0, next: int = 0, user=Depends(current_user),
                  db: Session = Depends(get_db)):
    from datetime import datetime
    wo = db.get(WorkOrder, wid) or _404()
    on_hand = None
    try:
        b = get_sap().batch(wo.input_item, wo.input_batch, wo.input_whs) if wo.input_batch else None
        on_hand = b["on_hand"] if b else None
    except Exception:
        pass
    nxt = db.get(WorkOrder, next) if next else None
    return render(request, "print_program.html", user, wo=wo, on_hand=on_hand, wip=_open_wip(db, wo), auto=auto,
                  nxt=nxt, printed=datetime.now())


@router.post("/wo/{wid}/{action}")
def wo_action(wid: int, action: str, request: Request, user=Depends(current_user), db: Session = Depends(get_db)):
    wo = db.get(WorkOrder, wid) or _404()
    if not can(user, "plan"):
        raise HTTPException(403)
    try:
        if action == "release":
            services.release_wo(db, get_sap(), wo, user.username)
            msg = f"{wo.doc_no} released. The plan is now locked."
        elif action == "cancel":
            services.cancel_wo(db, wo, user.username)
            msg = f"{wo.doc_no} cancelled."
        elif action == "close":
            services.close_wo(db, wo, user.username)
            msg = f"{wo.doc_no} closed."
        else:
            raise HTTPException(404)
        db.commit()
        flash(request, msg)
    except BizError as e:
        db.rollback()
        flash(request, str(e), "err")
    return back(f"/wo/{wid}")


# ====================================================================== indent (job work) and issue
@router.get("/indent/new")
def indent_form(request: Request, wo: int, user=Depends(need("issue")), db: Session = Depends(get_db)):
    w = db.get(WorkOrder, wo) or _404()
    return render(request, "indent_form.html", user, wo=w)


@router.post("/indent/save")
async def indent_save(request: Request, user=Depends(need("issue")), db: Session = Depends(get_db)):
    f = await request.form()
    wo = db.get(WorkOrder, fint(f.get("wo_id"))) or _404()
    if wo.status not in ("Released", "In Production"):
        flash(request, "Release the work order first.", "err")
        return back(f"/wo/{wo.id}")
    qty, to_whs = fnum(f.get("qty")), (f.get("to_whs") or "").strip()
    if qty <= 0 or not to_whs:
        flash(request, "Quantity and destination warehouse are required.", "err")
        return back(f"/indent/new?wo={wo.id}")
    ind = MaterialIndent(doc_no=next_no(db, "IND"), wo_id=wo.id, wo=wo, item_code=wo.input_item,
                         batch=wo.input_batch, from_whs=wo.input_whs, to_whs=to_whs, qty=r3(qty),
                         remarks=(f.get("remarks") or "")[:250], created_by=user.username)
    db.add(ind)
    db.flush()
    res = services.post_indent(db, get_sap(), ind, user.username)
    db.commit()
    _posting_msg(request, res, f"Indent {ind.doc_no}")
    return back(f"/wo/{wo.id}")


@router.get("/indent/{iid}")
def indent_view(iid: int, request: Request, user=Depends(current_user), db: Session = Depends(get_db)):
    ind = db.get(MaterialIndent, iid) or _404()
    return back(f"/wo/{ind.wo_id}")


@router.get("/issue/new")
def issue_form(request: Request, wo: int, user=Depends(need("issue")), db: Session = Depends(get_db)):
    w = db.get(WorkOrder, wo) or _404()
    indents = db.execute(select(MaterialIndent).where(MaterialIndent.wo_id == wo, MaterialIndent.status == "Posted")
                         ).scalars().all()
    stock = get_sap().batch(w.input_item, w.input_batch, w.input_whs)
    return render(request, "issue_form.html", user, wo=w, indents=indents, stock=stock)


@router.post("/issue/save")
async def issue_save(request: Request, user=Depends(need("issue")), db: Session = Depends(get_db)):
    f = await request.form()
    wo = db.get(WorkOrder, fint(f.get("wo_id"))) or _404()
    if wo.status not in ("Released", "In Production"):
        flash(request, "Release the work order first.", "err")
        return back(f"/wo/{wo.id}")
    ind = db.get(MaterialIndent, fint(f.get("indent_id"))) if f.get("indent_id") else None
    to_whs = (f.get("to_whs") or (ind.to_whs if ind else wo.input_whs)).strip()
    iss = MaterialIssue(doc_no=next_no(db, "ISS"), wo_id=wo.id, wo=wo, indent_id=ind.id if ind else None,
                        item_code=wo.input_item, batch=wo.input_batch, from_whs=wo.input_whs,
                        from_bin_abs=wo.input_bin_abs, from_bin_code=wo.input_bin_code, to_whs=to_whs,
                        to_bin_abs=fint(f.get("to_bin_abs")), to_bin_code=f.get("to_bin_code") or "",
                        qty=r3(fnum(f.get("qty"))), remarks=(f.get("remarks") or "")[:250], created_by=user.username)
    if iss.qty <= 0:
        flash(request, "Enter the quantity to issue.", "err")
        return back(f"/issue/new?wo={wo.id}")
    db.add(iss)
    db.flush()
    try:
        res = services.post_issue(db, get_sap(), iss, user.username)
        db.commit()
    except BizError as e:
        db.rollback()
        flash(request, str(e), "err")
        return back(f"/issue/new?wo={wo.id}")
    if iss.status == "Reserved":
        flash(request, f"{iss.doc_no}: batch {iss.batch} reserved for {wo.doc_no} (no SAP posting, location unchanged).")
    else:
        _posting_msg(request, res, f"Issue {iss.doc_no}")
    return back(f"/wo/{wo.id}")


@router.get("/issue/{iid}")
def issue_view(iid: int, request: Request, user=Depends(current_user), db: Session = Depends(get_db)):
    iss = db.get(MaterialIssue, iid) or _404()
    return back(f"/wo/{iss.wo_id}")


# ====================================================================== WIP
@router.get("/wip")
def wip_list(request: Request, user=Depends(current_user), db: Session = Depends(get_db)):
    st, q = request.query_params.get("status", ""), request.query_params.get("q", "")
    s = select(Wip).order_by(Wip.id.desc()).limit(300)
    if st:
        s = s.where(Wip.status == st)
    if q:
        like = f"%{q}%"
        s = s.where(or_(Wip.doc_no.like(like), Wip.input_batch.like(like)))
    new = fint(request.query_params.get("new"))
    sent = fint(request.query_params.get("sent"))
    if sent:
        new = sent
    elif new:
        flash(request, "Cutting program printed. It is waiting here with status Execute: open it to enter the actual "
                       "quantities and post to SAP.")
    return render(request, "wip_list.html", user, rows=db.execute(s).scalars().all(), status=st, q=q, new=new)


@router.post("/wip/new")
def wip_new(request: Request, wo: int, user=Depends(need("wip")), db: Session = Depends(get_db)):
    w = db.get(WorkOrder, wo) or _404()
    try:
        wip = services.new_wip_for(db, w, user.username)
        services.set_wip_outputs(wip, services.default_wip_rows(w))
        db.commit()
    except BizError as e:
        db.rollback()
        flash(request, str(e), "err")
        return back(f"/wo/{wo}")
    return back(f"/wip/{wip.id}/edit")


@router.get("/wip/{wid}/edit")
def wip_form(wid: int, request: Request, user=Depends(need("wip")), db: Session = Depends(get_db)):
    wip = db.get(Wip, wid) or _404()
    if wip.status not in ("Draft", "Failed"):
        return back(f"/wip/{wid}")
    blank0 = lambda v: "" if v in (0, 0.0, None) else v  # noqa: E731
    data = {"outputs": [{c: (blank0(getattr(o, c)) if c in ("thick", "width", "length", "pcs", "qty") else getattr(o, c))
                         for c in ("wo_output_id", "kind", "item_code", "item_name", "grade", "thick", "width", "length",
                                   "pcs", "qty", "out_whs", "out_bin_abs", "out_bin_code")}
                        for o in wip.outputs if o.kind != "endcut"],
            "density": settings.density, "scrap_item": settings.scrap_item, "defective_item": settings.defective_item}
    pv = None
    try:
        pv = services.preview_wip(db, get_sap(), wip)
    except Exception as e:
        flash(request, f"Could not read SAP: {e}", "warn")
    return render(request, "wip_form.html", user, wip=wip, wo=wip.wo, data=data, pv=pv, **_masters(db))


TIME_FIELDS = ("machine_start", "setting_start", "setting_end", "process_start", "process_end", "machine_end",
               "breakdown_start", "breakdown_end")


@router.post("/wip/{wid}/save")
async def wip_save(wid: int, request: Request, user=Depends(need("wip")), db: Session = Depends(get_db)):
    wip = db.get(Wip, wid) or _404()
    f = await request.form()
    try:
        wip.wip_date = date.fromisoformat(f.get("wip_date")) if f.get("wip_date") else date.today()
        wip.machine_id = fint(f.get("machine_id")) or None
        wip.operator_id = fint(f.get("operator_id")) or None
        wip.stop_reason_id = fint(f.get("stop_reason_id")) or None
        wip.shift = (f.get("shift") or "")[:10]
        for k in TIME_FIELDS:
            setattr(wip, k, (f.get(k) or "")[:20])
        wip.fully_used = f.get("fully_used") == "on"
        wip.remarks = (f.get("remarks") or "")[:500]
        services.set_wip_outputs(wip, form_rows(f, "out"))
        if wip.status == "Failed":
            wip.status = "Draft"
        db.commit()  # the draft is kept even if posting is refused below
        if f.get("action") == "post":
            res = services.post_wip(db, get_sap(), wip, user.username)
            db.commit()
            _posting_msg(request, res, f"WIP {wip.doc_no}")
            return back(f"/wip/{wid}")
        flash(request, "Draft saved. Check the preview, then Post to SAP.")
    except BizError as e:
        db.rollback()
        flash(request, str(e), "err")
    except ValueError as e:
        db.rollback()
        flash(request, f"Check the entries: {e}", "err")
    return back(f"/wip/{wid}/edit")


@router.get("/wip/{wid}")
def wip_view(wid: int, request: Request, user=Depends(current_user), db: Session = Depends(get_db)):
    wip = db.get(Wip, wid) or _404()
    if wip.status in ("Draft", "Failed") and can(user, "wip"):
        return back(f"/wip/{wid}/edit")
    qcs = db.execute(select(Quality).where(Quality.wip_id == wid)).scalars().all()
    return render(request, "wip_view.html", user, wip=wip, wo=wip.wo, qcs=qcs, files=_attachments(db, "WIP", wid))


@router.post("/wip/{wid}/{action}")
def wip_action(wid: int, action: str, request: Request, user=Depends(current_user), db: Session = Depends(get_db)):
    wip = db.get(Wip, wid) or _404()
    sap = get_sap()
    try:
        if action == "retry":
            if not can(user, "wip") and not can(user, "postings"):
                raise HTTPException(403)
            res = services.post_wip(db, sap, wip, user.username)
            db.commit()
            _posting_msg(request, res, f"WIP {wip.doc_no}")
        elif action == "cancel":
            if not can(user, "wip_cancel"):
                raise HTTPException(403)
            res = services.cancel_wip(db, sap, wip, user.username)
            db.commit()
            _posting_msg(request, res, f"Reversal of {wip.doc_no}")
        elif action == "batch-fields":
            ok = services.write_batch_fields(sap, wip)
            db.commit()
            flash(request, "Batch fields written to SAP." if ok else wip.error, "ok" if ok else "err")
        elif action == "delete":
            if wip.status not in ("Draft", "Failed") or not can(user, "wip"):
                raise BizError("Only an unposted draft can be deleted.")
            woid = wip.wo_id
            audit(db, user.username, "DELETE", "WIP", wip.id, wip.doc_no)
            db.delete(wip)
            db.commit()
            flash(request, "Draft deleted.")
            return back(f"/wo/{woid}")
        else:
            raise HTTPException(404)
    except BizError as e:
        db.rollback()
        flash(request, str(e), "err")
    return back(f"/wip/{wid}")


# ====================================================================== quality
@router.get("/quality")
def quality_list(request: Request, user=Depends(current_user), db: Session = Depends(get_db)):
    return back("/wip")   # Quality inspection removed from the app (PRD-22); old documents stay viewable by number


def _quality_list_unused(request: Request, user=Depends(current_user), db: Session = Depends(get_db)):
    done = select(Quality.wip_id).where(Quality.status == "Posted")
    pending = db.execute(select(Wip).where(Wip.status == "Posted", ~Wip.id.in_(done)).order_by(Wip.id.desc())
                         .limit(200)).scalars().all()
    docs = db.execute(select(Quality).order_by(Quality.id.desc()).limit(200)).scalars().all()
    return render(request, "quality_list.html", user, pending=pending, docs=docs)


@router.post("/quality/new")
def quality_new(request: Request, wip: int, user=Depends(need("quality")), db: Session = Depends(get_db)):
    flash(request, "Quality inspection is not used in this app.", "err")
    return back(f"/wip/{wip}")
    w = db.get(Wip, wip) or _404()
    existing = db.execute(select(Quality).where(Quality.wip_id == wip, Quality.status != "Posted")).scalar_one_or_none()
    if existing:
        return back(f"/quality/{existing.id}")
    try:
        q = services.new_quality(db, w, user.username)
        db.commit()
    except BizError as e:
        db.rollback()
        flash(request, str(e), "err")
        return back(f"/wip/{wip}")
    return back(f"/quality/{q.id}")


@router.get("/quality/{qid}")
def quality_view(qid: int, request: Request, user=Depends(current_user), db: Session = Depends(get_db)):
    q = db.get(Quality, qid) or _404()
    return render(request, "quality_form.html", user, q=q, wip=q.wip, files=_attachments(db, "QC", qid))


@router.post("/quality/{qid}/save")
async def quality_save(qid: int, request: Request, user=Depends(need("quality")), db: Session = Depends(get_db)):
    q = db.get(Quality, qid) or _404()
    f = await request.form()
    rows = {r.get("id"): r for r in form_rows(f, "ln")}
    try:
        q.remarks = (f.get("remarks") or "")[:500]
        services.set_quality_lines(q, rows)
        db.commit()  # keep the entries even if posting is refused
        if f.get("action") == "post":
            res = services.post_quality(db, get_sap(), q, user.username)
            db.commit()
            _posting_msg(request, res, f"Quality {q.doc_no}")
        else:
            db.commit()
            flash(request, "Saved.")
    except BizError as e:
        db.rollback()
        flash(request, str(e), "err")
    return back(f"/quality/{qid}")


# ====================================================================== weight adjustment
@router.get("/adjust")
def adjust_list(request: Request, user=Depends(current_user), db: Session = Depends(get_db)):
    rows = db.execute(select(WeightAdjustment).order_by(WeightAdjustment.id.desc()).limit(300)).scalars().all()
    return render(request, "adjust_list.html", user, rows=rows)


@router.get("/adjust/new")
def adjust_form(request: Request, user=Depends(need("adjust"))):
    return render(request, "adjust_form.html", user)


@router.post("/adjust/save")
async def adjust_save(request: Request, user=Depends(need("adjust")), db: Session = Depends(get_db)):
    f = await request.form()
    if not f.get("item_code") or not f.get("batch") or fnum(f.get("actual_qty")) <= 0:
        flash(request, "Pick the batch and enter the weighment weight.", "err")
        return back("/adjust/new")
    adj = WeightAdjustment(doc_no=next_no(db, "ADJ"), item_code=f["item_code"], batch=f["batch"], whs=f["whs"],
                           bin_abs=fint(f.get("bin_abs")), bin_code=f.get("bin_code") or "",
                           actual_qty=r3(fnum(f.get("actual_qty"))), reason=(f.get("reason") or "")[:250],
                           created_by=user.username)
    db.add(adj)
    db.flush()
    try:
        res = services.post_adjustment(db, get_sap(), adj, user.username)
        db.commit()
        _posting_msg(request, res, f"Adjustment {adj.doc_no} ({adj.direction} {abs(adj.diff)} t)")
    except BizError as e:
        db.rollback()
        flash(request, str(e), "err")
        return back("/adjust/new")
    return back("/adjust")


@router.get("/adjust/{aid}")
def adjust_view(aid: int, request: Request, user=Depends(current_user), db: Session = Depends(get_db)):
    return back("/adjust")


# ====================================================================== attachments
SAFE = re.compile(r"[^A-Za-z0-9._ -]")


@router.post("/attach/{doc_type}/{doc_id}")
async def attach(doc_type: str, doc_id: int, request: Request, file: UploadFile = File(...),
                 user=Depends(current_user), db: Session = Depends(get_db)):
    if doc_type not in ("WO", "WIP", "QC"):
        raise HTTPException(404)
    folder = Path(settings.attachments_dir) / doc_type / str(doc_id)
    folder.mkdir(parents=True, exist_ok=True)
    name = SAFE.sub("_", os.path.basename(file.filename or "file"))[:150]
    stored = folder / f"{uuid.uuid4().hex[:8]}_{name}"
    data = await file.read()
    if len(data) > 25 * 1024 * 1024:
        flash(request, "File is over 25 MB.", "err")
    else:
        stored.write_bytes(data)
        db.add(Attachment(doc_type=doc_type, doc_id=doc_id, filename=name, stored_as=str(stored),
                          uploaded_by=user.username))
        db.commit()
        flash(request, f"Attached {name}.")
    return back(request.headers.get("referer") or "/")


@router.get("/attach/file/{aid}")
def attach_get(aid: int, user=Depends(current_user), db: Session = Depends(get_db)):
    a = db.get(Attachment, aid) or _404()
    return FileResponse(a.stored_as, filename=a.filename)

