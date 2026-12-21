"""Read-only screens: SAP stock, production register (with CSV), printable job card and WIP slip."""
from __future__ import annotations

import csv
import io
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..calc import r2, r3
from ..db import get_db
from ..models import Machine, Wip, WorkOrder
from ..sap import get_sap
from ..security import current_user
from ..web import flash, render

router = APIRouter()


def _mins(a: str, b: str) -> int:
    """Minutes between two HH:MM stamps; crosses midnight once (night shift)."""
    try:
        t1 = datetime.strptime(a.strip()[:5], "%H:%M")
        t2 = datetime.strptime(b.strip()[:5], "%H:%M")
    except (ValueError, AttributeError):
        return 0
    d = (t2 - t1).total_seconds() / 60
    return int(d + 1440 if d < 0 else d)


def _hm(m: int) -> str:
    return f"{m // 60}:{m % 60:02d}" if m else ""


# ---------------------------------------------------------------- stock from SAP
@router.get("/stock")
def stock(request: Request, q: str = "", whs: str = "", user=Depends(current_user)):
    rows, whss, err = [], [], ""
    try:
        sap = get_sap()
        whss = sap.warehouses()
        if q or whs:
            rows = sap.batches(q.strip(), whs, "", 300)
    except Exception as e:  # SAP unreachable: show the page with the reason
        err = str(e)
    total = r3(sum(r["on_hand"] for r in rows))
    value = r2(sum(r["on_hand"] * (r.get("price") or 0) for r in rows))
    return render(request, "stock.html", user, rows=rows, whss=whss, q=q, whs=whs, total=total, value=value, err=err)


# ---------------------------------------------------------------- production register
def _register(db: Session, d1: date, d2: date, machine_id: int):
    qy = (select(Wip).where(Wip.status == "Posted", Wip.wip_date >= d1, Wip.wip_date <= d2)
          .order_by(Wip.wip_date, Wip.id))
    if machine_id:
        qy = qy.where(Wip.machine_id == machine_id)
    rows = []
    for w in db.execute(qy).scalars():
        good = r3(sum(o.qty for o in w.outputs if o.kind == "good"))
        scrap = r3(sum(o.qty for o in w.outputs if o.kind in ("scrap", "defective")))
        endcut = r3(sum(o.qty for o in w.outputs if o.kind == "endcut"))
        inp = r3(w.input_qty or (good + scrap + endcut))
        run = _mins(w.process_start, w.process_end)
        setting = _mins(w.setting_start, w.setting_end)
        brk = _mins(w.breakdown_start, w.breakdown_end)
        rows.append({
            "wip": w, "date": w.wip_date, "machine": w.machine.code if w.machine else "",
            "operator": w.operator.name if w.operator else "", "wo": w.wo.doc_no if w.wo else "",
            "customer": w.wo.card_name if w.wo else "", "batch": w.input_batch, "input": inp, "good": good,
            "scrap": scrap, "endcut": endcut, "pcs": int(sum(o.pcs or 0 for o in w.outputs if o.kind == "good")),
            "yield": r2(good / inp * 100) if inp else 0, "scrap_pct": r2(scrap / inp * 100) if inp else 0,
            "run": run, "setting": setting, "breakdown": brk,
            "tph": r3(good / (run / 60)) if run else 0,
            "reason": w.stop_reason.name if w.stop_reason else "",
            "gi": w.gi_num, "gr": w.gr_num,
        })
    by_m: dict[str, dict] = {}
    for r in rows:
        m = by_m.setdefault(r["machine"] or "-", {"machine": r["machine"] or "-", "entries": 0, "input": 0.0,
                                                     "good": 0.0, "scrap": 0.0, "endcut": 0.0, "run": 0,
                                                     "setting": 0, "breakdown": 0})
        m["entries"] += 1
        for k in ("input", "good", "scrap", "endcut"):
            m[k] = r3(m[k] + r[k])
        for k in ("run", "setting", "breakdown"):
            m[k] += r[k]
    for m in by_m.values():
        m["yield"] = r2(m["good"] / m["input"] * 100) if m["input"] else 0
        m["scrap_pct"] = r2(m["scrap"] / m["input"] * 100) if m["input"] else 0
        m["tph"] = r3(m["good"] / (m["run"] / 60)) if m["run"] else 0
    tot = {k: r3(sum(r[k] for r in rows)) for k in ("input", "good", "scrap", "endcut")}
    tot["yield"] = r2(tot["good"] / tot["input"] * 100) if tot["input"] else 0
    tot["scrap_pct"] = r2(tot["scrap"] / tot["input"] * 100) if tot["input"] else 0
    return rows, sorted(by_m.values(), key=lambda x: x["machine"]), tot


