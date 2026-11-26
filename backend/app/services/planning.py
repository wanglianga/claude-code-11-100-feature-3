from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from ..config import settings
from ..models import (
    Bar,
    BarStatus,
    PickBar,
    PickStatus,
    PickTicket,
    Piece,
    PieceStatus,
    Plan,
    PlanBar,
    PlanStatus,
    Remnant,
    RemnantStatus,
    Requirement,
    RequirementLine,
    User,
)
from .common import (
    KERF,
    REMNANT_MIN,
    DomainError,
    audit,
    grade_allowed,
    next_code,
    plan_public_dict,
    utcnow,
)
from .optimizer import BarSnapshot, DemandPiece, solve

STRATEGY_LABELS = {"min_material": "少领料优先", "remnant_focus": "余料回用优先"}


async def create_requirement(
    db: AsyncSession,
    *,
    project: str,
    code: str | None,
    material: str,
    needed_by: str,
    lines: list[dict],
    user: User | None,
) -> Requirement:
    if not lines:
        raise DomainError("至少需要一行定尺需求", code="empty_lines")
    req_code = code or await next_code(db, Requirement, "REQ", field="code")
    if await db.scalar(select(Requirement).where(Requirement.code == req_code)):
        raise DomainError(f"需求编号 {req_code} 已存在", code="duplicate_code")

    grade = lines[0].get("grade") or "A"
    substitutable = sorted({g for line in lines for g in (line.get("substitutable_grades") or [])})
    req = Requirement(
        code=req_code,
        project=project,
        material=material,
        grade=grade,
        substitutable_grades=substitutable,
        length_mm=lines[0]["length_mm"],
        quantity=sum(int(line["quantity"]) for line in lines),
        needed_by=needed_by,
        created_by=user.id if user else None,
    )
    for line in lines:
        if int(line["length_mm"]) <= 0 or int(line["quantity"]) <= 0:
            raise DomainError("定尺长度与件数必须为正数", code="invalid_line")
        line_grade = line.get("grade") or grade
        subs = list(line.get("substitutable_grades") or substitutable)
        req.lines.append(
            RequirementLine(
                length_mm=int(line["length_mm"]),
                quantity=int(line["quantity"]),
                grade=line_grade,
                substitutable_grades=list(subs),
            )
        )
    db.add(req)
    await db.flush()
    await audit(db, actor=user, action="requirement.create", entity="requirement", entity_id=req.id,
                payload={"code": req.code, "project": project, "lines": lines})
    return req


