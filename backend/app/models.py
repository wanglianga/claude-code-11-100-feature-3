"""Domain model for the cut-to-length processing platform.

Physical facts about bar stock are stored per physical bar; anything that is
merely planned is stored on ``PlanSegment`` rows and never becomes saleable
inventory until it is actually cut, measured and accepted.
"""
from __future__ import annotations

import enum
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base

GRADES = ("A", "B", "C")


class Role(str, enum.Enum):
    PLANNER = "planner"       # 项目负责人 / 工艺员：录入需求、比较方案、签收
    PICKER = "picker"         # 领料员：扫码领料
    CUTTER = "cutter"         # 锯切员：开切、分刀报工
    INSPECTOR = "inspector"   # 余料验收员


class BarStatus(str, enum.Enum):
    AVAILABLE = "available"     # 在库整材，可被认领
    RESERVED = "reserved"       # 领料已确认，物理锁定
    IN_PROCESS = "in_process"   # 已开切，不再是整材，永不回库
    CONSUMED = "consumed"       # 全部切完
    SCRAPPED = "scrapped"       # 报废


class PlanStatus(str, enum.Enum):
    DRAFT = "draft"
    APPROVED = "approved"       # 负责人批准，可生成领料单
    LOCKED = "locked"           # 领料已确认，计划不可再改
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class PickStatus(str, enum.Enum):
    PENDING = "pending"         # 待扫码确认
    CONFIRMED = "confirmed"     # 已锁定物理原材
    CANCELLED = "cancelled"


class PieceStatus(str, enum.Enum):
    PLANNED = "planned"
    CUT = "cut"                 # 已切出，待检/待签收
    ACCEPTED = "accepted"       # 项目签收
    REJECTED = "rejected"       # 实测不合格，进入补做
    SURPLUS = "surplus"         # 改制后转余件：实物仍在，但不再占用安装位
    SCRAPPED = "scrapped"


class RemnantStatus(str, enum.Enum):
    PLANNED = "planned"         # 排料图上的预计余料，不是库存
    CUT = "cut"                 # 已实际切出，待验收
    ACCEPTED = "accepted"       # 验收合格，取得独立可回用编号
    REJECTED = "rejected"       # 实测不足门槛或不合格
    SCRAPPED = "scrapped"


class ChangeOrderStatus(str, enum.Enum):
    DRAFT = "draft"             # 申请已录入，待预览/批准
    APPROVED = "approved"       # 已批准，改制任务生效
    IN_PROGRESS = "in_progress" # 已有改制动作执行
    COMPLETED = "completed"
    WITHDRAWN = "withdrawn"     # 撤回；若已开切则带后续处置


class ChangeStrategy(str, enum.Enum):
    KEEP = "keep"               # 保留旧件与原安装位归属
    REMATCH = "rematch"         # 客户允许范围内重新匹配全部未安装成品


class ModifyAction(str, enum.Enum):
    REWORK = "rework"           # 可改制：实物裁短后继续使用
    REMAKE = "remake"           # 需补做：另开原材
    SURPLUS = "surplus"         # 转余件：实物保留但退出安装位
    BLOCKED = "blocked"         # 已安装等原因，不可直接处理


class PieceSiteStatus(str, enum.Enum):
    WAREHOUSE = "warehouse"                 # 在仓 / 加工区
    ON_SITE_UNINSTALLED = "on_site_uninstalled"  # 已搬到现场但未安装
    INSTALLED = "installed"                 # 已安装
    RETURNED = "returned"                   # 已扫码核对回仓


class PieceTagStatus(str, enum.Enum):
    ACTIVE = "active"           # 当前有效件位标识
    VOID = "void"               # 已撤销（换版/改制/余件）


