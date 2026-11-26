from __future__ import annotations

import json
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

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

KERF = 5
REMNANT_MIN = 1000


class DomainError(Exception):
    """Raised for business-rule violations; mapped to HTTP 409."""

    def __init__(self, message: str, code: str = "conflict", extra: dict | None = None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.extra = extra or {}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


async def audit(
    db: AsyncSession,
    *,
    actor: User | None,
    action: str,
    entity: str,
    entity_id: int | None,
    payload: dict | None = None,
) -> None:
    db.add(
        AuditLog(
            actor_id=actor.id if actor else None,
            action=action,
            entity=entity,
            entity_id=entity_id,
            payload=json.loads(json.dumps(payload or {}, ensure_ascii=False, default=str)),
        )
    )


def grade_allowed(bar_grade: str, line_grade: str, substitutable: list[str]) -> bool:
    return bar_grade == line_grade or bar_grade in (substitutable or [])


async def next_code(db: AsyncSession, model, prefix: str, field: str = "code") -> str:
    """Sequence code generation with a random suffix to avoid insert races."""
    import secrets

    count = await db.scalar(select(func.count()).select_from(model))
    ts = utcnow().strftime("%m%d%H%M%S")
    seq = int(count or 0) + 1
    for _ in range(100):
        code = f"{prefix}-{ts}-{seq:03d}{secrets.token_hex(2)}"
        exists = await db.scalar(select(model).where(getattr(model, field) == code))
        if not exists:
            return code
        seq += 1
    raise DomainError("编号生成失败，请重试", code="code_generation")


def plan_public_dict(plan: Plan, requirement: Requirement | None = None) -> dict:
    req = requirement or plan.requirement
    bars = []
    for pb in sorted(plan.bars, key=lambda x: x.seq):
        segs = pb.segments or []
        pieces_mm = sum(s["length_mm"] for s in segs if s["type"] == "cut")
        kerf_mm = sum(s.get("kerf_mm", 0) for s in segs if s["type"] == "cut")
        defect_mm = sum(s["length_mm"] for s in segs if s["type"] == "defect")
        leftover_mm = sum(s["length_mm"] for s in segs if s["type"] == "offcut")
        bars.append(
            {
                "plan_bar_id": pb.id,
                "bar_id": pb.bar_id,
                "tag": pb.bar.tag,
                "seq": pb.seq,
                "material": pb.bar.material,
                "grade": pb.bar.grade,
                "length_mm": pb.source_length_mm,
                "defect_zones": pb.bar.defect_zones,
                "segments": pb.segments,
                "planned_piece_count": pb.planned_piece_count,
                "total_kerf_mm": pb.total_kerf_mm,
                "planned_offcut_mm": pb.planned_offcut_mm,
                "reusable_offcut": pb.reusable_offcut,
                "conservation": {
                    "source": pb.source_length_mm,
                    "pieces": pieces_mm,
                    "kerf": kerf_mm,
                    "defect": defect_mm,
                    "leftover": leftover_mm,
                    "balanced": pieces_mm + kerf_mm + defect_mm + leftover_mm == pb.source_length_mm,
                },
            }
        )
    return {
        "id": plan.id,
        "strategy": plan.strategy,
        "strategy_label": plan.strategy_label,
        "status": plan.status,
        "objective_note": plan.objective_note,
        "tradeoff": plan.tradeoff,
        "summary": plan.summary,
        "requirement": {
            "id": req.id,
            "code": req.code,
            "project": req.project,
            "grade": req.grade,
            "substitutable_grades": req.substitutable_grades,
            "needed_by": req.needed_by,
            "lines": [
                {
                    "id": line.id,
                    "length_mm": line.length_mm,
                    "quantity": line.quantity,
                    "grade": line.grade,
                    "substitutable_grades": line.substitutable_grades,
                }
                for line in req.lines
            ],
        },
        "bars": bars,
        "created_at": plan.created_at.isoformat() if plan.created_at else None,
        "approved_at": plan.approved_at.isoformat() if plan.approved_at else None,
    }


async def recompute_requirement_progress(db: AsyncSession, requirement_id: int) -> dict:
    """Actual output accounting — never derived from the plan's expectations."""
    req = await db.get(Requirement, requirement_id)
    pieces = (
        await db.scalars(
            select(Piece).where(Piece.requirement_id == requirement_id, Piece.status != PieceStatus.PLANNED)
        )
    ).all()
    # Counting actual output is per physical piece, so cancelled plans' uncut
    # leftovers (still PLANNED) can never inflate progress.
    accepted = [p for p in pieces if p.status == PieceStatus.ACCEPTED]
    cut_ok = [p for p in pieces if p.status in (PieceStatus.CUT, PieceStatus.ACCEPTED)]

    lines_out = []
    total_missing = 0
    for line in req.lines:
        got = [p for p in accepted if p.length_mm == line.length_mm]
        total_missing += max(0, line.quantity - len(got))
        lines_out.append(
            {
                "line_id": line.id,
                "length_mm": line.length_mm,
                "required": line.quantity,
                "accepted": len(got),
                "missing": max(0, line.quantity - len(got)),
                "cut_pending_accept": len([p for p in cut_ok if p.length_mm == line.length_mm]) - len(got),
            }
        )
    open_rework = (
        await db.scalars(
            select(ReworkTask).where(ReworkTask.requirement_id == requirement_id, ReworkTask.status != "closed")
        )
    ).all()
    return {
        "requirement_id": requirement_id,
        "lines": lines_out,
        "total_required": sum(line.quantity for line in req.lines),
        "total_accepted": len(accepted),
        "total_cut": len(cut_ok),
        "total_missing": total_missing,
        "shortfall": any(x["missing"] > 0 for x in lines_out),
        "open_rework_tasks": [
            {
                "id": t.id,
                "reason": t.reason,
                "length_mm": t.missing_length_mm,
                "quantity": t.quantity,
                "grade": t.grade,
                "status": t.status,
                "detail": t.detail,
            }
            for t in open_rework
        ],
    }


async def bar_snapshot_dict(db: AsyncSession, bar: Bar) -> dict:
    """Inventory truth: a bar's status + what the ledger says happened to it."""
    jobs = (
        await db.scalars(
            select(CutJob).where(CutJob.bar_id == bar.id).order_by(CutJob.id)
        )
    ).all()
    remnants = (
        await db.scalars(select(Remnant).where(Remnant.origin_bar_id == bar.id).order_by(Remnant.id))
    ).all()
    active_pick = await db.scalar(
        select(PickBar)
        .join(PickTicket, PickBar.ticket_id == PickTicket.id)
        .where(PickBar.bar_id == bar.id, PickTicket.status == PickStatus.CONFIRMED)
    )
    return {
        "id": bar.id,
        "tag": bar.tag,
        "material": bar.material,
        "grade": bar.grade,
        "nominal_length_mm": bar.nominal_length_mm,
        "measured_length_mm": bar.measured_length_mm,
        "defect_zones": bar.defect_zones,
        "status": bar.status,
        "location": bar.location,
        "note": bar.note,
        "active_pick_ticket_id": active_pick.ticket_id if active_pick else None,
        "cut_jobs": [
            {
                "id": j.id,
                "code": j.code,
                "status": j.status,
                "source_length_mm": j.source_length_mm,
                "cut_length_mm": j.cut_length_mm,
                "kerf_total_mm": j.kerf_total_mm,
                "scrap_total_mm": j.scrap_total_mm,
                "offcut_mm": j.offcut_mm,
            }
            for j in jobs
        ],
        "remnants": [
            {
                "id": r.id,
                "code": r.code,
                "status": r.status,
                "planned_length_mm": r.planned_length_mm,
                "measured_length_mm": r.measured_length_mm,
                "discarded_mm": r.discarded_mm,
            }
            for r in remnants
        ],
    }
