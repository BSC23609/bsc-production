"""Production program: one work order per process step.

"Generate program" on a work order whose process has more than one step (e.g. CTL + Fold Back) makes the
process-2 work orders as drafts: one per output line of process 1, with the same thickness, width, grade, item
and tons; pieces copied or left for the planner. They wait for process 1. When process 1 is posted, each
waiting process-2 work order takes the batch that process 1 produced as its input (a second posting of the same
line gets its own copy), so the planner only has to check and release it.
"""
from __future__ import annotations

from sqlalchemy import select

from . import posting
from .calc import r3
from .config import settings
from .db import next_no
from .errors import BizError
from .models import ProcessType, WoOutput, WoStage, WorkOrder


def steps_of(pt: ProcessType | None) -> list[str]:
    if pt is None:
        return []
    raw = pt.steps or pt.name or ""
    parts = [x.strip() for x in (raw.split("|") if "|" in raw else raw.split(" + ")) if x.strip()]
    return parts or [pt.name]


def children(db, wo: WorkOrder) -> list[WorkOrder]:
    return db.execute(select(WorkOrder).where(WorkOrder.root_wo_id == wo.id, WorkOrder.stage_no.isnot(None),
                                              WorkOrder.stage_no > (wo.stage_no or 1),
                                              WorkOrder.status != "Cancelled").order_by(WorkOrder.id)).scalars().all()


def chain(db, wo: WorkOrder) -> list[WorkOrder]:
    """All work orders of the program this one belongs to, process by process."""
    head = wo
    seen = {wo.id}
    while head.root_wo_id and (head.stage_no or 1) > 1:
        up = db.get(WorkOrder, head.root_wo_id)
        if up is None or up.id in seen:
            break
        seen.add(up.id)
        head = up
    out, level = [head], [head]
    while level:
        nxt = []
        for w in level:
            nxt.extend(children(db, w))
        out.extend(nxt)
        level = nxt
    return out


def waiting(wo: WorkOrder) -> bool:
    return bool(wo.root_wo_id and (wo.stage_no or 1) > 1 and not wo.input_batch)


def _next_wo(db, prev: WorkOrder, o: WoOutput, step_no: int, step_name: str, pt_id: int, copy_pcs: bool, user: str,
             rows: list[dict] | None = None):
    n = WorkOrder(doc_no=next_no(db, "WO"), wo_type=prev.wo_type, status="Planning", plant=prev.plant,
                  created_by=user, input_item="", input_batch="", input_whs="",
                  process_type_id=pt_id, priority=prev.priority, root_wo_id=prev.id, stage_no=step_no,
                  stage_name=step_name, from_output_id=o.id, pcs_from_prev=copy_pcs,
                  grade=o.grade or prev.grade, thick=o.thick or prev.thick, width=o.width or prev.width,
                  so_entry=prev.so_entry, so_num=prev.so_num, so_line=prev.so_line, card_code=prev.card_code,
                  card_name=prev.card_name, coil_no=prev.coil_no, mother_coil=prev.mother_coil,
                  heat_no=prev.heat_no, tc_no=prev.tc_no, planned_qty=r3(o.planned_qty))
    from .routers.masters import default_machine
    m = default_machine(db, step_name, n.thick)
    n.machine_id = m.id if m else None
    n.remarks = (f"Process {step_no}: {step_name}. Input = output of {prev.doc_no} line {o.line_no} "
                 f"({o.item_name or o.item_code}), filled in when process {step_no - 1} is posted.")[:500]
    db.add(n)
    if rows:   # process-2 output planned on the form (e.g. blank sizes for Shearing / Blanking)
        from .calc import line_weight
        for r in rows:   # tons left blank on the form = weight by size, else the process-1 line's tons
            if not _num(r.get("planned_qty")):
                t, w, ln, pc = (_num(r.get(k)) for k in ("thick", "width", "length", "planned_pcs"))
                r["planned_qty"] = line_weight(t or o.thick, w or o.width, ln, pc, settings.density) if ln and pc \
                    else (o.planned_qty if len(rows) == 1 else 0)
        for i, r in enumerate(rows, start=1):
            n.outputs.append(WoOutput(line_no=i, item_code=r.get("item_code") or o.item_code,
                                      item_name=(r.get("item_name") or o.item_name or "")[:200],
                                      grade=r.get("grade") or o.grade, thick=_num(r.get("thick")) or o.thick,
                                      width=_num(r.get("width")) or o.width, length=_num(r.get("length")),
                                      planned_pcs=_num(r.get("planned_pcs")), planned_qty=r3(_num(r.get("planned_qty"))),
                                      out_whs=r.get("out_whs") or o.out_whs or settings.default_output_whs,
                                      out_bin_abs=int(_num(r.get("out_bin_abs"))), out_bin_code=r.get("out_bin_code") or "",
                                      so_line=o.so_line))
        n.planned_qty = r3(sum(x.planned_qty for x in n.outputs)) or n.planned_qty
        n.pcs_from_prev = copy_pcs and len(rows) == 1
    else:
        n.outputs.append(WoOutput(line_no=1, item_code=o.item_code, item_name=o.item_name, grade=o.grade, thick=o.thick,
                                  width=o.width, length=o.length, planned_pcs=o.planned_pcs if copy_pcs else 0,
                                  planned_qty=r3(o.planned_qty), out_whs=o.out_whs or settings.default_output_whs,
                                  out_bin_abs=o.out_bin_abs, out_bin_code=o.out_bin_code, so_line=o.so_line))
    n.stages.append(WoStage(process_type_id=pt_id, priority=step_no))
    return n