class Bar(Base):
    """A physical raw bar with a physical tag number."""

    __tablename__ = "bars"

    id: Mapped[int] = mapped_column(primary_key=True)
    tag: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    material: Mapped[str] = mapped_column(String(40), index=True)
    grade: Mapped[str] = mapped_column(String(4), index=True)
    nominal_length_mm: Mapped[int] = mapped_column(Integer)
    measured_length_mm: Mapped[int] = mapped_column(Integer)
    # [{start_mm, end_mm, reason}] — no finished piece may overlap them
    defect_zones: Mapped[list] = mapped_column(JSON, default=list)
    location: Mapped[str] = mapped_column(String(80), default="A-01")
    status: Mapped[str] = mapped_column(Enum(BarStatus, native_enum=False, length=20), default=BarStatus.AVAILABLE)
    source_remnant_id: Mapped[int | None] = mapped_column(ForeignKey("remnants.id"), nullable=True)
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    __table_args__ = (Index("ix_bars_status_grade", "status", "grade"),)


class Requirement(Base):
    """A project demand for cut-to-length pieces."""

    __tablename__ = "requirements"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    project: Mapped[str] = mapped_column(String(120), index=True)
    material: Mapped[str] = mapped_column(String(40), default="Q235方钢")
    grade: Mapped[str] = mapped_column(String(4))
    substitutable_grades: Mapped[list] = mapped_column(JSON, default=list)
    length_mm: Mapped[int] = mapped_column(Integer)
    quantity: Mapped[int] = mapped_column(Integer)
    needed_by: Mapped[str] = mapped_column(String(20), default="")
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    lines: Mapped[list[RequirementLine]] = relationship(
        back_populates="requirement", cascade="all, delete-orphan", lazy="selectin"
    )


class RequirementLine(Base):
    """One requested length inside a requirement; one line per length."""

    __tablename__ = "requirement_lines"

    id: Mapped[int] = mapped_column(primary_key=True)
    requirement_id: Mapped[int] = mapped_column(ForeignKey("requirements.id", ondelete="CASCADE"))
    length_mm: Mapped[int] = mapped_column(Integer)
    quantity: Mapped[int] = mapped_column(Integer)
    grade: Mapped[str] = mapped_column(String(4))
    substitutable_grades: Mapped[list] = mapped_column(JSON, default=list)

    requirement: Mapped[Requirement] = relationship(back_populates="lines", lazy="selectin")


class Plan(Base):
    """A cutting plan produced for one requirement under one strategy."""

    __tablename__ = "plans"

    id: Mapped[int] = mapped_column(primary_key=True)
    requirement_id: Mapped[int] = mapped_column(ForeignKey("requirements.id"), index=True)
    strategy: Mapped[str] = mapped_column(String(24))          # min_material | remnant_focus
    strategy_label: Mapped[str] = mapped_column(String(80), default="")
    status: Mapped[str] = mapped_column(Enum(PlanStatus, native_enum=False, length=20), default=PlanStatus.DRAFT)
    objective_note: Mapped[str] = mapped_column(Text, default="")
    # Structured cost / benefit explanation shown to the planner
    tradeoff: Mapped[dict] = mapped_column(JSON, default=dict)
    summary: Mapped[dict] = mapped_column(JSON, default=dict)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    requirement: Mapped[Requirement] = relationship(lazy="selectin")
    bars: Mapped[list[PlanBar]] = relationship(
        back_populates="plan", cascade="all, delete-orphan", lazy="selectin", order_by="PlanBar.seq"
    )


class PlanBar(Base):
    """One physical bar allocated to a plan, with planned cut order."""

    __tablename__ = "plan_bars"

    id: Mapped[int] = mapped_column(primary_key=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("plans.id", ondelete="CASCADE"), index=True)
    bar_id: Mapped[int] = mapped_column(ForeignKey("bars.id"), index=True)
    seq: Mapped[int] = mapped_column(Integer, default=1)
    source_length_mm: Mapped[int] = mapped_column(Integer)
    # planned segmentation computed from source_length, kerf and defect zones
    segments: Mapped[list] = mapped_column(JSON, default=list)
    planned_piece_count: Mapped[int] = mapped_column(Integer, default=0)
    total_kerf_mm: Mapped[int] = mapped_column(Integer, default=0)
    planned_offcut_mm: Mapped[int] = mapped_column(Integer, default=0)
    reusable_offcut: Mapped[bool] = mapped_column(Boolean, default=False)

    plan: Mapped[Plan] = relationship(back_populates="bars", lazy="selectin")
    bar: Mapped[Bar] = relationship(lazy="selectin")