async def generate_plans(
    db: AsyncSession,
    requirement: Requirement,
    user: User | None,
    allow_mixed: bool = False,
    bar_tags: list[str] | None = None,
) -> dict:
    if requirement.lines is None or not requirement.lines:
        raise DomainError("需求没有明细行", code="no_lines")

    bar_query = (
        select(Bar)
        .where(Bar.status == BarStatus.AVAILABLE)
        .where(Bar.material == requirement.material)
        .order_by(Bar.tag)
    )
    if bar_tags:
        bar_query = bar_query.where(Bar.tag.in_(bar_tags))
    bars = (await db.scalars(bar_query)).all()
    if not bars:
        raise DomainError("所选范围内没有可用原材", code="no_stock")

    snapshots = [
        BarSnapshot(
            id=b.id,
            tag=b.tag,
            material=b.material,
            grade=b.grade,
            length_mm=b.measured_length_mm,
            defect_zones=tuple(
                (int(z["start_mm"]), int(z["end_mm"]), z.get("reason", "")) for z in (b.defect_zones or [])
            ),
            location=b.location,
        )
        for b in bars
    ]

    # Actual output already produced for this requirement (cut or signed) is
    # subtracted from demand, so re-planning after a partial cancel or shortfall
    # does not double-produce pieces that physically exist.
    existing_output = (
        await db.scalars(
            select(Piece).where(
                Piece.requirement_id == requirement.id,
                Piece.status.in_([PieceStatus.CUT, PieceStatus.ACCEPTED]),
            )
        )
    ).all()
    produced_by_length: dict[int, int] = {}
    for p in existing_output:
        produced_by_length[p.length_mm] = produced_by_length.get(p.length_mm, 0) + 1

    demand: list[DemandPiece] = []
    demand_notes = []
    for line in requirement.lines:
        already = produced_by_length.get(line.length_mm, 0)
        outstanding = max(0, line.quantity - already)
        if already:
            demand_notes.append(f"{line.length_mm}mm 已有实际成品 {already} 件，抵扣后需再排 {outstanding} 件")
            produced_by_length[line.length_mm] = max(0, already - line.quantity)
        allowed = tuple(sorted({line.grade, *(line.substitutable_grades or [])}))
        for _ in range(outstanding):
            demand.append(
                DemandPiece(
                    line_id=line.id,
                    length_mm=line.length_mm,
                    grade=line.grade,
                    allowed_grades=allowed,
                    material=requirement.material,
                )
            )
    if not demand:
        raise DomainError(
            "该需求的定尺已由实际成品满足，无需再排料",
            code="already_satisfied",
            extra={"produced": produced_by_length},
        )

    result = solve(
        snapshots,
        demand,
        reuse_extra_allowance_mm=settings.reuse_extra_allowance_mm,
        allow_mixed=allow_mixed,
    )
    if demand_notes:
        result.setdefault("comparison", {})["already_produced"] = demand_notes
    if not result.get("feasible"):
        return {"feasible": False, "error": result}

    existing = (
        await db.scalars(
            select(Plan).where(
                Plan.requirement_id == requirement.id,
                Plan.status.in_([PlanStatus.DRAFT, PlanStatus.APPROVED, PlanStatus.LOCKED]),
            )
        )
    ).all()
    active = [p for p in existing if p.status in (PlanStatus.APPROVED, PlanStatus.LOCKED)]
    if active:
        raise DomainError(
            "该需求已有已批准/已领料锁定的方案，不能重复排料；请先完成或取消该方案的领料单",
            code="plan_exists",
            extra={"plan_ids": [p.id for p in active],
                   "next_action": "如需重排，请先取消该方案的领料单，再重新生成方案"},
        )
    # Draft plans were never executed; superseding them is safe and keeps history.
    for stale in existing:
        stale.status = PlanStatus.CANCELLED
    if existing:
        await db.flush()

    created: list[Plan] = []
    for strategy in ("min_material", "remnant_focus"):
        summary = result[strategy]
        if not summary["bars"]:
            continue
        plan = Plan(
            requirement_id=requirement.id,
            strategy=strategy,
            strategy_label=STRATEGY_LABELS[strategy],
            status=PlanStatus.DRAFT,
            objective_note=(
                "在满足全部定尺的前提下，优先减少本次领出的原材总长度"
                if strategy == "min_material"
                else "在允许多领预算内，把余料集中到单根长料尾部以取得可回用资格"
            ),
            tradeoff={"comparison": result["comparison"], "strategy": strategy},
            summary=summary,
            created_by=user.id if user else None,
        )
        db.add(plan)
        await db.flush()
        for seq, bar_plan in enumerate(summary["bars"], start=1):
            bar = next(b for b in bars if b.id == bar_plan["bar_id"])
            pb = PlanBar(
                plan_id=plan.id,
                bar_id=bar.id,
                seq=seq,
                source_length_mm=bar_plan["length_mm"],
                segments=_plan_segments(bar_plan),
                planned_piece_count=bar_plan["piece_count"],
                total_kerf_mm=bar_plan["kerf_total_mm"],
                planned_offcut_mm=bar_plan["leftover_total_mm"],
                reusable_offcut=bar_plan["reusable_remnant_count"] > 0,
            )
            db.add(pb)
            await db.flush()
            for cut in bar_plan["cuts"]:
                piece = Piece(
                    code=await next_code(db, Piece, "PC"),
                    requirement_id=requirement.id,
                    plan_id=plan.id,
                    plan_bar_id=pb.id,
                    bar_id=bar.id,
                    grade=bar.grade,
                    length_mm=cut["length_mm"],
                    cut_no=cut["cut_no"],
                    start_mm=cut["start_mm"],
                    end_mm=cut["end_mm"],
                    status=PieceStatus.PLANNED,
                )
                db.add(piece)
            for rem in bar_plan.get("planned_remnants", []):
                db.add(
                    Remnant(
                        code=await next_code(db, Remnant, "RM-PLAN"),
                        origin_bar_id=bar.id,
                        plan_id=plan.id,
                        plan_bar_id=pb.id,
                        planned_length_mm=rem["length_mm"],
                        status=RemnantStatus.PLANNED,
                        note="排料图预计余料，未切出未量测，不得计入库存",
                    )
                )
        await audit(db, actor=user, action="plan.generate", entity="plan", entity_id=plan.id,
                    payload={"strategy": strategy, "picked_total_mm": summary["picked_total_mm"]})
        created.append(plan)

    await db.flush()
    loaded = (
        await db.scalars(
            select(Plan)
            .where(Plan.id.in_([p.id for p in created]))
            .options(
                selectinload(Plan.bars).selectinload(PlanBar.bar),
                selectinload(Plan.requirement).selectinload(Requirement.lines),
            )
            .order_by(Plan.id)
        )
    ).all()
    return {
        "feasible": True,
        "comparison": result["comparison"],
        "solver": result["solver"],
        "plans": [plan_public_dict(p, requirement) for p in loaded],
        "inventory_snapshot": {
            "available_bars": len(bars),
            "available_total_mm": sum(b.measured_length_mm for b in bars),
            "note": "未领出的整材仍在库；排料方案不占用物理原材",
        },
    }


