"""Shop-floor screens for operators on a tablet: machine -> job -> big-button production entry."""
from __future__ import annotations

from datetime import date, datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import services
from ..calc import line_weight, r3
from ..config import settings
from ..db import get_db
from ..errors import BizError
from ..models import Machine, Operator, StopReason, Wip, WorkOrder
from ..sap import get_sap
from ..security import need
from ..web import back, flash, fnum, fint, render

router = APIRouter(prefix="/floor")
OPEN = ("Released", "In Production")
STAMPS = {
    "setting_start": "Setting started", "setting_end": "Setting done",
    "process_start": "Cutting started", "process_end": "Cutting done",
    "breakdown_start": "Breakdown started", "breakdown_end": "Breakdown over",
}


def _404():
    raise HTTPException(404, "Not found")


@router.get("")
def floor_home(request: Request, user=Depends(need("wip")), db: Session = Depends(get_db)):
    machines = db.execute(select(Machine).where(Machine.active).order_by(Machine.code)).scalars().all()
    counts = dict(db.execute(select(WorkOrder.machine_id, func.count()).where(WorkOrder.status.in_(OPEN))
                             .group_by(WorkOrder.machine_id)).all())
    drafts = dict(db.execute(select(Wip.machine_id, func.count()).where(Wip.status.in_(["Draft", "Failed"]))
                             .group_by(Wip.machine_id)).all())
    return render(request, "floor_home.html", user, machines=machines, counts=counts, drafts=drafts,
                  unassigned=counts.get(None, 0))


@router.get("/m/{mid}")
def floor_machine(mid: int, request: Request, user=Depends(need("wip")), db: Session = Depends(get_db)):
    m = db.get(Machine, mid) if mid else None
    q = select(WorkOrder).where(WorkOrder.status.in_(OPEN)).order_by(WorkOrder.priority, WorkOrder.id)
    q = q.where(WorkOrder.machine_id == mid) if mid else q.where(WorkOrder.machine_id.is_(None))
    jobs = db.execute(q).scalars().all()
    open_wip = {w.wo_id: w for w in db.execute(select(Wip).where(Wip.status.in_(["Draft", "Failed", "Uncertain"])))
                .scalars().all()}
    return render(request, "floor_jobs.html", user, machine=m, jobs=jobs, open_wip=open_wip)


@router.post("/start/{wid}")
def floor_start(wid: int, request: Request, user=Depends(need("wip")), db: Session = Depends(get_db)):
    """Resume this job's open entry, or start a new one from the work order plan."""
    wo = db.get(WorkOrder, wid) or _404()
    w = db.execute(select(Wip).where(Wip.wo_id == wid, Wip.status.in_(["Draft", "Failed", "Uncertain"]))
                   .order_by(Wip.id.desc())).scalars().first()
    if w is None:
        try:
            w = services.new_wip_for(db, wo, user.username)
            rows = services.default_wip_rows(wo)
            for r in rows:   # operators count what they actually cut; never pre-fill the plan
                r["pcs"] = ""
            services.set_wip_outputs(w, rows)
            w.machine_start = datetime.now().strftime("%H:%M")
            db.commit()
        except BizError as e:
            db.rollback()
            flash(request, str(e), "err")
            return back(f"/floor/m/{wo.machine_id or 0}")
    return back(f"/floor/wip/{w.id}")


@router.get("/wip/{wid}")
def floor_wip(wid: int, request: Request, user=Depends(need("wip")), db: Session = Depends(get_db)):
    w = db.get(Wip, wid) or _404()
    if w.status == "Posted":
        return render(request, "floor_done.html", user, wip=w, wo=w.wo)
    avail = None
    try:
        b = get_sap().batch(w.input_item, w.input_batch, w.input_whs)
        if b:
            avail = b["on_hand"]
            if w.input_bin_abs:
                avail = next((x["qty"] for x in get_sap().batch_bins(b["abs_entry"], w.input_whs)
                              if x["abs"] == w.input_bin_abs), avail)
    except Exception as e:
        flash(request, f"Could not read SAP stock: {e}", "warn")
    lines = [o for o in w.outputs if o.kind == "good"]
    scrap = r3(sum(o.qty for o in w.outputs if o.kind in ("scrap", "defective")))
    data = {"lines": [{"pcs": int(o.pcs or 0), "t": o.thick, "w": o.width, "l": o.length, "qty": o.qty if not o.length else 0}
                      for o in lines],
            "scrap": scrap or "", "density": settings.density, "avail": avail}
    operators = db.execute(select(Operator).where(Operator.active).order_by(Operator.name)).scalars().all()
    reasons = db.execute(select(StopReason).where(StopReason.active).order_by(StopReason.name)).scalars().all()
    return render(request, "floor_wip.html", user, wip=w, wo=w.wo, lines=lines, data=data, operators=operators,
                  reasons=reasons, stamps=STAMPS, avail=avail)