class Piece(Base):
    """A finished piece, planned first and then actually cut."""

    __tablename__ = "pieces"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(50), unique=True, index=True)
    requirement_id: Mapped[int] = mapped_column(ForeignKey("requirements.id"), index=True)
    plan_id: Mapped[int | None] = mapped_column(ForeignKey("plans.id"), nullable=True, index=True)
    plan_bar_id: Mapped[int | None] = mapped_column(ForeignKey("plan_bars.id"), nullable=True)
    bar_id: Mapped[int | None] = mapped_column(ForeignKey("bars.id"), nullable=True)
    grade: Mapped[str] = mapped_column(String(4))
    length_mm: Mapped[int] = mapped_column(Integer)
    cut_no: Mapped[int | None] = mapped_column(Integer, nullable=True)   # 第几刀
    start_mm: Mapped[int | None] = mapped_column(Integer, nullable=True)
    end_mm: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(Enum(PieceStatus, native_enum=False, length=20), default=PieceStatus.PLANNED)
    replacement_for_piece_id: Mapped[int | None] = mapped_column(ForeignKey("pieces.id"), nullable=True)
    cut_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    note: Mapped[str] = mapped_column(Text, default="")

    # ---- 实物事实（随物理件终身保留，绝不因改制单而被改写回坯料状态）----
    # 当前实测长度：只会因实际裁短而减小，任何"改尺寸字段"都不能把短件变长。
    actual_length_mm: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 孔位：[{"hole_id","offset_mm","diameter_mm"}]；非空表示已钻孔，永不能当无孔坯料。
    holes: Mapped[list] = mapped_column(JSON, default=list)
    # 饰面状态：none 未饰面 / finished 已饰面 / damaged 饰面损伤。
    finish_status: Mapped[str] = mapped_column(String(20), default="none")
    # 安装位（件位标识归属），如 X / Y；改制换版时随标签版本变更。
    install_position: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    # 实物所在位置状态：在仓 / 现场未安装 / 已安装 / 已回仓。
    site_status: Mapped[str] = mapped_column(
        Enum(PieceSiteStatus, native_enum=False, length=24), default=PieceSiteStatus.WAREHOUSE
    )


class Remnant(Base):
    """Offcut ledger. Only CUT+ACCEPTED remnants become reusable inventory."""

    __tablename__ = "remnants"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    origin_bar_id: Mapped[int] = mapped_column(ForeignKey("bars.id"), index=True)
    plan_id: Mapped[int | None] = mapped_column(ForeignKey("plans.id"), nullable=True)
    plan_bar_id: Mapped[int | None] = mapped_column(ForeignKey("plan_bars.id"), nullable=True)
    planned_length_mm: Mapped[int | None] = mapped_column(Integer, nullable=True)
    measured_length_mm: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(Enum(RemnantStatus, native_enum=False, length=20), default=RemnantStatus.PLANNED)
    defect_zones: Mapped[list] = mapped_column(JSON, default=list)
    note: Mapped[str] = mapped_column(Text, default="")
    cut_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    accepted_stock_bar_id: Mapped[int | None] = mapped_column(ForeignKey("bars.id"), nullable=True)
    # 实际交付/丢失的短段（不足门槛时不得当作可回用库存）
    discarded_mm: Mapped[int | None] = mapped_column(Integer, nullable=True)

    origin_bar: Mapped[Bar] = relationship(lazy="selectin", foreign_keys=[origin_bar_id])