def _num(v) -> float:
    try:
        return float(str(v).replace(",", "").strip() or 0)
    except ValueError:
        return 0.0


def make_work_order(db, wo: WorkOrder, user: str):
    """Ready for production -> work order: it gets its WO number and goes to Planning."""
    if wo.status != "Ready":
        return
    wo.rfp_no = wo.doc_no
    wo.doc_no = next_no(db, "WO")
    wo.status = "Planning"
    posting.audit(db, user, "TO_WO", "WO", wo.id, f"{wo.rfp_no} -> {wo.doc_no}")


def generate(db, wo: WorkOrder, pt_id: int, copy_pcs: bool, user: str, replace: bool = False,
             p2_rows: list[dict] | None = None) -> list[WorkOrder]:
    """Make the process 2.. work orders for `wo` (process 1). Returns the new work orders.
    A Ready-for-production item becomes a work order here (also when its process has only one step).
    p2_rows: process-2 output planned on the form, each with from_line = process-1 output line number."""
    if (wo.stage_no or 1) > 1:
        raise BizError("Generate the program from the first process of the work order.")
    if wo.status == "Cancelled":
        raise BizError("This work order is cancelled.")
    pt = db.get(ProcessType, pt_id) if pt_id else wo.process_type
    if pt is None:
        raise BizError("Pick the process type first.")
    steps = steps_of(pt)
    if len(steps) < 2 and wo.status == "Ready":
        make_work_order(db, wo, user)
        wo.process_type_id, wo.stage_no, wo.stage_name = pt.id, 1, steps[0] if steps else pt.name
        wo.stages.clear()
        wo.stages.append(WoStage(process_type_id=pt.id, priority=1))
        return []
    if len(steps) < 2:
        raise BizError(f"{pt.name if pt else 'This process'} has only one step, so there is no process 2. "
                       "Pick a process such as CTL + Fold Back.")
    if not wo.outputs:
        raise BizError("Add the planned output of process 1 first.")
    old = [w for w in chain(db, wo) if w.id != wo.id]
    if old:
        if not replace:
            raise BizError("This work order already has a program: " + ", ".join(w.doc_no for w in old) + ".")
        if any(not waiting(w) or w.status != "Planning" for w in old):
            raise BizError("The program has already started (a later process has its input), so it cannot be "
                           "made again.")
        for w in old:
            w.status = "Cancelled"
            posting.audit(db, user, "CANCEL", "WO", w.id, f"{w.doc_no} replaced by a new program")
    make_work_order(db, wo, user)
    wo.process_type_id = pt.id
    wo.stage_no, wo.stage_name = 1, steps[0]
    wo.stages.clear()
    wo.stages.append(WoStage(process_type_id=pt.id, priority=1))
    db.flush()
    by_line: dict[int, list] = {}
    for r in p2_rows or []:
        if (r.get("item_code") or r.get("planned_pcs") or r.get("planned_qty") or r.get("length")):
            by_line.setdefault(int(_num(r.get("from_line")) or 1), []).append(r)
    made, prev_level = [], [wo]
    for k, name in enumerate(steps[1:], start=2):
        level = []
        for prev in prev_level:
            for o in prev.outputs:
                rows = by_line.get(o.line_no) if (k == 2 and prev is wo and by_line) else None
                if k == 2 and prev is wo and by_line and not rows:
                    continue   # the planner left this process-1 line out of process 2
                n = _next_wo(db, prev, o, k, name, pt.id, copy_pcs, user, rows)
                db.flush()
                level.append(n)
                made.append(n)
        prev_level = level
    posting.audit(db, user, "PROGRAM", "WO", wo.id,
                  f"{pt.name}: " + ", ".join(f"{w.doc_no} (process {w.stage_no})" for w in made))
    return made