@router.post("/wip/{wid}/stamp")
def floor_stamp(wid: int, field: str, user=Depends(need("wip")), db: Session = Depends(get_db)):
    """Tap a timer button: record the current time on the entry."""
    w = db.get(Wip, wid) or _404()
    if field not in STAMPS or w.status not in ("Draft", "Failed"):
        return JSONResponse({"ok": False}, status_code=400)
    now = datetime.now().strftime("%H:%M")
    setattr(w, field, now)
    if field == "process_end":
        w.machine_end = now
    db.commit()
    return {"ok": True, "field": field, "time": now}


@router.post("/wip/{wid}/save")
async def floor_save(wid: int, request: Request, user=Depends(need("wip")), db: Session = Depends(get_db)):
    w = db.get(Wip, wid) or _404()
    if w.status not in ("Draft", "Failed"):
        return back(f"/floor/wip/{wid}")
    f = await request.form()
    try:
        w.operator_id = fint(f.get("operator_id")) or w.operator_id
        w.stop_reason_id = fint(f.get("stop_reason_id")) or None
        w.fully_used = f.get("fully_used") == "on"
        w.wip_date = date.today()
        rows = []
        goods = [o for o in w.outputs if o.kind == "good"]
        first = goods[0] if goods else (w.outputs[0] if w.outputs else None)
        for i, o in enumerate(goods):
            pcs = fnum(f.get(f"pcs{i}"))
            qty = fnum(f.get(f"qty{i}"))
            if pcs <= 0 and qty <= 0:
                continue
            rows.append({"wo_output_id": o.wo_output_id, "kind": "good", "item_code": o.item_code,
                         "item_name": o.item_name, "grade": o.grade, "thick": o.thick, "width": o.width,
                         "length": o.length, "pcs": pcs, "qty": qty if not o.length else "",
                         "out_whs": o.out_whs, "out_bin_abs": o.out_bin_abs, "out_bin_code": o.out_bin_code})
        scrap = r3(fnum(f.get("scrap")))
        if scrap > 0 and first is not None:
            rows.append({"kind": "scrap", "item_code": settings.scrap_item, "item_name": "MS SCRAP", "qty": scrap,
                         "out_whs": first.out_whs, "out_bin_abs": first.out_bin_abs, "out_bin_code": first.out_bin_code})
        if not rows:
            raise BizError("Enter the pieces made before saving.")
        # keep zero-piece good lines so the operator still sees them next time
        keep = [{"wo_output_id": o.wo_output_id, "kind": "good", "item_code": o.item_code, "item_name": o.item_name,
                 "grade": o.grade, "thick": o.thick, "width": o.width, "length": o.length, "pcs": "", "qty": "",
                 "out_whs": o.out_whs, "out_bin_abs": o.out_bin_abs, "out_bin_code": o.out_bin_code}
                for i, o in enumerate(goods) if fnum(f.get(f"pcs{i}")) <= 0 and fnum(f.get(f"qty{i}")) <= 0]
        services.set_wip_outputs(w, rows + keep if f.get("action") != "post" else rows)
        if w.status == "Failed":
            w.status = "Draft"
        db.commit()
        if f.get("action") == "post":
            res = services.post_wip(db, get_sap(), w, user.username)
            db.commit()
            if res["ok"]:
                return back(f"/floor/wip/{wid}")
            flash(request, ("SAP did not confirm. Do NOT enter it again; the supervisor will retry it. "
                            if res["uncertain"] else "SAP refused it: ") + res["error"], "err")
        else:
            flash(request, "Saved.")
    except BizError as e:
        db.rollback()
        flash(request, str(e), "err")
    return back(f"/floor/wip/{wid}")


@router.get("/api/weight")
def floor_weight(t: float = 0, w: float = 0, l: float = 0, pcs: float = 0, user=Depends(need("wip"))):
    return {"t": line_weight(t, w, l, pcs, settings.density)}