class PickTicket(Base):
    """领料单. Physical bar ownership flips only on CONFIRMED."""

    __tablename__ = "pick_tickets"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("plans.id"), index=True)
    requirement_id: Mapped[int] = mapped_column(ForeignKey("requirements.id"), index=True)
    status: Mapped[str] = mapped_column(Enum(PickStatus, native_enum=False, length=20), default=PickStatus.PENDING)
    picked_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    confirmed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_reason: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    plan: Mapped[Plan] = relationship(lazy="selectin")
    requirement: Mapped[Requirement] = relationship(lazy="selectin")
    bar_links: Mapped[list[PickBar]] = relationship(
        back_populates="ticket", cascade="all, delete-orphan", lazy="selectin"
    )


class PickBar(Base):
    """A physical bar claimed by a pick ticket — unique while active."""

    __tablename__ = "pick_bars"

    id: Mapped[int] = mapped_column(primary_key=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("pick_tickets.id", ondelete="CASCADE"), index=True)
    bar_id: Mapped[int] = mapped_column(ForeignKey("bars.id"), index=True)
    scanned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    scan_code: Mapped[str] = mapped_column(String(80), default="")

    ticket: Mapped[PickTicket] = relationship(back_populates="bar_links", lazy="selectin")
    bar: Mapped[Bar] = relationship(lazy="selectin")


class CutJob(Base):
    """A cutting job created when a picked bar is actually first cut."""

    __tablename__ = "cut_jobs"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    bar_id: Mapped[int] = mapped_column(ForeignKey("bars.id"), index=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("plans.id"), index=True)
    plan_bar_id: Mapped[int] = mapped_column(ForeignKey("plan_bars.id"), index=True)
    pick_ticket_id: Mapped[int] = mapped_column(ForeignKey("pick_tickets.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="open")  # open|closed|cancelled
    # Length ledger: source = pieces + kerf + offcut + waste
    source_length_mm: Mapped[int] = mapped_column(Integer)
    cut_length_mm: Mapped[int] = mapped_column(Integer, default=0)
    kerf_total_mm: Mapped[int] = mapped_column(Integer, default=0)
    scrap_total_mm: Mapped[int] = mapped_column(Integer, default=0)
    offcut_mm: Mapped[int | None] = mapped_column(Integer, nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancel_reason: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    bar: Mapped[Bar] = relationship(lazy="selectin")
    plan: Mapped[Plan] = relationship(lazy="selectin")
    plan_bar: Mapped[PlanBar] = relationship(lazy="selectin")


class CutEvent(Base):
    """分刀报工记录 (one saw pass = one piece + one kerf)."""

    __tablename__ = "cut_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    cut_job_id: Mapped[int] = mapped_column(ForeignKey("cut_jobs.id"), index=True)
    cut_no: Mapped[int] = mapped_column(Integer)
    piece_id: Mapped[int] = mapped_column(ForeignKey("pieces.id"))
    length_mm: Mapped[int] = mapped_column(Integer)
    kerf_mm: Mapped[int] = mapped_column(Integer)
    start_mm: Mapped[int] = mapped_column(Integer)
    end_mm: Mapped[int] = mapped_column(Integer)
    idempotency_key: Mapped[str] = mapped_column(String(80))
    note: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        UniqueConstraint("cut_job_id", "idempotency_key", name="uq_cut_event_idem"),
        UniqueConstraint("cut_job_id", "cut_no", name="uq_cut_event_cut_no"),
        UniqueConstraint("piece_id", name="uq_cut_event_piece"),
    )


class DeliveryItem(Base):
    """Project sign-off per cut piece (receipt by actual output)."""

    __tablename__ = "delivery_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    requirement_id: Mapped[int] = mapped_column(ForeignKey("requirements.id"), index=True)
    piece_id: Mapped[int] = mapped_column(ForeignKey("pieces.id"), unique=True, index=True)
    accepted: Mapped[bool] = mapped_column(Boolean, default=True)
    measured_length_mm: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rework_required: Mapped[bool] = mapped_column(Boolean, default=False)
    note: Mapped[str] = mapped_column(Text, default="")
    signed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ReworkTask(Base):
    """补做任务, raised from shortfall, rejects or a cancelled order."""

    __tablename__ = "rework_tasks"

    id: Mapped[int] = mapped_column(primary_key=True)
    requirement_id: Mapped[int] = mapped_column(ForeignKey("requirements.id"), index=True)
    piece_id: Mapped[int | None] = mapped_column(ForeignKey("pieces.id"), nullable=True)
    missing_length_mm: Mapped[int] = mapped_column(Integer)
    grade: Mapped[str] = mapped_column(String(4))
    quantity: Mapped[int] = mapped_column(Integer, default=1)
    reason: Mapped[str] = mapped_column(String(40))   # shortfall|reject|cancel|under_min_remnant
    detail: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="open")  # open|planned|closed
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(60))
    role: Mapped[str] = mapped_column(Enum(Role, native_enum=False, length=20))
    password_hash: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AuditLog(Base):
    """Append-only ledger of every stock-moving action."""

    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    action: Mapped[str] = mapped_column(String(60), index=True)
    entity: Mapped[str] = mapped_column(String(40))
    entity_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# ===========================================================================
