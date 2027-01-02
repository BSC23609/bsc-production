"""App tables. Portable across SQL Server and SQLite (no vendor-specific types)."""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Boolean, Date, DateTime, Float, ForeignKey, Integer
from sqlalchemy import Unicode as String  # NVARCHAR on SQL Server
from sqlalchemy import UnicodeText as Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def now():
    return datetime.now()


class Counter(Base):
    __tablename__ = "counters"
    name: Mapped[str] = mapped_column(String(40), primary_key=True)
    value: Mapped[int] = mapped_column(Integer, default=0)


class KeyValue(Base):
    """Small app settings and state (schema version, demo SAP stock on Vercel)."""
    __tablename__ = "app_kv"
    key: Mapped[str] = mapped_column(String(60), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="")
    version: Mapped[int] = mapped_column(Integer, default=0)


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(60), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str | None] = mapped_column(String(150), nullable=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(200))
    role: Mapped[str] = mapped_column(String(20), default="viewer")
    sap_user: Mapped[str] = mapped_column(String(40), default="")
    operator_id: Mapped[int | None] = mapped_column(Integer, nullable=True)   # role Operator: which plant operator
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


# ---------------- masters ----------------
class ProcessType(Base):
    __tablename__ = "process_types"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(20), unique=True)
    name: Mapped[str] = mapped_column(String(80))
    seq: Mapped[int] = mapped_column(Integer, default=0)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    steps: Mapped[str | None] = mapped_column(String(200), nullable=True, default="")  # program: "CTL|Fold Back"