def _dates(d1: str, d2: str):
    today = date.today()
    try:
        a = date.fromisoformat(d1) if d1 else today.replace(day=1)
        b = date.fromisoformat(d2) if d2 else today
    except ValueError:
        a, b = today.replace(day=1), today
    if b < a:
        a, b = b, a
    if (b - a).days > 400:
        a = b - timedelta(days=400)
    return a, b


@router.get("/reports/production")
def production_register(request: Request, d1: str = "", d2: str = "", machine: int = 0,
                        user=Depends(current_user), db: Session = Depends(get_db)):
    a, b = _dates(d1, d2)
    rows, by_m, tot = _register(db, a, b, machine)
    machines = db.execute(select(Machine).order_by(Machine.code)).scalars().all()
    return render(request, "report_production.html", user, rows=rows, by_m=by_m, tot=tot, d1=a, d2=b,
                  machine=machine, machines=machines, hm=_hm)


@router.get("/reports/production.csv")
def production_csv(d1: str = "", d2: str = "", machine: int = 0, user=Depends(current_user),
                   db: Session = Depends(get_db)):
    a, b = _dates(d1, d2)
    rows, _, _ = _register(db, a, b, machine)
    buf = io.StringIO()
    wr = csv.writer(buf)
    wr.writerow(["Date", "WIP", "Work order", "Machine", "Operator", "Customer", "Input batch", "Input t", "Good t",
                 "Pcs", "Scrap t", "End-cut t", "Yield %", "Scrap %", "Setting min", "Run min", "Breakdown min",
                 "Tons per run hour", "Stop reason", "SAP GI", "SAP GR"])
    for r in rows:
        wr.writerow([r["date"].isoformat(), r["wip"].doc_no, r["wo"], r["machine"], r["operator"], r["customer"],
                     r["batch"], r["input"], r["good"], r["pcs"], r["scrap"], r["endcut"], r["yield"], r["scrap_pct"],
                     r["setting"], r["run"], r["breakdown"], r["tph"], r["reason"], r["gi"], r["gr"]])
    name = f"production_{a.isoformat()}_{b.isoformat()}.csv"
    return Response("\ufeff" + buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ---------------------------------------------------------------- prints
@router.get("/wo/{wid}/card")
def wo_card(wid: int, request: Request, user=Depends(current_user), db: Session = Depends(get_db)):
    wo = db.get(WorkOrder, wid)
    if not wo:
        raise HTTPException(404, "Not found")
    wips = db.execute(select(Wip).where(Wip.wo_id == wid, Wip.status == "Posted").order_by(Wip.id)).scalars().all()
    return render(request, "print_wo.html", user, wo=wo, wips=wips, printed=datetime.now())


@router.get("/wip/{wid}/slip")
def wip_slip(wid: int, request: Request, user=Depends(current_user), db: Session = Depends(get_db)):
    w = db.get(Wip, wid)
    if not w:
        raise HTTPException(404, "Not found")
    if w.status != "Posted":
        flash(request, "This entry is not posted yet; the slip shows planned batch names only.", "warn")
    return render(request, "print_wip.html", user, wip=w, wo=w.wo, printed=datetime.now(),
                  run=_hm(_mins(w.process_start, w.process_end)))