# 设计改量与成品改制
# ===========================================================================


class ChangeOrder(Base):
    """正式改制单（设计变更）。批准前列出四类清单，批准后才驱动实物处置。"""

    __tablename__ = "change_orders"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    requirement_id: Mapped[int] = mapped_column(ForeignKey("requirements.id"), index=True)
    title: Mapped[str] = mapped_column(String(160), default="")
    reason: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(
        Enum(ChangeOrderStatus, native_enum=False, length=20), default=ChangeOrderStatus.DRAFT
    )
    # 客户确认：未确认不得批准。
    customer_confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    customer_reference: Mapped[str] = mapped_column(String(80), default="")
    # 客户是否允许未安装成品互换安装位（决定 rematch 策略是否可用）。
    swap_allowed: Mapped[bool] = mapped_column(Boolean, default=False)
    chosen_strategy: Mapped[str | None] = mapped_column(String(20), nullable=True)  # keep | rematch
    # 最近一次两策略预览（结构化快照，供批准前查看）。
    preview: Mapped[dict] = mapped_column(JSON, default=dict)
    withdraw_note: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    approved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    lines: Mapped[list[ChangeOrderLine]] = relationship(
        back_populates="change_order", cascade="all, delete-orphan", lazy="selectin"
    )
    actions: Mapped[list[ChangeAction]] = relationship(
        back_populates="change_order", cascade="all, delete-orphan", lazy="selectin"
    )


class ChangeOrderLine(Base):
    """变更行：旧安装位、旧尺寸、新尺寸、生效范围、客户确认逐行留痕。"""

    __tablename__ = "change_order_lines"

    id: Mapped[int] = mapped_column(primary_key=True)
    change_order_id: Mapped[int] = mapped_column(ForeignKey("change_orders.id", ondelete="CASCADE"), index=True)
    old_position: Mapped[str] = mapped_column(String(40), index=True)
    old_length_mm: Mapped[int] = mapped_column(Integer)
    new_length_mm: Mapped[int] = mapped_column(Integer)
    # 生效范围：uninstalled_only（仅未安装件）| all（含已安装位，已安装件转现场处置）。
    scope: Mapped[str] = mapped_column(String(24), default="uninstalled_only")
    customer_confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    note: Mapped[str] = mapped_column(String(200), default="")

    change_order: Mapped[ChangeOrder] = relationship(back_populates="lines", lazy="selectin")