class Machine(Base):
    __tablename__ = "machines"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(20), unique=True)
    name: Mapped[str] = mapped_column(String(80))
    machine_type: Mapped[str] = mapped_column(String(40), default="")
    machine_group: Mapped[str] = mapped_column(String(40), default="")
    capacity_tph: Mapped[float] = mapped_column(Float, default=0)
    cycle_time: Mapped[float] = mapped_column(Float, default=0)
    cycle_uom: Mapped[str] = mapped_column(String(10), default="Minutes")
    setup_time: Mapped[float] = mapped_column(Float, default=0)
    changeover_time: Mapped[float] = mapped_column(Float, default=0)
    colour: Mapped[str] = mapped_column(String(30), default="")
    remarks: Mapped[str] = mapped_column(String(250), default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Operator(Base):
    __tablename__ = "operators"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(20), unique=True)
    name: Mapped[str] = mapped_column(String(80))
    group: Mapped[str] = mapped_column("op_group", String(40), default="Production")
    remarks: Mapped[str] = mapped_column(String(250), default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class StopReason(Base):
    __tablename__ = "stop_reasons"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(20), unique=True)
    name: Mapped[str] = mapped_column(String(80))
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Rate(Base):
    __tablename__ = "rates"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    card_code: Mapped[str] = mapped_column(String(30))
    card_name: Mapped[str] = mapped_column(String(120), default="")
    machine_id: Mapped[int | None] = mapped_column(ForeignKey("machines.id"), nullable=True)
    process_type_id: Mapped[int | None] = mapped_column(ForeignKey("process_types.id"), nullable=True)
    rate: Mapped[float] = mapped_column(Float, default=0)
    uom: Mapped[str] = mapped_column(String(20), default="Per Ton")
    valid_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    valid_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    remarks: Mapped[str] = mapped_column(String(250), default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Resource(Base):
    __tablename__ = "resources"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(20), unique=True)
    name: Mapped[str] = mapped_column(String(80))
    resource_type: Mapped[str] = mapped_column(String(40), default="")
    remarks: Mapped[str] = mapped_column(String(250), default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Bom(Base):
    __tablename__ = "boms"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    doc_no: Mapped[str] = mapped_column(String(30), unique=True)
    name: Mapped[str] = mapped_column(String(120), default="")
    input_item: Mapped[str] = mapped_column(String(50))
    input_item_name: Mapped[str] = mapped_column(String(200), default="")
    grade: Mapped[str] = mapped_column(String(40), default="")
    thick: Mapped[float] = mapped_column(Float, default=0)
    width: Mapped[float] = mapped_column(Float, default=0)
    process_type_id: Mapped[int | None] = mapped_column(ForeignKey("process_types.id"), nullable=True)
    machine_id: Mapped[int | None] = mapped_column(ForeignKey("machines.id"), nullable=True)
    to_whs: Mapped[str] = mapped_column(String(10), default="11")
    input_qty: Mapped[float] = mapped_column(Float, default=0)
    remarks: Mapped[str] = mapped_column(String(250), default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by: Mapped[str] = mapped_column(String(60), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    outputs: Mapped[list["BomOutput"]] = relationship(back_populates="bom", cascade="all, delete-orphan",
                                                      order_by="BomOutput.line_no")
    process_type = relationship("ProcessType")
    machine = relationship("Machine")


class BomOutput(Base):
    __tablename__ = "bom_outputs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    bom_id: Mapped[int] = mapped_column(ForeignKey("boms.id"))
    line_no: Mapped[int] = mapped_column(Integer)
    item_code: Mapped[str] = mapped_column(String(50))
    item_name: Mapped[str] = mapped_column(String(200), default="")
    grade: Mapped[str] = mapped_column(String(40), default="")
    thick: Mapped[float] = mapped_column(Float, default=0)
    width: Mapped[float] = mapped_column(Float, default=0)
    length: Mapped[float] = mapped_column(Float, default=0)
    qty: Mapped[float] = mapped_column(Float, default=0)
    uom: Mapped[str] = mapped_column(String(20), default="MTS")
    remarks: Mapped[str] = mapped_column(String(250), default="")
    bom: Mapped[Bom] = relationship(back_populates="outputs")


# ---------------- production documents ----------------
class WorkOrder(Base):
    __tablename__ = "work_orders"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    doc_no: Mapped[str] = mapped_column(String(30), unique=True, index=True)
    wo_type: Mapped[str] = mapped_column(String(10))  # MTS | MTO | JOB | SUB
    status: Mapped[str] = mapped_column(String(20), default="Planning")  # Planning Released Closed Cancelled
    plant: Mapped[str] = mapped_column(String(20), default="CHENNAI")
    bom_id: Mapped[int | None] = mapped_column(ForeignKey("boms.id"), nullable=True)
    process_type_id: Mapped[int | None] = mapped_column(ForeignKey("process_types.id"), nullable=True)
    machine_id: Mapped[int | None] = mapped_column(ForeignKey("machines.id"), nullable=True)
    operator_id: Mapped[int | None] = mapped_column(ForeignKey("operators.id"), nullable=True)
    priority: Mapped[int] = mapped_column(Integer, default=1)
    # input coil / batch
    input_item: Mapped[str] = mapped_column(String(50))
    input_item_name: Mapped[str] = mapped_column(String(200), default="")
    input_batch: Mapped[str] = mapped_column(String(60))
    input_batch_abs: Mapped[int] = mapped_column(Integer, default=0)
    input_whs: Mapped[str] = mapped_column(String(10))
    input_bin_abs: Mapped[int] = mapped_column(Integer, default=0)
    input_bin_code: Mapped[str] = mapped_column(String(60), default="")
    coil_no: Mapped[str] = mapped_column(String(100), default="")
    mother_coil: Mapped[str] = mapped_column(String(60), default="")
    heat_no: Mapped[str] = mapped_column(String(60), default="")
    tc_no: Mapped[str] = mapped_column(String(100), default="")
    grade: Mapped[str] = mapped_column(String(40), default="")
    thick: Mapped[float] = mapped_column(Float, default=0)
    width: Mapped[float] = mapped_column(Float, default=0)
    planned_qty: Mapped[float] = mapped_column(Float, default=0)
    # customer / sales order / subcontract vendor
    card_code: Mapped[str] = mapped_column(String(30), default="")
    card_name: Mapped[str] = mapped_column(String(120), default="")
    so_entry: Mapped[int] = mapped_column(Integer, default=0)
    so_num: Mapped[int] = mapped_column(Integer, default=0)
    so_line: Mapped[int] = mapped_column(Integer, default=-1)
    root_wo_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # production program: process 2.. of a work order, fed by the output of the previous process
    stage_no: Mapped[int | None] = mapped_column(Integer, nullable=True, default=1)
    stage_name: Mapped[str | None] = mapped_column(String(60), nullable=True, default="")
    from_output_id: Mapped[int | None] = mapped_column(Integer, nullable=True)   # previous WO's output line
    pcs_from_prev: Mapped[bool | None] = mapped_column(Boolean, nullable=True, default=False)
    rfp_no: Mapped[str | None] = mapped_column(String(30), nullable=True)   # Ready-for-production number it came from
    stock_ref: Mapped[str | None] = mapped_column(String(30), nullable=True)   # Sales stock order (STK-...) it belongs to
    # cutting program sheet (filled after Generate program, printed for the machine)
    prog_no: Mapped[str | None] = mapped_column(String(40), nullable=True)
    prog_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    prog_by: Mapped[str | None] = mapped_column(String(60), nullable=True)
    op_type: Mapped[str | None] = mapped_column(String(40), nullable=True)
    location: Mapped[str | None] = mapped_column(String(60), nullable=True)
    vendor_code: Mapped[str | None] = mapped_column(String(30), nullable=True)
    vendor_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    painting: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    printing: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    colour: Mapped[str | None] = mapped_column(String(40), nullable=True)
    prog_remarks: Mapped[str | None] = mapped_column(String(250), nullable=True)
    # tracking
    completed_qty: Mapped[float] = mapped_column(Float, default=0)
    good_qty: Mapped[float] = mapped_column(Float, default=0)
    defective_qty: Mapped[float] = mapped_column(Float, default=0)
    scrap_qty: Mapped[float] = mapped_column(Float, default=0)
    rejected_qty: Mapped[float] = mapped_column(Float, default=0)
    start_date: Mapped[date] = mapped_column(Date, default=date.today)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    remarks: Mapped[str] = mapped_column(String(500), default="")
    created_by: Mapped[str] = mapped_column(String(60), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    released_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    outputs: Mapped[list["WoOutput"]] = relationship(back_populates="wo", cascade="all, delete-orphan",
                                                     order_by="WoOutput.line_no")
    stages: Mapped[list["WoStage"]] = relationship(back_populates="wo", cascade="all, delete-orphan",
                                                   order_by="WoStage.priority")
    bom = relationship("Bom")
    process_type = relationship("ProcessType")
    machine = relationship("Machine")
    operator = relationship("Operator")


class WoStage(Base):
    __tablename__ = "wo_stages"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    wo_id: Mapped[int] = mapped_column(ForeignKey("work_orders.id"))
    priority: Mapped[int] = mapped_column(Integer, default=1)
    process_type_id: Mapped[int] = mapped_column(ForeignKey("process_types.id"))
    wo: Mapped[WorkOrder] = relationship(back_populates="stages")
    process_type = relationship("ProcessType")


class WoOutput(Base):
    __tablename__ = "wo_outputs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    wo_id: Mapped[int] = mapped_column(ForeignKey("work_orders.id"))
    line_no: Mapped[int] = mapped_column(Integer)
    item_code: Mapped[str] = mapped_column(String(50))
    item_name: Mapped[str] = mapped_column(String(200), default="")
    grade: Mapped[str] = mapped_column(String(40), default="")
    thick: Mapped[float] = mapped_column(Float, default=0)
    width: Mapped[float] = mapped_column(Float, default=0)
    length: Mapped[float] = mapped_column(Float, default=0)
    planned_pcs: Mapped[float] = mapped_column(Float, default=0)
    planned_qty: Mapped[float] = mapped_column(Float, default=0)
    done_pcs: Mapped[float] = mapped_column(Float, default=0)
    done_qty: Mapped[float] = mapped_column(Float, default=0)
    out_whs: Mapped[str] = mapped_column(String(10), default="11")
    out_bin_abs: Mapped[int] = mapped_column(Integer, default=0)
    out_bin_code: Mapped[str] = mapped_column(String(60), default="")
    so_line: Mapped[int | None] = mapped_column(Integer, nullable=True)   # SAP sales order line (RDR1.LineNum)
    wo: Mapped[WorkOrder] = relationship(back_populates="outputs")


class MaterialIndent(Base):
    __tablename__ = "material_indents"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    doc_no: Mapped[str] = mapped_column(String(30), unique=True)
    wo_id: Mapped[int] = mapped_column(ForeignKey("work_orders.id"))
    status: Mapped[str] = mapped_column(String(20), default="Open")  # Open Posted Closed Cancelled Failed
    item_code: Mapped[str] = mapped_column(String(50))
    batch: Mapped[str] = mapped_column(String(60))
    from_whs: Mapped[str] = mapped_column(String(10))
    to_whs: Mapped[str] = mapped_column(String(10))
    qty: Mapped[float] = mapped_column(Float, default=0)
    price: Mapped[float] = mapped_column(Float, default=0)
    sap_entry: Mapped[int] = mapped_column(Integer, default=0)
    sap_num: Mapped[int] = mapped_column(Integer, default=0)
    remarks: Mapped[str] = mapped_column(String(250), default="")
    created_by: Mapped[str] = mapped_column(String(60), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    wo = relationship("WorkOrder")


class MaterialIssue(Base):
    __tablename__ = "material_issues"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    doc_no: Mapped[str] = mapped_column(String(30), unique=True)
    wo_id: Mapped[int] = mapped_column(ForeignKey("work_orders.id"))
    indent_id: Mapped[int | None] = mapped_column(ForeignKey("material_indents.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="Reserved")  # Reserved Posted Cancelled Failed
    item_code: Mapped[str] = mapped_column(String(50))
    batch: Mapped[str] = mapped_column(String(60))
    from_whs: Mapped[str] = mapped_column(String(10))
    from_bin_abs: Mapped[int] = mapped_column(Integer, default=0)
    from_bin_code: Mapped[str] = mapped_column(String(60), default="")
    to_whs: Mapped[str] = mapped_column(String(10))
    to_bin_abs: Mapped[int] = mapped_column(Integer, default=0)
    to_bin_code: Mapped[str] = mapped_column(String(60), default="")
    qty: Mapped[float] = mapped_column(Float, default=0)
    price: Mapped[float] = mapped_column(Float, default=0)
    sap_entry: Mapped[int] = mapped_column(Integer, default=0)
    sap_num: Mapped[int] = mapped_column(Integer, default=0)
    remarks: Mapped[str] = mapped_column(String(250), default="")
    created_by: Mapped[str] = mapped_column(String(60), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    wo = relationship("WorkOrder")


class Wip(Base):
    __tablename__ = "wips"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    doc_no: Mapped[str] = mapped_column(String(30), unique=True, index=True)
    wo_id: Mapped[int] = mapped_column(ForeignKey("work_orders.id"))
    status: Mapped[str] = mapped_column(String(20), default="Draft")  # Draft Posted Failed Uncertain Cancelled
    wip_date: Mapped[date] = mapped_column(Date, default=date.today)
    machine_id: Mapped[int | None] = mapped_column(ForeignKey("machines.id"), nullable=True)
    operator_id: Mapped[int | None] = mapped_column(ForeignKey("operators.id"), nullable=True)
    shift: Mapped[str] = mapped_column(String(10), default="")
    machine_start: Mapped[str] = mapped_column(String(20), default="")
    setting_start: Mapped[str] = mapped_column(String(20), default="")
    setting_end: Mapped[str] = mapped_column(String(20), default="")
    process_start: Mapped[str] = mapped_column(String(20), default="")
    process_end: Mapped[str] = mapped_column(String(20), default="")
    machine_end: Mapped[str] = mapped_column(String(20), default="")
    breakdown_start: Mapped[str] = mapped_column(String(20), default="")
    breakdown_end: Mapped[str] = mapped_column(String(20), default="")
    stop_reason_id: Mapped[int | None] = mapped_column(ForeignKey("stop_reasons.id"), nullable=True)
    # input consumed
    input_item: Mapped[str] = mapped_column(String(50))
    input_batch: Mapped[str] = mapped_column(String(60))
    input_whs: Mapped[str] = mapped_column(String(10))
    input_bin_abs: Mapped[int] = mapped_column(Integer, default=0)
    input_bin_code: Mapped[str] = mapped_column(String(60), default="")
    input_qty: Mapped[float] = mapped_column(Float, default=0)
    price: Mapped[float] = mapped_column(Float, default=0)
    fully_used: Mapped[bool] = mapped_column(Boolean, default=False)
    remarks: Mapped[str] = mapped_column(String(500), default="")
    gi_entry: Mapped[int] = mapped_column(Integer, default=0)
    gi_num: Mapped[int] = mapped_column(Integer, default=0)
    gr_entry: Mapped[int] = mapped_column(Integer, default=0)
    gr_num: Mapped[int] = mapped_column(Integer, default=0)
    rev_gi_num: Mapped[int] = mapped_column(Integer, default=0)
    rev_gr_num: Mapped[int] = mapped_column(Integer, default=0)
    batch_fields_ok: Mapped[bool] = mapped_column(Boolean, default=False)
    error: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(60), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    posted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # cutting program sent to the operator's login instead of printing (Sent -> Submitted)
    op_status: Mapped[str | None] = mapped_column(String(12), nullable=True)
    op_sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    op_sent_by: Mapped[str | None] = mapped_column(String(60), nullable=True)
    op_submitted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    op_submitted_by: Mapped[str | None] = mapped_column(String(60), nullable=True)
    op_remarks: Mapped[str | None] = mapped_column(String(500), nullable=True)
    outputs: Mapped[list["WipOutput"]] = relationship(back_populates="wip", cascade="all, delete-orphan",
                                                      order_by="WipOutput.line_no")
    wo = relationship("WorkOrder")
    machine = relationship("Machine")
    operator = relationship("Operator")
    stop_reason = relationship("StopReason")


class WipOutput(Base):
    __tablename__ = "wip_outputs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    wip_id: Mapped[int] = mapped_column(ForeignKey("wips.id"))
    line_no: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(12), default="good")  # good defective scrap endcut
    wo_output_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    item_code: Mapped[str] = mapped_column(String(50))
    item_name: Mapped[str] = mapped_column(String(200), default="")
    batch_no: Mapped[str] = mapped_column(String(60), default="")
    grade: Mapped[str] = mapped_column(String(40), default="")
    thick: Mapped[float] = mapped_column(Float, default=0)
    width: Mapped[float] = mapped_column(Float, default=0)
    length: Mapped[float] = mapped_column(Float, default=0)
    pcs: Mapped[float] = mapped_column(Float, default=0)
    formula_qty: Mapped[float] = mapped_column(Float, default=0)
    qty: Mapped[float] = mapped_column(Float, default=0)
    out_whs: Mapped[str] = mapped_column(String(10), default="11")
    out_bin_abs: Mapped[int] = mapped_column(Integer, default=0)
    out_bin_code: Mapped[str] = mapped_column(String(60), default="")
    qc_status: Mapped[str] = mapped_column(String(20), default="Pending")  # Pending Passed Partly rejected
    # what the operator filled in on the cutting program (the old handwritten columns)
    op_actual_pcs: Mapped[float | None] = mapped_column(Float, nullable=True)
    op_good_pcs: Mapped[float | None] = mapped_column(Float, nullable=True)
    op_def_pcs: Mapped[float | None] = mapped_column(Float, nullable=True)
    op_scrap_kg: Mapped[float | None] = mapped_column(Float, nullable=True)
    op_remarks: Mapped[str | None] = mapped_column(String(120), nullable=True)
    op_packing: Mapped[str | None] = mapped_column(String(30), nullable=True)
    op_sticker: Mapped[str | None] = mapped_column(String(30), nullable=True)
    wip: Mapped[Wip] = relationship(back_populates="outputs")


class Quality(Base):
    __tablename__ = "quality_docs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    doc_no: Mapped[str] = mapped_column(String(30), unique=True)
    wip_id: Mapped[int] = mapped_column(ForeignKey("wips.id"))
    status: Mapped[str] = mapped_column(String(20), default="Draft")  # Draft Posted Failed
    doc_date: Mapped[date] = mapped_column(Date, default=date.today)
    remarks: Mapped[str] = mapped_column(String(500), default="")
    gi_num: Mapped[int] = mapped_column(Integer, default=0)
    gr_num: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(60), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    lines: Mapped[list["QualityLine"]] = relationship(back_populates="doc", cascade="all, delete-orphan")
    wip = relationship("Wip")


class QualityLine(Base):
    __tablename__ = "quality_lines"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    quality_id: Mapped[int] = mapped_column(ForeignKey("quality_docs.id"))
    wip_output_id: Mapped[int] = mapped_column(ForeignKey("wip_outputs.id"))
    actual_pcs: Mapped[float] = mapped_column(Float, default=0)
    good_pcs: Mapped[float] = mapped_column(Float, default=0)
    defective_pcs: Mapped[float] = mapped_column(Float, default=0)
    scrap_pcs: Mapped[float] = mapped_column(Float, default=0)
    good_qty: Mapped[float] = mapped_column(Float, default=0)
    defective_qty: Mapped[float] = mapped_column(Float, default=0)
    scrap_qty: Mapped[float] = mapped_column(Float, default=0)
    defective_batch: Mapped[str] = mapped_column(String(60), default="")
    scrap_batch: Mapped[str] = mapped_column(String(60), default="")
    remarks: Mapped[str] = mapped_column(String(250), default="")
    doc: Mapped[Quality] = relationship(back_populates="lines")
    output = relationship("WipOutput")


class WeightAdjustment(Base):
    __tablename__ = "weight_adjustments"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    doc_no: Mapped[str] = mapped_column(String(30), unique=True)
    status: Mapped[str] = mapped_column(String(20), default="Draft")
    item_code: Mapped[str] = mapped_column(String(50))
    item_name: Mapped[str] = mapped_column(String(200), default="")
    batch: Mapped[str] = mapped_column(String(60))
    whs: Mapped[str] = mapped_column(String(10))
    bin_abs: Mapped[int] = mapped_column(Integer, default=0)
    bin_code: Mapped[str] = mapped_column(String(60), default="")
    session_qty: Mapped[float] = mapped_column(Float, default=0)
    actual_qty: Mapped[float] = mapped_column(Float, default=0)
    diff: Mapped[float] = mapped_column(Float, default=0)
    direction: Mapped[str] = mapped_column(String(4), default="")  # GI | GR
    price: Mapped[float] = mapped_column(Float, default=0)
    sap_num: Mapped[int] = mapped_column(Integer, default=0)
    sap_entry: Mapped[int] = mapped_column(Integer, default=0)
    reason: Mapped[str] = mapped_column(String(250), default="")
    error: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(60), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class SapPosting(Base):
    """Every call to SAP: what was sent, what came back. A posting is retried with the same marker."""
    __tablename__ = "sap_postings"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    doc_type: Mapped[str] = mapped_column(String(20))   # WIP, WIP-CANCEL, ISSUE, INDENT, QC, ADJ
    doc_id: Mapped[int] = mapped_column(Integer)
    doc_no: Mapped[str] = mapped_column(String(30), default="")
    marker: Mapped[str] = mapped_column(String(60), index=True)
    kinds: Mapped[str] = mapped_column(String(40), default="")  # e.g. "gi,gr"
    status: Mapped[str] = mapped_column(String(20), default="Pending")  # Pending Posted Failed Uncertain
    request: Mapped[str] = mapped_column(Text, default="")
    response: Mapped[str] = mapped_column(Text, default="")
    error: Mapped[str] = mapped_column(Text, default="")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    created_by: Mapped[str] = mapped_column(String(60), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Attachment(Base):
    __tablename__ = "attachments"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    doc_type: Mapped[str] = mapped_column(String(20))
    doc_id: Mapped[int] = mapped_column(Integer)
    filename: Mapped[str] = mapped_column(String(200))
    stored_as: Mapped[str] = mapped_column(String(300))
    uploaded_by: Mapped[str] = mapped_column(String(60), default="")
    uploaded_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=now)
    username: Mapped[str] = mapped_column(String(60), default="")
    action: Mapped[str] = mapped_column(String(40))
    doc_type: Mapped[str] = mapped_column(String(20), default="")
    doc_id: Mapped[int] = mapped_column(Integer, default=0)
    detail: Mapped[str] = mapped_column(Text, default="")