def _fill_input(wo: WorkOrder, prev: WorkOrder, wout, sap):
    wo.input_item, wo.input_item_name = wout.item_code, (wout.item_name or "")[:200]
    wo.input_batch, wo.input_whs = wout.batch_no, wout.out_whs
    wo.input_bin_abs, wo.input_bin_code = wout.out_bin_abs or 0, wout.out_bin_code or ""
    try:
        b = sap.batch(wout.item_code, wout.batch_no, wout.out_whs)
        wo.input_batch_abs = (b or {}).get("abs_entry") or 0
    except Exception:
        wo.input_batch_abs = 0
    wo.grade = wout.grade or wo.grade
    wo.thick, wo.width = wout.thick or wo.thick, wout.width or wo.width
    wo.coil_no, wo.mother_coil = prev.coil_no, prev.input_batch
    wo.heat_no, wo.tc_no = prev.heat_no, prev.tc_no
    wo.planned_qty = r3(wout.qty)
    out = wo.outputs[0] if wo.outputs else None
    if out:
        out.planned_qty = r3(wout.qty)
        if wo.pcs_from_prev:
            out.planned_pcs = wout.pcs or out.planned_pcs


def _clone_waiting(db, w: WorkOrder, user: str) -> WorkOrder:
    c = WorkOrder(doc_no=next_no(db, "WO"), wo_type=w.wo_type, status="Planning", plant=w.plant, created_by=user,
                  input_item="", input_batch="", input_whs="", process_type_id=w.process_type_id, priority=w.priority,
                  root_wo_id=w.root_wo_id, stage_no=w.stage_no, stage_name=w.stage_name,
                  from_output_id=w.from_output_id, pcs_from_prev=w.pcs_from_prev, grade=w.grade, thick=w.thick,
                  width=w.width, so_entry=w.so_entry, so_num=w.so_num, so_line=w.so_line, card_code=w.card_code,
                  card_name=w.card_name, remarks=w.remarks, machine_id=w.machine_id, operator_id=w.operator_id)
    db.add(c)
    for o in w.outputs:
        c.outputs.append(WoOutput(line_no=o.line_no, item_code=o.item_code, item_name=o.item_name, grade=o.grade,
                                  thick=o.thick, width=o.width, length=o.length,
                                  planned_pcs=0 if w.pcs_from_prev else o.planned_pcs, planned_qty=0,
                                  out_whs=o.out_whs, out_bin_abs=o.out_bin_abs, out_bin_code=o.out_bin_code,
                                  so_line=o.so_line))
    for s in w.stages:
        c.stages.append(WoStage(process_type_id=s.process_type_id, priority=s.priority))
    return c


def on_wip_posted(db, sap, wip, user: str) -> list[str]:
    """Process N posted: give its good output batches to the waiting process N+1 work orders."""
    notes = []
    prev = wip.wo
    for wout in wip.outputs:
        if wout.kind != "good" or not wout.wo_output_id or not wout.batch_no:
            continue
        nxt = db.execute(select(WorkOrder).where(WorkOrder.root_wo_id == prev.id,
                                                 WorkOrder.from_output_id == wout.wo_output_id,
                                                 WorkOrder.status != "Cancelled")
                         .order_by(WorkOrder.id)).scalars().all()
        if not nxt:
            continue
        target = next((w for w in nxt if not w.input_batch and w.status == "Planning"), None)
        if target is None:   # this line was posted before: the next process gets one more work order
            target = _clone_waiting(db, nxt[0], user)
            db.flush()
        _fill_input(target, prev, wout, sap)
        posting.audit(db, user, "PROGRAM_INPUT", "WO", target.id, f"{target.doc_no} <- {wout.batch_no}")
        notes.append(f"{target.doc_no} (process {target.stage_no}: {target.stage_name}) now takes "
                     f"{wout.batch_no} ({wout.qty:.3f} t)")
    return notes


def on_wip_cancelled(db, wip, user: str) -> list[str]:
    """A posted process was cancelled: the next process goes back to waiting if it has not started."""
    notes = []
    for wout in wip.outputs:
        if not wout.batch_no:
            continue
        for w in db.execute(select(WorkOrder).where(WorkOrder.root_wo_id == wip.wo_id,
                                                    WorkOrder.input_batch == wout.batch_no)).scalars():
            if w.status == "Planning":
                w.input_item = w.input_item_name = w.input_batch = w.input_whs = w.input_bin_code = ""
                w.input_batch_abs = w.input_bin_abs = 0
                notes.append(f"{w.doc_no} is waiting again for process {(w.stage_no or 2) - 1}")
            else:
                notes.append(f"{w.doc_no} already uses {wout.batch_no}; check it")
    return notes
