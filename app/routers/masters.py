"""Masters: process types, machines, operators, stop reasons, rates, resources. One generic list+form screen."""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Machine, Operator, ProcessType, Rate, Resource, StopReason
from ..security import current_user, need
from ..web import back, flash, fnum, fint, render

# field: (name, label, type, extra)
SPECS = {
    "process-types": dict(model=ProcessType, title="Process types", fields=[
        ("code", "Code", "text", {"req": True, "max": 20}), ("name", "Name", "text", {"req": True}),
        ("steps", "Program steps (in order, separated by |)", "text", {}),
        ("seq", "Sequence", "int", {}), ("active", "Active", "bool", {})]),
    "machines": dict(model=Machine, title="Machines", fields=[
        ("code", "Machine code", "text", {"req": True, "max": 20}), ("name", "Machine name", "text", {"req": True}),
        ("machine_type", "Type", "text", {"hint": "CTL / Shearing / Slitting"}), ("machine_group", "Group", "text", {}),
        ("capacity_tph", "Capacity (TPH)", "num", {}), ("cycle_time", "Cycle time", "num", {}),
        ("cycle_uom", "Cycle time unit", "select", {"opts": ["Seconds", "Minutes", "Hours"]}),
        ("setup_time", "Setup time (min)", "num", {}), ("changeover_time", "Changeover time (min)", "num", {}),
        ("colour", "Colour", "text", {}), ("remarks", "Remarks", "text", {}), ("active", "Active", "bool", {})]),
    "operators": dict(model=Operator, title="Operators", fields=[
        ("code", "Operator code", "text", {"req": True, "max": 20}), ("name", "Name", "text", {"req": True}),
        ("group", "Group", "text", {}), ("remarks", "Remarks", "text", {}), ("active", "Active", "bool", {})]),
    "stop-reasons": dict(model=StopReason, title="Stop / breakdown reasons", fields=[
        ("code", "Code", "text", {"req": True, "max": 20}), ("name", "Reason", "text", {"req": True}),
        ("active", "Active", "bool", {})]),
    "rates": dict(model=Rate, title="Processing rates (customer + machine + operation)", fields=[
        ("card_code", "Customer code", "partner", {"req": True}), ("card_name", "Customer name", "text", {}),
        ("machine_id", "Machine", "fk", {"model": Machine}), ("process_type_id", "Operation", "fk", {"model": ProcessType}),
        ("rate", "Rate", "num", {"req": True}), ("uom", "Rate basis", "select", {"opts": ["Per Ton", "Per Piece", "Per Cut"]}),
        ("valid_from", "Valid from", "date", {}), ("valid_to", "Valid to", "date", {}),
        ("remarks", "Remarks", "text", {}), ("active", "Active", "bool", {})]),
    "resources": dict(model=Resource, title="Resources (reference only, never posted)", fields=[
        ("code", "Code", "text", {"req": True, "max": 20}), ("name", "Name", "text", {"req": True}),
        ("resource_type", "Type", "text", {}), ("remarks", "Remarks", "text", {}), ("active", "Active", "bool", {})]),
}

# The plant's process list (Dec 2026). Codes stay stable; names can be edited under Planning > Process types.
DEFAULT_PROCESS_TYPES = [("CTL", "CTL"), ("CTLFB", "CTL + Fold Back"), ("CTLSH", "CTL + Shearing / Blanking"),
                         ("SHEAR", "Shearing / Blanking"), ("SLIT", "Slitting"), ("SLITFB", "Slitting + Fold Back"),
                         ("RECOIL", "Recoiling"), ("RECOILFB", "Recoiling + Fold Back"),
                         ("SLITNCTL", "Slitting + NCTL")]
PROCESS_TYPES_VER = 3   # bump to re-apply the list above to an existing database

router = APIRouter(prefix="/masters")


DEFAULT_MACHINES = [("CTL-1", "CTL 6-25 MM", "CTL"), ("CTL-2", "CTL 01-06 MM", "CTL"),
                    ("SHEAR", "Shearing 06-25 MM", "Shearing")]
# names given by the first build (Dec 2026), renamed to the plant's names
OLD_MACHINES = {"CTL-6-25": ("CTL-1", "CTL 6-25 MM"), "CTL-2": ("CTL-2", "CTL 01-06 MM"), "SHEAR": ("SHEAR", "Shearing 06-25 MM")}
OLD_NAMES = {"CTL-6-25": "CTL 6-25 MM", "CTL-2": "CTL-2", "SHEAR": "Shearing"}