def _plan_segments(bar_plan: dict) -> list[dict]:
    """Executable ordered cut list per usable segment.

    For every usable segment (defect zones removed) the saw walks head→tail:
    cut piece, kerf, cut piece, kerf, ..., then the leftover tail.  Defect
    zones are listed in physical position as unavoidable scrap.
    """
    zones = bar_plan.get("defect_zones", [])
    cuts = sorted(bar_plan["cuts"], key=lambda c: (c["segment_index"], c["cut_no"]))
    leftovers = {x["segment_index"]: x for x in bar_plan.get("leftovers", [])}
    segments: list[dict] = []

    for seg_index, seg in enumerate(bar_plan.get("usable_segments", [])):
        seg_start, seg_end = seg["start_mm"], seg["end_mm"]
        for cut in [c for c in cuts if c["segment_index"] == seg_index]:
            segments.append(
                {
                    "type": "cut",
                    "cut_no": cut["cut_no"],
                    "length_mm": cut["length_mm"],
                    "start_mm": cut["start_mm"],
                    "end_mm": cut["end_mm"],
                    "kerf_mm": KERF,
                    "segment_index": seg_index,
                }
            )
        rem = leftovers.get(seg_index)
        if rem and rem["leftover_mm"] > 0:
            segments.append(
                {
                    "type": "offcut",
                    "segment_index": seg_index,
                    "start_mm": rem["start_mm"],
                    "end_mm": rem["end_mm"],
                    "length_mm": rem["leftover_mm"],
                    "eligible_if_measured": rem["leftover_mm"] >= REMNANT_MIN,
                }
            )
    for zone in zones:
        segments.append({"type": "defect", "start_mm": zone["start_mm"], "end_mm": zone["end_mm"],
                         "length_mm": zone["end_mm"] - zone["start_mm"], "reason": zone.get("reason", "")})
    segments.sort(key=lambda s: (s.get("start_mm", 0), 0 if s["type"] == "defect" else 1))
    return segments


async def approve_plan(db: AsyncSession, plan_id: int, user: User) -> Plan:
    plan = await db.get(Plan, plan_id, options=[selectinload(Plan.bars).selectinload(PlanBar.bar)])
    if plan is None:
        raise DomainError("方案不存在", code="not_found")
    if plan.status == PlanStatus.APPROVED:
        return plan
    if plan.status != PlanStatus.DRAFT:
        raise DomainError(f"当前状态 {plan.status} 不可批准", code="bad_status")
    plan.status = PlanStatus.APPROVED
    plan.approved_at = utcnow()
    await audit(db, actor=user, action="plan.approve", entity="plan", entity_id=plan.id, payload={})
    await db.flush()
    return plan