class ChangeAction(Base):
    """批准后落地的逐件处置动作（可改制/需补做/转余件/不可处理）。"""

    __tablename__ = "change_actions"

    id: Mapped[int] = mapped_column(primary_key=True)
    change_order_id: Mapped[int] = mapped_column(ForeignKey("change_orders.id", ondelete="CASCADE"), index=True)
    action: Mapped[str] = mapped_column(String(20), index=True)  # rework | remake | surplus | blocked
    # 被处置的实物成品（remake 无现成实物时为空）。
    piece_id: Mapped[int | None] = mapped_column(ForeignKey("pieces.id"), nullable=True, index=True)
    source_position: Mapped[str | None] = mapped_column(String(40), nullable=True)
    target_position: Mapped[str | None] = mapped_column(String(40), nullable=True)
    from_length_mm: Mapped[int | None] = mapped_column(Integer, nullable=True)
    target_length_mm: Mapped[int] = mapped_column(Integer)
    # 改制锯缝与预计余段（rework：裁短损失 5mm 锯缝，被裁去长度不全部算可用余料）。
    kerf_mm: Mapped[int] = mapped_column(Integer, default=0)
    expected_trim_mm: Mapped[int] = mapped_column(Integer, default=0)   # 实际应裁去的总长
    expected_offcut_mm: Mapped[int] = mapped_column(Integer, default=0)  # 预计可登记余段
    # remake：补开的原材与新成品。
    source_bar_id: Mapped[int | None] = mapped_column(ForeignKey("bars.id"), nullable=True)
    replacement_piece_id: Mapped[int | None] = mapped_column(ForeignKey("pieces.id"), nullable=True)
    # 孔位/饰面限制说明（为何不能互换等）。
    constraint_note: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending|scanned|done|blocked
    detail: Mapped[dict] = mapped_column(JSON, default=dict)

    change_order: Mapped[ChangeOrder] = relationship(back_populates="actions", lazy="selectin")


class PieceTag(Base):
    """件位标识（标签）版本。安装现场只收到 active 版本，换版即作废旧标。"""

    __tablename__ = "piece_tags"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(60), unique=True, index=True)
    piece_id: Mapped[int] = mapped_column(ForeignKey("pieces.id"), index=True)
    position: Mapped[str] = mapped_column(String(40), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(
        Enum(PieceTagStatus, native_enum=False, length=12), default=PieceTagStatus.ACTIVE
    )
    change_order_id: Mapped[int | None] = mapped_column(ForeignKey("change_orders.id"), nullable=True)
    void_reason: Mapped[str] = mapped_column(String(120), default="")
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ModifyJob(Base):
    """改制裁短作业台账：source = 改制后件长 + 锯缝 + 余段 + 损耗。"""

    __tablename__ = "modify_jobs"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    change_order_id: Mapped[int] = mapped_column(ForeignKey("change_orders.id"), index=True)
    change_action_id: Mapped[int] = mapped_column(ForeignKey("change_actions.id"), index=True)
    piece_id: Mapped[int] = mapped_column(ForeignKey("pieces.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="open")  # open | closed | cancelled
    source_length_mm: Mapped[int] = mapped_column(Integer)   # 改制前实物真实长度
    result_length_mm: Mapped[int] = mapped_column(Integer, default=0)
    kerf_total_mm: Mapped[int] = mapped_column(Integer, default=0)
    offcut_mm: Mapped[int | None] = mapped_column(Integer, nullable=True)
    scrap_total_mm: Mapped[int] = mapped_column(Integer, default=0)
    idempotency_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ReturnProof(Base):
    """退回补证：现场未安装件须扫码核对回仓，不能远程当作已回仓。"""

    __tablename__ = "return_proofs"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    change_order_id: Mapped[int] = mapped_column(ForeignKey("change_orders.id"), index=True)
    piece_id: Mapped[int] = mapped_column(ForeignKey("pieces.id"), index=True)
    scan_code: Mapped[str] = mapped_column(String(80))
    measured_length_mm: Mapped[int] = mapped_column(Integer)
    holes_confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    finish_status: Mapped[str] = mapped_column(String(20), default="none")
    note: Mapped[str] = mapped_column(Text, default="")
    scanned_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
