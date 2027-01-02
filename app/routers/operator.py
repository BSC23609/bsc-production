"""Operators receive the cutting program in their own login (instead of a printed sheet), fill in what used to be
handwritten - times, actual / good / defective pieces, scrap, remarks, packing, sticker - and submit it back.
The planner / production then checks the WIP entry and posts it to SAP as before."""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..calc import line_weight, r3
from ..config import settings
from ..db import get_db
from ..models import Operator, Wip, WipOutput
from ..security import need
from ..web import back, flash, fnum, render

router = APIRouter(prefix="/my")
TIMES = [("setting_start", "Setting start"), ("setting_end", "Setting end"),
         ("process_start", "Processing start"), ("process_end", "Processing end")]


def _mine(db, user):
    q = select(Wip).where(Wip.op_status.in_(["Sent", "Saved", "Submitted"]))
    if user.role == "operator":
        q = q.where(Wip.operator_id == (user.operator_id or -1))
    return q


def _get(db, user, wid) -> Wip:
    w = db.get(Wip, wid)
    if not w or not w.op_status or (user.role == "operator" and w.operator_id != user.operator_id):
        raise HTTPException(404, "Not found")
    return w


@router.get("")
def my_jobs(request: Request, user=Depends(need("myjobs")), db: Session = Depends(get_db)):
    rows = db.execute(_mine(db, user).order_by(Wip.op_sent_at.desc(), Wip.id.desc()).limit(200)).scalars().all()
    todo = [w for w in rows if w.op_status in ("Sent", "Saved") and w.status in ("Draft", "Failed")]
    done = [w for w in rows if w not in todo][:30]
    op = db.get(Operator, user.operator_id) if user.operator_id else None
    return render(request, "my_jobs.html", user, todo=todo, done=done, op=op)


@router.get("/{wid}")
def my_job(request: Request, wid: int, user=Depends(need("myjobs")), db: Session = Depends(get_db)):
    w = _get(db, user, wid)
    return render(request, "my_job.html", user, w=w, wo=w.wo, times=TIMES,
                  locked=w.op_status == "Submitted" or w.status not in ("Draft", "Failed"))


@router.post("/{wid}")
async def my_job_save(request: Request, wid: int, user=Depends(need("myjobs")), db: Session = Depends(get_db)):
    w = _get(db, user, wid)
    if w.op_status == "Submitted" or w.status not in ("Draft", "Failed"):
        flash(request, "This cutting program was already submitted.", "err")
        return back(f"/my/{wid}")
    f = await request.form()
    action = f.get("action") or "save"
    for key, _ in TIMES:
        setattr(w, key, (f.get(key) or "")[:20])
    w.op_remarks = (f.get("op_remarks") or "")[:500]
    goods = [o for o in w.outputs if o.kind == "good"]
    for o in goods:
        p = f"l{o.id}_"
        o.op_actual_pcs = fnum(f.get(p + "actual")) if f.get(p + "actual") not in (None, "") else None
        o.op_good_pcs = fnum(f.get(p + "good")) if f.get(p + "good") not in (None, "") else None
        o.op_def_pcs = fnum(f.get(p + "def")) if f.get(p + "def") not in (None, "") else None
        o.op_scrap_kg = fnum(f.get(p + "scrap")) if f.get(p + "scrap") not in (None, "") else None
        o.op_remarks = (f.get(p + "remarks") or "")[:120]
        o.op_packing = (f.get(p + "packing") or "")[:30]
        o.op_sticker = (f.get(p + "sticker") or "")[:30]
    if action != "submit":
        w.op_status = "Saved"
        db.commit()
        flash(request, "Saved. Submit when the job is finished.")
        return back(f"/my/{wid}")
    missing = [o.line_no for o in goods if o.op_good_pcs is None]
    if missing:
        db.rollback()
        flash(request, "Enter good pieces for every line before submitting (line " +
              ", ".join(str(x) for x in missing) + ").", "err")
        return back(f"/my/{wid}")
    # the operator's figures become the WIP output: good pieces on each line, defective pieces as extra lines
    for o in list(goods):
        o.pcs = o.op_good_pcs or 0
        o.formula_qty = line_weight(o.thick, o.width, o.length, o.pcs, settings.density) if o.length else 0.0
        if o.length:
            o.qty = o.formula_qty
        if o.op_def_pcs:
            q = line_weight(o.thick, o.width, o.length, o.op_def_pcs, settings.density) if o.length else 0.0
            w.outputs.append(WipOutput(line_no=len(w.outputs) + 1, kind="defective", wo_output_id=o.wo_output_id,
                                       item_code=o.item_code, item_name=o.item_name, grade=o.grade, thick=o.thick,
                                       width=o.width, length=o.length, pcs=o.op_def_pcs, formula_qty=q, qty=q,
                                       out_whs=o.out_whs, out_bin_abs=o.out_bin_abs, out_bin_code=o.out_bin_code))
    scrap = r3(sum((o.op_scrap_kg or 0) for o in goods) / 1000)
    note = f"Operator {user.name or user.username}: submitted {datetime.now():%d-%m-%Y %H:%M}"
    if scrap:
        note += f"; scrap {scrap:.3f} t"
    if w.op_remarks:
        note += f"; {w.op_remarks}"
    w.remarks = ((w.remarks + " | ") if w.remarks else "") + note
    w.remarks = w.remarks[:500]
    w.op_status, w.op_submitted_at, w.op_submitted_by = "Submitted", datetime.now(), user.name or user.username
    db.commit()
    flash(request, "Submitted. The planner will check it and post it to SAP.")
    return back("/my")
