"""Sales: open sales orders read live from SAP, pushed to production as draft work orders."""
from __future__ import annotations

from datetime import date, timedelta

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import notify
from ..db import get_db
from ..models import WoOutput, WorkOrder
from ..sap import get_sap
from ..security import need
from ..so_import import parse_size, so_from_sap
from ..web import flash, render
from .production import make_drafts, multi_types

router = APIRouter(prefix="/sales")


def _cuttable(r: dict) -> bool:
    ln = parse_size(r["item_name"])
    return ln["cuttable"] or bool(ln["product"] and r.get("thick") and r.get("width") and r.get("length"))


def _pushed(db: Session, nums: list[int]) -> tuple[dict, dict]:
    """(so_num, so_line) -> work orders already made for that line; so_num -> work orders with no line link."""
    by_line: dict[tuple, list] = {}
    by_so: dict[int, list] = {}
    if not nums:
        return by_line, by_so
    wos = db.execute(select(WorkOrder).where(WorkOrder.so_num.in_(nums), WorkOrder.status != "Cancelled")).scalars().all()
    for w in wos:
        linked = False
        for o in w.outputs:
            if o.so_line is not None:
                lst = by_line.setdefault((w.so_num, o.so_line), [])
                if w not in lst:
                    lst.append(w)
                linked = True
        if not linked:
            by_so.setdefault(w.so_num, []).append(w)
    return by_line, by_so


@router.get("/open-so")
def open_so(request: Request, q: str = "", d1: str = "", d2: str = "", show: str = "pending",
            user=Depends(need("plan")), db: Session = Depends(get_db)):
    today = date.today()
    d1 = d1 or (today - timedelta(days=60)).isoformat()
    d2 = d2 or today.isoformat()
    err, rows = "", []
    try:
        rows = get_sap().open_orders(q.strip(), d1, d2, 1500)
    except Exception as e:
        err = str(e)
    by_line, by_so = _pushed(db, sorted({r["num"] for r in rows}))
    orders: dict[int, dict] = {}
    for r in rows:
        o = orders.setdefault(r["entry"], {"entry": r["entry"], "num": r["num"], "date": r["date"], "due": r.get("due", ""),
                                            "card_name": r["card_name"], "po": r.get("po", ""),
                                            "executive": r.get("executive", ""), "ship_to": r.get("ship_to", ""),
                                            "lines": [], "open_qty": 0.0, "to_push": 0,
                                            "other_wos": by_so.get(r["num"], [])})
        wos = by_line.get((r["num"], r["line"]), [])
        cut = _cuttable(r)
        state = "done" if wos else ("push" if cut else "trade")
        o["lines"].append({**r, "wos": wos, "state": state, "size": parse_size(r["item_name"])})
        o["open_qty"] = round(o["open_qty"] + r["open_qty"], 3)
        o["to_push"] += state == "push"
    lst = list(orders.values())
    if show == "pending":
        lst = [o for o in lst if o["to_push"]]
    totals = {"orders": len(lst), "lines": sum(o["to_push"] for o in lst),
              "tons": round(sum(ln["open_qty"] for o in lst for ln in o["lines"] if ln["state"] == "push"), 3)}
    return render(request, "sales_open_so.html", user, orders=lst, q=q, d1=d1, d2=d2, show=show, err=err,
                  totals=totals)


@router.post("/push")
async def push(request: Request, user=Depends(need("plan")), db: Session = Depends(get_db)):
    """Make draft work orders for the ticked open SO lines (grouped per sales order, then per coil size)."""
    form = await request.form()
    picked: dict[int, set] = {}
    for v in form.getlist("pick"):
        try:
            num, line = (int(x) for x in str(v).split(":"))
        except ValueError:
            continue
        picked.setdefault(num, set()).add(line)
    only = str(form.get("only") or "").strip()
    if only.isdigit():
        picked = {k: v for k, v in picked.items() if k == int(only)}
    back_to = form.get("back") or "/sales/open-so"
    if not picked:
        flash(request, "Tick at least one sales order line to push to production.", "warn")
        from ..web import back
        return back(back_to)
    sap = get_sap()
    by_line, _ = _pushed(db, list(picked))
    results = []
    for num, lines in picked.items():
        res = {"file": f"SAP sales order {num}", "error": "", "so": None, "drafts": [], "skipped": [], "existing": [],
               "how": "sap"}
        results.append(res)
        try:
            rows = [r for r in sap.open_orders(str(num), "", "", 500) if r["num"] == num and r["line"] in lines]
        except Exception as e:
            res["error"] = f"Could not read SAP: {e}"
            continue
        done = [r for r in rows if by_line.get((num, r["line"]))]
        rows = [r for r in rows if not by_line.get((num, r["line"]))]
        for r in done:
            res["existing"].extend(w for w in by_line[(num, r["line"])] if w not in res["existing"])
        if not rows:
            if not done:
                res["error"] = "These lines are no longer open in SAP."
            continue
        so = so_from_sap(rows)
        res["so"] = so
        res.update(make_drafts(db, sap, so, user, "sap"))
        db.commit()
        res["notified"] = notify.notify_push(db, so, res["drafts"], notify.base_url_of(request), user.name, "Open SO")
    return render(request, "wo_from_so.html", user, results=results, from_sap=True, multi_types=multi_types(db))
