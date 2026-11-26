from __future__ import annotations

import hashlib
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from ..models import (
    AuditLog,
    Bar,
    BarStatus,
    CutEvent,
    CutJob,
    DeliveryItem,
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
    ReworkTask,
    User,
)
from .common import (
    KERF,
    REMNANT_MIN,
    DomainError,
    audit,
    next_code,
    recompute_requirement_progress,
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _overlaps_defect(start: int, end: int, zones: list[dict]) -> dict | None:
    for z in zones or []:
        zs, ze = int(z["start_mm"]), int(z["end_mm"])
        if start < ze and end > zs:
            return {"start_mm": zs, "end_mm": ze, "reason": z.get("reason", "")}
    return None


async def start_cut_job(db: AsyncSession, plan_bar_id: int, user: User) -> CutJob:
    plan_bar = await db.get(
        PlanBar,
        plan_bar_id,
        options=[selectinload(PlanBar.plan), selectinload(PlanBar.bar)],
    )
    if plan_bar is None:
        raise DomainError("排料明细不存在", code="not_found")
    plan = plan_bar.plan
    if plan.status not in (PlanStatus.LOCKED, PlanStatus.APPROVED):
        raise DomainError("方案尚未批准或已取消，不能开切", code="bad_plan_status")

    existing = await db.scalar(
        select(CutJob).where(CutJob.plan_bar_id == plan_bar.id, CutJob.status.in_(["open"]))
    )
    if existing:
        raise DomainError("该原材已有进行中的锯切作业", code="job_exists", extra={"job_id": existing.id})

    ticket = await db.scalar(
        select(PickTicket)
        .join(PickBar, PickBar.ticket_id == PickTicket.id)
        .where(
            PickTicket.plan_id == plan.id,
            PickTicket.status == PickStatus.CONFIRMED,
            PickBar.bar_id == plan_bar.bar_id,
        )
    )
    if ticket is None:
        raise DomainError(
            "该原材尚未由领料单确认锁定，不能开切",
            code="not_picked",
            extra={"next_action": "领料员先扫码并确认领料，锁定物理原材后再开切"},
        )

    bar = await db.get(Bar, plan_bar.bar_id, with_for_update=True)
    if bar is None:
        raise DomainError("原材不存在", code="not_found")
    if bar.status not in (BarStatus.RESERVED, BarStatus.IN_PROCESS):
        raise DomainError(
            f"原材 {bar.tag} 当前状态为 {bar.status}，不能开切",
            code="bad_bar_status",
            extra={"next_action": "检查是否已被他人领用或已完工"},
        )
    if bar.measured_length_mm < plan_bar.source_length_mm:
        raise DomainError(
            f"原材实测 {bar.measured_length_mm}mm 短于方案假设的 {plan_bar.source_length_mm}mm，须重新排料",
            code="length_mismatch",
        )

    bar.status = BarStatus.IN_PROCESS
    job = CutJob(
        code=await next_code(db, CutJob, "CJ"),
        bar_id=bar.id,
        plan_id=plan.id,
        plan_bar_id=plan_bar.id,
        pick_ticket_id=ticket.id,
        status="open",
        source_length_mm=bar.measured_length_mm,
    )
    db.add(job)
    await db.flush()
    await audit(db, actor=user, action="cut.start", entity="cut_job", entity_id=job.id,
                payload={"bar": bar.tag, "plan_bar_id": plan_bar.id})
    return job


async def report_cut(
    db: AsyncSession,
    job_id: int,
    *,
    piece_id: int,
    idempotency_key: str,
    user: User,
    measured_length_mm: int | None = None,
    note: str = "",
) -> dict:
    job = await db.get(CutJob, job_id, options=[selectinload(CutJob.bar), selectinload(CutJob.plan_bar)])
    if job is None:
        raise DomainError("锯切作业不存在", code="not_found")
    key = idempotency_key.strip()
    if not key:
        raise DomainError("必须提供幂等键（报工单号），防止重复报工", code="missing_idempotency_key")

    prior = await db.scalar(
        select(CutEvent).where(CutEvent.cut_job_id == job.id, CutEvent.idempotency_key == key)
    )
    if prior is not None:
        return {
            "duplicate": True,
            "message": "该报工单号已处理，返回首次结果，不重复扣料",
            "event": _event_dict(prior),
            "job": _job_dict(job),
        }

    if job.status != "open":
        raise DomainError("作业已关闭或取消，不能继续报工", code="job_closed")

    # Serialise cutting of one job.
    locked_job = await db.get(CutJob, job.id, with_for_update=True)
    piece = await db.get(Piece, piece_id)
    if piece is None or piece.plan_bar_id != job.plan_bar_id:
        raise DomainError("该成品不属于当前原材的排料方案", code="piece_mismatch")

    already = await db.scalar(select(CutEvent).where(CutEvent.piece_id == piece.id))
    if already is not None:
        raise DomainError(
            f"成品 {piece.code} 已报工（第 {already.cut_no} 刀），不能重复切同一件；请换下一件或核对工单",
            code="piece_already_cut",
            extra={"cut_no": already.cut_no, "event_id": already.id},
        )
    if piece.status != PieceStatus.PLANNED:
        raise DomainError(f"成品状态为 {piece.status}，不能报工", code="bad_piece_status")

    max_cut = await db.scalar(
        select(CutEvent.cut_no).where(CutEvent.cut_job_id == job.id).order_by(CutEvent.cut_no.desc())
    )
    expected_cut_no = (max_cut or 0) + 1
    if piece.cut_no != expected_cut_no:
        raise DomainError(
            f"必须按排料顺序逐刀报工：下一刀应为第 {expected_cut_no} 刀，提交的是第 {piece.cut_no} 刀",
            code="out_of_order",
            extra={"expected_cut_no": expected_cut_no, "next_piece_id": await _next_piece_id(db, job)},
        )

    start = piece.start_mm if piece.start_mm is not None else 0
    length = measured_length_mm or piece.length_mm
    if measured_length_mm is not None and measured_length_mm > piece.length_mm:
        raise DomainError("实测长度不能大于排料定尺", code="over_length")
    end = start + piece.length_mm  # planned geometry keeps start/end stable

    if locked_job.bar.defect_zones:
        hit = _overlaps_defect(start, end, locked_job.bar.defect_zones)
        if hit:
            raise DomainError(
                f"第 {piece.cut_no} 刀成品 {start}-{end}mm 与禁切区 {hit['start_mm']}-{hit['end_mm']}mm"
                f"（{hit['reason']}）重叠，禁止切出合格件",
                code="defect_zone_violation",
                extra={"zone": hit, "next_action": "退料并重新排料，或改用无缺陷原材"},
            )

    consumed = piece.length_mm + KERF
    remaining = locked_job.source_length_mm - locked_job.cut_length_mm - locked_job.kerf_total_mm
    if consumed > remaining:
        raise DomainError(
            f"剩余可用 {remaining}mm 不足以完成此刀（需成品 {piece.length_mm}mm + 锯缝 {KERF}mm）",
            code="insufficient_length",
            extra={"remaining_mm": remaining, "next_action": "结束本根并登记余料/少切，由项目方决定补做"},
        )

    event = CutEvent(
        cut_job_id=job.id,
        cut_no=piece.cut_no,
        piece_id=piece.id,
        length_mm=length,
        kerf_mm=KERF,
        start_mm=start,
        end_mm=end,
        idempotency_key=key,
        note=note,
        created_by=user.id,
    )
    db.add(event)
    piece.status = PieceStatus.CUT
    piece.cut_at = _now()
    piece.note = note
    # 实物真实长度随首刀固定下来：此后只能因实际裁短而减小，永不被"改字段"变长。
    if piece.actual_length_mm is None:
        piece.actual_length_mm = length
    locked_job.cut_length_mm += piece.length_mm
    locked_job.kerf_total_mm += KERF
    await db.flush()
    await audit(db, actor=user, action="cut.report", entity="cut_job", entity_id=job.id,
                payload={"cut_no": piece.cut_no, "piece": piece.code, "idempotency_key": key})

    remaining_after = locked_job.source_length_mm - locked_job.cut_length_mm - locked_job.kerf_total_mm
    return {
        "duplicate": False,
        "event": _event_dict(event),
        "job": _job_dict(locked_job),
        "remaining_mm": remaining_after,
        "conservation": _conservation(locked_job, scrap=0, offcut=None),
        "next_action": (
            "继续下一刀" if await _next_piece_id(db, job) else "本根已切完，请登记余料并结束作业"
        ),
    }


async def _next_piece_id(db: AsyncSession, job: CutJob) -> int | None:
    next_piece = await db.scalar(
        select(Piece)
        .where(Piece.plan_bar_id == job.plan_bar_id, Piece.status == PieceStatus.PLANNED)
        .order_by(Piece.cut_no)
        .limit(1)
    )
    return next_piece.id if next_piece else None


def _event_dict(e: CutEvent) -> dict:
    return {
        "id": e.id,
        "cut_no": e.cut_no,
        "piece_id": e.piece_id,
        "length_mm": e.length_mm,
        "kerf_mm": e.kerf_mm,
        "start_mm": e.start_mm,
        "end_mm": e.end_mm,
        "idempotency_key": e.idempotency_key,
        "created_at": e.created_at.isoformat() if e.created_at else None,
    }


def _job_dict(j: CutJob) -> dict:
    return {
        "id": j.id,
        "code": j.code,
        "status": j.status,
        "bar_id": j.bar_id,
        "source_length_mm": j.source_length_mm,
        "cut_length_mm": j.cut_length_mm,
        "kerf_total_mm": j.kerf_total_mm,
        "scrap_total_mm": j.scrap_total_mm,
        "offcut_mm": j.offcut_mm,
        "remaining_mm": j.source_length_mm - j.cut_length_mm - j.kerf_total_mm - j.scrap_total_mm - (j.offcut_mm or 0),
    }


def _conservation(job: CutJob, *, scrap: int, offcut: int | None) -> dict:
    used = job.cut_length_mm + job.kerf_total_mm + scrap + (offcut or 0)
    return {
        "source_mm": job.source_length_mm,
        "pieces_mm": job.cut_length_mm,
        "kerf_mm": job.kerf_total_mm,
        "scrap_mm": scrap,
        "offcut_mm": offcut,
        "accounted_mm": used,
        "balanced": used == job.source_length_mm,
    }


async def close_cut_job(
    db: AsyncSession,
    job_id: int,
    *,
    measured_offcut_mm: int | None,
    user: User,
    note: str = "",
    scrap_reason: str = "",
) -> dict:
    job = await db.get(
        CutJob,
        job_id,
        options=[selectinload(CutJob.bar), selectinload(CutJob.plan_bar), selectinload(CutJob.plan)],
    )
    if job is None:
        raise DomainError("锯切作业不存在", code="not_found")
    if job.status == "closed":
        raise DomainError("作业已关闭，不能重复关闭", code="already_closed")
    if job.status == "cancelled":
        raise DomainError("作业已取消", code="job_cancelled")

    locked = await db.get(CutJob, job.id, with_for_update=True)
    remaining = locked.source_length_mm - locked.cut_length_mm - locked.kerf_total_mm
    if remaining < 0:
        raise DomainError("作业台账出现负剩余，数据异常", code="ledger_error")

    if measured_offcut_mm is None:
        measured_offcut_mm = remaining
    if measured_offcut_mm < 0:
        raise DomainError("余料实测长度不能为负", code="invalid_offcut")
    if measured_offcut_mm > remaining:
        raise DomainError(
            f"实测余料 {measured_offcut_mm}mm 超过剩余 {remaining}mm，量测或报工有误",
            code="offcut_exceeds_remaining",
            extra={"remaining_mm": remaining},
        )
    scrap = remaining - measured_offcut_mm

    uncut = (
        await db.scalars(
            select(Piece).where(Piece.plan_bar_id == job.plan_bar_id, Piece.status == PieceStatus.PLANNED)
        )
    ).all()
    if uncut and measured_offcut_mm >= min(p.length_mm for p in uncut):
        # Offcut large enough for a remaining piece but they stopped: allowed, but
        # it means deliberate short cutting; record it, project decides later.
        note = (note + " | 少切：仍有可切件未完成").strip(" |")

    locked.scrap_total_mm = scrap
    locked.offcut_mm = measured_offcut_mm
    locked.status = "closed"
    locked.closed_at = _now()

    bar = await db.get(Bar, job.bar_id, with_for_update=True)
    if bar:
        bar.status = BarStatus.CONSUMED if measured_offcut_mm == 0 else BarStatus.IN_PROCESS

    remnant = None
    if measured_offcut_mm > 0:
        remnant = Remnant(
            code=await next_code(db, Remnant, "RM"),
            origin_bar_id=job.bar_id,
            plan_id=job.plan_id,
            plan_bar_id=job.plan_bar_id,
            planned_length_mm=job.plan_bar.planned_offcut_mm if job.plan_bar else None,
            measured_length_mm=measured_offcut_mm,
            status=RemnantStatus.CUT,
            note=(note or "实际切出，待余料验收") + (f" | {scrap_reason}" if scrap_reason else ""),
            cut_at=_now(),
            discarded_mm=scrap or None,
        )
        db.add(remnant)
        await db.flush()

    # Missing pieces become an explicit shortfall; never rewrite the old plan.
    missing_pieces = [
        {"id": p.id, "code": p.code, "length_mm": p.length_mm, "cut_no": p.cut_no} for p in uncut
    ]
    if missing_pieces:
        for p in uncut:
            db.add(
                ReworkTask(
                    requirement_id=job.plan.requirement_id,
                    piece_id=p.id,
                    missing_length_mm=p.length_mm,
                    grade=p.grade,
                    quantity=1,
                    reason="shortfall",
                    detail=f"切至一半停止/少切：原材 {bar.tag if bar else job.bar_id} 上第 {p.cut_no} 刀未完成",
                )
            )
            p.status = PieceStatus.REJECTED
            p.note = "少切/未完成，由项目方确认补做"

    await db.flush()
    await audit(db, actor=user, action="cut.close", entity="cut_job", entity_id=locked.id,
                payload={"measured_offcut_mm": measured_offcut_mm, "scrap_mm": scrap,
                         "missing_pieces": missing_pieces})
    return {
        "job": _job_dict(locked),
        "conservation": _conservation(locked, scrap=scrap, offcut=measured_offcut_mm),
        "remnant": (
            {"id": remnant.id, "code": remnant.code, "status": remnant.status, "measured_length_mm": measured_offcut_mm}
            if remnant else None
        ),
        "missing_pieces": missing_pieces,
        "next_action": (
            "余料送验收台量测；不足 1000mm 将不得取得可回用编号"
            if remnant else "本根已全部切完，无余料"
        ),
    }


async def accept_remnant(
    db: AsyncSession,
    remnant_id: int,
    *,
    measured_length_mm: int,
    user: User,
    grade: str | None = None,
    defect_zones: list[dict] | None = None,
    note: str = "",
) -> dict:
    """Inspector accepts a physically cut offcut; only then does it become stock."""
    remnant = await db.get(
        Remnant, remnant_id, options=[selectinload(Remnant.origin_bar)]
    )
    if remnant is None:
        raise DomainError("余料记录不存在", code="not_found")
    if remnant.status == RemnantStatus.ACCEPTED:
        raise DomainError("余料已验收，请勿重复入库", code="already_accepted")
    if remnant.status == RemnantStatus.PLANNED:
        raise DomainError(
            "该余料仍是排料图上的预计余料，尚未实际切出，不能验收入库",
            code="not_cut_yet",
            extra={"next_action": "先完成锯切并结束作业，登记实际切出的余料后再验收"},
        )
    if remnant.status != RemnantStatus.CUT:
        raise DomainError(f"余料状态 {remnant.status} 不可验收", code="bad_status")
    if measured_length_mm < 0:
        raise DomainError("实测长度不能为负", code="invalid_length")

    job = await db.scalar(
        select(CutJob).where(CutJob.plan_bar_id == remnant.plan_bar_id, CutJob.status == "closed").order_by(CutJob.id.desc())
    )
    if job is not None and measured_length_mm + job.cut_length_mm + job.kerf_total_mm > job.source_length_mm:
        raise DomainError(
            "实测余料 + 成品 + 锯缝超过原材总长，量测或报工有误",
            code="invalid_measurement",
            extra={"source_mm": job.source_length_mm, "pieces_mm": job.cut_length_mm,
                   "kerf_mm": job.kerf_total_mm, "max_offcut_mm": job.source_length_mm - job.cut_length_mm - job.kerf_total_mm},
        )

    if measured_length_mm >= REMNANT_MIN:
        tag = await next_code(db, Bar, "Y", field="tag")
        new_bar = Bar(
            tag=tag,
            material=remnant.origin_bar.material,
            grade=grade or remnant.origin_bar.grade,
            nominal_length_mm=measured_length_mm,
            measured_length_mm=measured_length_mm,
            defect_zones=defect_zones or [],
            location="A-RM",
            status=BarStatus.AVAILABLE,
            source_remnant_id=remnant.id,
            note=f"由余料 {remnant.code} 验收转入（原材 {remnant.origin_bar.tag}）",
        )
        db.add(new_bar)
        await db.flush()
        remnant.status = RemnantStatus.ACCEPTED
        remnant.measured_length_mm = measured_length_mm
        remnant.accepted_at = _now()
        remnant.accepted_stock_bar_id = new_bar.id
        remnant.discarded_mm = None
        if job is not None:
            _reconcile_job_offcut(job, remnant, measured_length_mm)
        await db.flush()
        await audit(db, actor=user, action="remnant.accept", entity="remnant", entity_id=remnant.id,
                    payload={"new_bar": tag, "measured_length_mm": measured_length_mm})
        return {
            "accepted": True,
            "remnant": {"id": remnant.id, "code": remnant.code, "status": remnant.status,
                        "measured_length_mm": measured_length_mm},
            "new_stock_bar": {"id": new_bar.id, "tag": new_bar.tag, "length_mm": new_bar.measured_length_mm},
            "message": f"余料 {measured_length_mm}mm ≥ 1000mm，已取得可回用编号 {new_bar.tag}",
        }

    # Below threshold: not inventory.  Difference goes to waste/scrap.
    remnant.status = RemnantStatus.REJECTED
    remnant.measured_length_mm = measured_length_mm
    remnant.note = (remnant.note + f" | 实测 {measured_length_mm}mm 低于 1000mm 门槛，不可回用").strip(" |")
    remnant.discarded_mm = measured_length_mm
    if job is not None:
        _reconcile_job_offcut(job, remnant, 0, extra_scrap=measured_length_mm)
    if note:
        remnant.note += f" | {note}"
    await db.flush()
    await audit(db, actor=user, action="remnant.reject", entity="remnant", entity_id=remnant.id,
                payload={"measured_length_mm": measured_length_mm})
    return {
        "accepted": False,
        "remnant": {"id": remnant.id, "code": remnant.code, "status": remnant.status,
                    "measured_length_mm": measured_length_mm},
        "new_stock_bar": None,
        "message": (
            f"余料实测 {measured_length_mm}mm 低于 1000mm 门槛，不取得可回用编号，"
            "按损耗登记；如需该短件另行补料"
        ),
        "next_action": "项目方确认是否补做；未达门槛的短段不得计入可售库存",
    }


def _reconcile_job_offcut(job: CutJob, remnant: Remnant, accepted_len: int, extra_scrap: int = 0) -> None:
    """Keep source = pieces + kerf + scrap + offcut after re-measurement."""
    if job.offcut_mm is None:
        return
    delta = job.offcut_mm - accepted_len
    if delta > 0:
        job.scrap_total_mm += delta
    elif delta < 0:
        # Measured longer than booked: reduce scrap, never exceed source.
        job.scrap_total_mm = max(0, job.scrap_total_mm + delta)
    job.offcut_mm = accepted_len
    if extra_scrap and accepted_len == 0:
        job.scrap_total_mm = job.source_length_mm - job.cut_length_mm - job.kerf_total_mm


async def sign_delivery(
    db: AsyncSession,
    requirement_id: int,
    *,
    items: list[dict],
    user: User,
    note: str = "",
) -> dict:
    requirement = await db.get(Requirement, requirement_id)
    if requirement is None:
        raise DomainError("需求不存在", code="not_found")
    if not items:
        raise DomainError("签收至少需要一条成品记录", code="empty_delivery")

    results = []
    for item in items:
        piece = await db.get(Piece, int(item["piece_id"]), with_for_update=True)
        if piece is None or piece.requirement_id != requirement_id:
            raise DomainError(f"成品 {item.get('piece_id')} 不属于该需求", code="piece_mismatch")
        if piece.status not in (PieceStatus.CUT, PieceStatus.ACCEPTED):
            raise DomainError(
                f"成品 {piece.code} 状态为 {piece.status}，尚未切出不能签收", code="not_cut"
            )
        accepted = bool(item.get("accepted", True))
        measured = item.get("measured_length_mm")
        delivery = await db.scalar(select(DeliveryItem).where(DeliveryItem.piece_id == piece.id))
        if delivery is None:
            delivery = DeliveryItem(requirement_id=requirement_id, piece_id=piece.id)
            db.add(delivery)
        delivery.accepted = accepted
        delivery.measured_length_mm = measured
        delivery.rework_required = bool(item.get("rework_required", False))
        delivery.note = item.get("note", "")
        delivery.signed_by = user.id
        delivery.signed_at = _now()

        if accepted:
            piece.status = PieceStatus.ACCEPTED
            piece.accepted_at = _now()
        else:
            piece.status = PieceStatus.REJECTED
            piece.note = item.get("note", "签收不合格")
            exists = await db.scalar(
                select(ReworkTask).where(
                    ReworkTask.requirement_id == requirement_id,
                    ReworkTask.piece_id == piece.id,
                    ReworkTask.reason == "reject",
                    ReworkTask.status != "closed",
                )
            )
            if exists is None:
                db.add(
                    ReworkTask(
                        requirement_id=requirement_id,
                        piece_id=piece.id,
                        missing_length_mm=piece.length_mm,
                        grade=piece.grade,
                        quantity=1,
                        reason="reject",
                        detail=f"成品 {piece.code} 签收不合格，需补做",
                    )
                )
        results.append({"piece_id": piece.id, "code": piece.code, "status": piece.status, "accepted": accepted})

    await db.flush()
    progress = await recompute_requirement_progress(db, requirement_id)
    # Create one shortfall task per missing line if none exists.
    if progress["total_missing"] > 0:
        open_tasks = {t["reason"] for t in progress["open_rework_tasks"]}
        if "shortfall" not in open_tasks:
            for line in progress["lines"]:
                if line["missing"] > 0:
                    db.add(
                        ReworkTask(
                            requirement_id=requirement_id,
                            missing_length_mm=line["length_mm"],
                            grade=requirement.grade,
                            quantity=line["missing"],
                            reason="shortfall",
                            detail=f"签收后缺件：{line['length_mm']}mm 缺 {line['missing']} 件",
                        )
                    )
            await db.flush()
            progress = await recompute_requirement_progress(db, requirement_id)
    await audit(db, actor=user, action="delivery.sign", entity="requirement", entity_id=requirement_id,
                payload={"items": results, "note": note})
    return {
        "requirement_id": requirement_id,
        "items": results,
        "progress": progress,
        "next_action": (
            "缺件已生成补做任务，请安排补料/补做" if progress["total_missing"] else "该需求已按实际成品齐套，可归档"
        ),
    }