async def create_pick_ticket(db: AsyncSession, plan_id: int, user: User) -> PickTicket:
    plan = await db.get(Plan, plan_id, options=[selectinload(Plan.bars).selectinload(PlanBar.bar)])
    if plan is None:
        raise DomainError("方案不存在", code="not_found")
    if plan.status != PlanStatus.APPROVED:
        raise DomainError("只有已批准方案才能生成领料单", code="not_approved")
    existing = await db.scalar(
        select(PickTicket).where(
            PickTicket.plan_id == plan.id,
            PickTicket.status.in_([PickStatus.PENDING, PickStatus.CONFIRMED]),
        )
    )
    if existing:
        raise DomainError("该方案已有进行中的领料单", code="ticket_exists", extra={"ticket_id": existing.id})

    ticket = PickTicket(
        code=await next_code(db, PickTicket, "PK"),
        plan_id=plan.id,
        requirement_id=plan.requirement_id,
        status=PickStatus.PENDING,
        picked_by=user.id,
    )
    db.add(ticket)
    await db.flush()
    for pb in plan.bars:
        db.add(PickBar(ticket_id=ticket.id, bar_id=pb.bar_id))
    await audit(db, actor=user, action="pick.create", entity="pick_ticket", entity_id=ticket.id,
                payload={"plan_id": plan.id, "bars": [pb.bar.tag for pb in plan.bars]})
    await db.flush()
    await db.refresh(ticket)
    return ticket


async def scan_pick_bar(db: AsyncSession, ticket_id: int, scan_code: str, user: User) -> dict:
    ticket = await db.get(PickTicket, ticket_id, options=[selectinload(PickTicket.bar_links).selectinload(PickBar.bar)])
    if ticket is None:
        raise DomainError("领料单不存在", code="not_found")
    if ticket.status != PickStatus.PENDING:
        raise DomainError(f"领料单状态为 {ticket.status}，不能扫码", code="bad_status")
    link = next((l for l in ticket.bar_links if l.bar.tag == scan_code or l.scan_code == scan_code), None)
    if link is None:
        bar = await db.scalar(select(Bar).where(Bar.tag == scan_code))
        if bar is None:
            raise DomainError(f"扫码 {scan_code} 未匹配任何原材编号", code="unknown_code")
        raise DomainError(
            f"原材 {scan_code} 不在该领料单内（本单应领：{', '.join(l.bar.tag for l in ticket.bar_links)}）",
            code="wrong_bar",
        )
    if link.scanned_at is not None:
        raise DomainError(f"原材 {scan_code} 已扫过，请勿重复扫码", code="duplicate_scan")
    link.scanned_at = utcnow()
    link.scan_code = scan_code
    await audit(db, actor=user, action="pick.scan", entity="pick_ticket", entity_id=ticket.id,
                payload={"bar": scan_code})
    await db.flush()
    return {
        "ticket_id": ticket.id,
        "scanned": [l.bar.tag for l in ticket.bar_links if l.scanned_at],
        "pending": [l.bar.tag for l in ticket.bar_links if not l.scanned_at],
    }


async def confirm_pick_ticket(db: AsyncSession, ticket_id: int, user: User) -> dict:
    """Lock physical bars. This is the only point where ownership flips."""
    ticket = await db.get(PickTicket, ticket_id, options=[selectinload(PickTicket.bar_links).selectinload(PickBar.bar)])
    if ticket is None:
        raise DomainError("领料单不存在", code="not_found")
    if ticket.status == PickStatus.CONFIRMED:
        raise DomainError("领料单已确认，请勿重复提交", code="duplicate_confirm")
    if ticket.status != PickStatus.PENDING:
        raise DomainError(f"领料单状态为 {ticket.status}，不能确认", code="bad_status")
    unscanned = [l.bar.tag for l in ticket.bar_links if l.scanned_at is None]
    if unscanned:
        raise DomainError(f"还有原材未扫码：{', '.join(unscanned)}", code="unscanned")

    bar_ids = sorted(l.bar_id for l in ticket.bar_links)
    # Row-level lock, in a stable order, so two pickers cannot both win.
    locked = (
        await db.scalars(select(Bar).where(Bar.id.in_(bar_ids)).order_by(Bar.id).with_for_update())
    ).all()
    busy = [b for b in locked if b.status != BarStatus.AVAILABLE]
    if busy:
        detail = []
        for b in busy:
            holder = await db.scalar(
                select(PickBar)
                .join(PickTicket, PickBar.ticket_id == PickTicket.id)
                .where(PickBar.bar_id == b.id, PickTicket.status == PickStatus.CONFIRMED)
            )
            detail.append(
                {
                    "tag": b.tag,
                    "status": b.status,
                    "held_by_ticket": holder.ticket_id if holder else None,
                }
            )
        raise DomainError(
            "部分物理原材已被其他领料单锁定，不能重复领同一根",
            code="bar_already_locked",
            extra={"conflicts": detail,
                   "next_action": "更换可用同规格原材，或等待对方退料/完工后再领"},
        )

    for bar in locked:
        bar.status = BarStatus.RESERVED
    ticket.status = PickStatus.CONFIRMED
    ticket.confirmed_by = user.id
    ticket.confirmed_at = utcnow()
    plan = await db.get(Plan, ticket.plan_id)
    if plan:
        plan.status = PlanStatus.LOCKED
    await audit(db, actor=user, action="pick.confirm", entity="pick_ticket", entity_id=ticket.id,
                payload={"bars": [b.tag for b in locked]})
    await db.flush()
    return {
        "ticket_id": ticket.id,
        "status": ticket.status,
        "locked_bars": [
            {"id": b.id, "tag": b.tag, "length_mm": b.measured_length_mm, "status": b.status} for b in locked
        ],
        "note": "已锁定物理原材。此时尚未开切，若退单可整根返库。",
    }