def default_machine(db: Session, step: str, thick: float):
    """Machine to suggest for a step: Shearing / Blanking -> Shearing 06-25 MM; CTL -> CTL 6-25 MM (CTL-1) from
    6 mm up, else CTL 01-06 MM (CTL-2). None when the masters don't have such a machine."""
    ms = db.execute(select(Machine).where(Machine.active)).scalars().all()
    s = (step or "").upper()
    def by(word):
        return [m for m in ms if word in (m.machine_type or "").upper() or word in (m.name or "").upper()]
    if "SHEAR" in s or "BLANK" in s:
        c = by("SHEAR")
        return c[0] if c else None
    if "CTL" in s:
        c = by("CTL")
        if not c:
            return None
        thick_line = [m for m in c if "6-25" in (m.name or "") or "6-25" in (m.code or "")]
        if thick_line and (thick or 0) >= 6:
            return thick_line[0]
        rest = [m for m in c if m not in thick_line]
        return (rest or c)[0]
    return None


def seed_masters(db: Session):
    """First start: create the process list. Later list changes: add the new types, put all in the plant's order and
    switch off the old ones (they stay in the database because old work orders point to them)."""
    from ..models import KeyValue
    if db.execute(select(Machine)).first() is None:   # the Chennai lines; edit in Planning > Machines
        for code, name, typ in DEFAULT_MACHINES:
            db.add(Machine(code=code, name=name, machine_type=typ, active=True))
        db.commit()
    else:   # rename the first build's machines (only if nobody changed their names since)
        changed = False
        for m in db.execute(select(Machine)).scalars():
            if m.code in OLD_MACHINES and m.name == OLD_NAMES[m.code]:
                code, name = OLD_MACHINES[m.code]
                if code != m.code and db.execute(select(Machine).where(Machine.code == code)).first():
                    continue
                m.code, m.name, changed = code, name, True
        if changed:
            db.commit()
    first = db.execute(select(ProcessType)).first() is None
    ver = db.get(KeyValue, "ptypes_ver")
    if not first and ver is not None and int(ver.value or 0) >= PROCESS_TYPES_VER:
        return
    have = {p.code: p for p in db.execute(select(ProcessType)).scalars()}
    keep = set()
    for i, (c, n) in enumerate(DEFAULT_PROCESS_TYPES, start=1):
        p = have.get(c)
        steps = "|".join(x.strip() for x in n.split(" + "))
        if p is None:
            p = ProcessType(code=c, name=n, seq=i, active=True, steps=steps)
            db.add(p)
        else:
            p.name, p.seq, p.active = n, i, True
            if not p.steps:
                p.steps = steps
        keep.add(c)
    for c, p in have.items():
        if c not in keep:
            p.active = False
            p.seq = 100 + (p.seq or 0)
    if ver is None:
        db.add(KeyValue(key="ptypes_ver", value=str(PROCESS_TYPES_VER)))
    else:
        ver.value = str(PROCESS_TYPES_VER)
    db.commit()


def _spec(kind):
    if kind not in SPECS:
        raise HTTPException(404)
    return SPECS[kind]


def _options(db, spec):
    opts = {}
    for name, _, typ, ex in spec["fields"]:
        if typ == "fk":
            opts[name] = db.execute(select(ex["model"]).order_by(ex["model"].name)).scalars().all()
    return opts


@router.get("/{kind}")
def master_list(kind: str, request: Request, user=Depends(current_user), db: Session = Depends(get_db)):
    spec = _spec(kind)
    m = spec["model"]
    rows = db.execute(select(m).order_by(m.id)).scalars().all()
    edit = db.get(m, int(request.query_params["edit"])) if request.query_params.get("edit") else None
    return render(request, "masters.html", user, kind=kind, spec=spec, rows=rows, edit=edit, opts=_options(db, spec),
                  kinds=SPECS)


@router.post("/{kind}")
async def master_save(kind: str, request: Request, user=Depends(need("masters")), db: Session = Depends(get_db)):
    spec = _spec(kind)
    m = spec["model"]
    f = await request.form()
    obj = db.get(m, int(f["id"])) if f.get("id") else m()
    for name, label, typ, ex in spec["fields"]:
        raw = f.get(name)
        if typ == "bool":
            val = raw == "on"
        elif typ == "num":
            val = fnum(raw)
        elif typ == "int":
            val = fint(raw)
        elif typ == "fk":
            val = fint(raw) or None
        elif typ == "date":
            val = date.fromisoformat(raw) if raw else None
        else:
            val = (raw or "").strip()[: ex.get("max", 250)]
            if name == "code":
                val = val.upper()
        if ex.get("req") and val in ("", None):
            flash(request, f"{label} is required.", "err")
            return back(f"/masters/{kind}" + (f"?edit={f['id']}" if f.get("id") else ""))
        setattr(obj, name, val)
    if obj.id is None:
        db.add(obj)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        flash(request, "That code already exists.", "err")
        return back(f"/masters/{kind}")
    flash(request, f"Saved {getattr(obj, 'name', '') or getattr(obj, 'card_name', '')}.")
    return back(f"/masters/{kind}")