async def cancel_pick_ticket(db: AsyncSession, ticket_id: int, reason: str, user: User) -> dict:
    """取消领料. Uncut bars return whole; cut bars never become whole stock again."""
    from ..models import CutJob, ReworkTask

    ticket = await db.get(PickTicket, ticket_id, options=[selectinload(PickTicket.bar_links).selectinload(PickBar.bar)])
    if ticket is None:
        raise DomainError("领料单不存在", code="not_found")
    if ticket.status == PickStatus.CANCELLED:
        raise DomainError("领料单已取消", code="already_cancelled")
    if ticket.status != PickStatus.CONFIRMED:
        ticket.status = PickStatus.CANCELLED
        ticket.cancelled_reason = reason
        await db.flush()
        return {"ticket_id": ticket.id, "returned_whole": [], "kept_in_process": [], "note": "未确认领料，无物理原材被锁定"}

    locked_ids = [l.bar_id for l in ticket.bar_links]
    bars = (await db.scalars(select(Bar).where(Bar.id.in_(locked_ids)).order_by(Bar.id).with_for_update())).all()

    returned, kept = [], []
    for bar in bars:
        job = await db.scalar(
            select(CutJob).where(CutJob.bar_id == bar.id, CutJob.pick_ticket_id == ticket.id).order_by(CutJob.id.desc())
        )
        if job is None:
            bar.status = BarStatus.AVAILABLE
            returned.append({"tag": bar.tag, "length_mm": bar.measured_length_mm})
        else:
            bar.status = BarStatus.IN_PROCESS if job.status == "open" else BarStatus.CONSUMED
            kept.append({"tag": bar.tag, "job_id": job.id, "job_status": job.status})
            await audit(
                db, actor=user, action="pick.cancel_kept_bar", entity="bar", entity_id=bar.id,
                payload={"reason": "已开切，禁止回库为未加工整材", "ticket_id": ticket.id},
            )

    ticket.status = PickStatus.CANCELLED
    ticket.cancelled_reason = reason
    plan = await db.get(Plan, ticket.plan_id)
    if plan:
        plan.status = PlanStatus.CANCELLED

    db.add(
        ReworkTask(
            requirement_id=ticket.requirement_id,
            missing_length_mm=sum(pb.bar.measured_length_mm for pb in ticket.bar_links if pb.bar.status == BarStatus.CONSUMED),
            grade=plan.requirement.grade if plan else "A",
            quantity=len(kept),
            reason="cancel",
            detail=f"领料单 {ticket.code} 取消：{reason}",
        )
    )
    await audit(db, actor=user, action="pick.cancel", entity="pick_ticket", entity_id=ticket.id,
                payload={"reason": reason, "returned": returned, "kept": kept})
    await db.flush()
    return {
        "ticket_id": ticket.id,
        "returned_whole": returned,
        "kept_in_process": kept,
        "note": (
            "未开切的整材已返库；已开切的原材保持加工中，不能恢复为未加工整材，"
            "只能按实际切出的成品/余料/损耗登记，并由项目方确认补做。"
        ),
    }
