"""设计改量与成品改制服务。

核心原则（与排料/锯切服务一致，实物事实优先于单据字段）：

* 成品的当前实物长度（``Piece.actual_length_mm``）、孔位（``holes``）、饰面
  （``finish_status``）终身保留；改制只能让实物因实际裁短而变短，**短件不能靠
  修改尺寸字段变长**，已钻孔的件不能被重新当作无孔坯料。
* 批准一张改制单之前，只产出「可改制 / 需补做 / 转余件 / 已安装不可直接处理」
  四类清单与两种处置策略（保留归属 keep / 允许范围内重匹配 rematch），绝不
  一键覆盖订单。
* 每次裁短都是真实一刀：成品新长 + 5mm 锯缝 + 余段 + 损耗守恒；被裁去的长度
  要先扣锯缝，剩下的才是可登记余段，且仍须量测验收才能成为库存。
* 已搬到现场但未安装的实物必须先扫码核对（退回补证）才能改制，不能远程当已回仓。
* 件位标识按版本管理：换版即作废旧标，安装现场始终只能收到 active 标识。
"""
from __future__ import annotations

import itertools
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from ..models import (
    Bar,
    BarStatus,
    ChangeAction,
    ChangeOrder,
    ChangeOrderLine,
    ChangeOrderStatus,
    ChangeStrategy,
    ModifyAction,
    ModifyJob,
    Piece,
    PieceSiteStatus,
    PieceStatus,
    PieceTag,
    PieceTagStatus,
    PickStatus,
    PickTicket,
    Remnant,
    RemnantStatus,
    ReturnProof,
    ReworkTask,
    User,
)
from .common import KERF, DomainError, audit, next_code

# 改制单终态：处于这些状态的单子不再占用成品。
_TERMINAL = {ChangeOrderStatus.COMPLETED, ChangeOrderStatus.WITHDRAWN}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _actual_len(piece: Piece) -> int:
    """实物真实长度；尚未单独登记时以切出定尺为准（只会偏小，不会被改写变大）。"""
    return piece.actual_length_mm if piece.actual_length_mm is not None else piece.length_mm


def _is_physical(piece: Piece) -> bool:
    return piece.status in (PieceStatus.CUT, PieceStatus.ACCEPTED, PieceStatus.SURPLUS)


def _hole_count(piece: Piece | None) -> int:
    return len(piece.holes or []) if piece else 0


def _holes_compatible(candidate: Piece, target_old_piece: Piece | None) -> bool:
    """孔位相容：已钻孔的件不能放到无孔件位（不能当无孔坯料），孔数还须一致。"""
    return _hole_count(candidate) == _hole_count(target_old_piece)


def _finish_compatible(candidate: Piece) -> bool:
    # 饰面损伤的件不再互换到其它件位，只能在原位评估改制或转余件。
    return candidate.finish_status != "damaged"


def _can_trim(piece: Piece, target_mm: int) -> bool:
    """能否靠一刀裁短得到目标长度：实物须至少长出 目标+锯缝；等长则无需动刀。"""
    actual = _actual_len(piece)
    return actual >= target_mm + KERF or actual == target_mm


def _trim_numbers(piece: Piece, target_mm: int) -> dict:
    actual = _actual_len(piece)
    if actual == target_mm:
        return {"trim_mm": 0, "kerf_mm": 0, "offcut_mm": 0, "zero_cut": True}
    trim = actual - target_mm
    kerf = KERF
    offcut = trim - kerf  # 被裁去的部分先扣锯缝，余下才是可登记余段
    return {"trim_mm": trim, "kerf_mm": kerf, "offcut_mm": max(offcut, 0), "zero_cut": False}


# --------------------------------------------------------------------- 申请录入


async def create_change_order(
    db: AsyncSession,
    *,
    requirement_id: int,
    title: str,
    reason: str,
    lines: list[dict],
    swap_allowed: bool,
    customer_confirmed: bool,
    customer_reference: str,
    user: User,
) -> ChangeOrder:
    if not lines:
        raise DomainError("改制单至少需要一行变更（旧安装位/旧尺寸/新尺寸）", code="empty_lines")
    from ..models import Requirement

    requirement = await db.get(Requirement, requirement_id)
    if requirement is None:
        raise DomainError("需求不存在", code="not_found")

    seen_positions: set[str] = set()
    for line in lines:
        pos = str(line["old_position"]).strip()
        if not pos:
            raise DomainError("每行都必须填写旧安装位", code="missing_position")
        if pos in seen_positions:
            raise DomainError(f"安装位 {pos} 在同一改制单中出现多次", code="duplicate_position")
        seen_positions.add(pos)
        if int(line["new_length_mm"]) <= 0 or int(line["old_length_mm"]) <= 0:
            raise DomainError("旧尺寸与新尺寸必须为正数", code="invalid_length")
        if line.get("scope") not in (None, "", "uninstalled_only", "all"):
            raise DomainError("生效范围只能是 uninstalled_only 或 all", code="invalid_scope")

    order = ChangeOrder(
        code=await next_code(db, ChangeOrder, "CHG"),
        requirement_id=requirement_id,
        title=title or "设计尺寸变更",
        reason=reason,
        swap_allowed=bool(swap_allowed),
        customer_confirmed=bool(customer_confirmed),
        customer_reference=customer_reference or "",
        status=ChangeOrderStatus.DRAFT,
        created_by=user.id,
    )
    db.add(order)
    await db.flush()
    for line in lines:
        db.add(
            ChangeOrderLine(
                change_order_id=order.id,
                old_position=line["old_position"],
                old_length_mm=int(line["old_length_mm"]),
                new_length_mm=int(line["new_length_mm"]),
                scope=line.get("scope") or "uninstalled_only",
                customer_confirmed=bool(line.get("customer_confirmed", customer_confirmed)),
                note=line.get("note", ""),
            )
        )
    await db.flush()
    await audit(db, actor=user, action="change.create", entity="change_order", entity_id=order.id,
                payload={"positions": sorted(seen_positions), "swap_allowed": swap_allowed})
    return order


async def _ensure_piece_not_busy(db: AsyncSession, piece_id: int, *, exclude_order_id: int | None = None) -> None:
    existing = await db.scalar(
        select(ChangeAction)
        .join(ChangeOrder, ChangeAction.change_order_id == ChangeOrder.id)
        .where(
            ChangeAction.piece_id == piece_id,
            ChangeOrder.status.notin_(list(_TERMINAL)),
            *( [ChangeAction.change_order_id != exclude_order_id] if exclude_order_id else [] ),
        )
    )
    if existing is not None:
        raise DomainError(
            f"该成品已挂在另一张未结案改制单的动作中，不能被两张变更单同时引用",
            code="piece_already_on_change_order",
            extra={"conflict_action_id": existing.id, "change_order_id": existing.change_order_id},
        )


async def _position_pieces(db: AsyncSession, requirement_id: int) -> dict[str, list[Piece]]:
    pieces = (
        await db.scalars(
            select(Piece)
            .where(Piece.requirement_id == requirement_id)
            .where(Piece.install_position.is_not(None))
            .order_by(Piece.id)
        )
    ).all()
    out: dict[str, list[Piece]] = {}
    for p in pieces:
        if _is_physical(p):
            out.setdefault(p.install_position, []).append(p)
    return out


# ---------------------------------------------------------------------- 预览


async def preview_change_order(db: AsyncSession, order: ChangeOrder) -> dict:
    by_position = await _position_pieces(db, order.requirement_id)
    targets = [
        {
            "position": ln.old_position,
            "old_length_mm": ln.old_length_mm,
            "new_length_mm": ln.new_length_mm,
            "scope": ln.scope,
        }
        for ln in sorted(order.lines, key=lambda l: l.old_position)
    ]

    async def stock_for(target_mm: int) -> Bar | None:
        return await db.scalar(
            select(Bar)
            .where(Bar.status == BarStatus.AVAILABLE)
            .where(Bar.measured_length_mm >= target_mm + KERF)
            .order_by(Bar.measured_length_mm, Bar.tag)
            .limit(1)
        )

    keep = await _preview_keep(db, targets, by_position, stock_for)
    rematch = await _preview_rematch(db, targets, by_position, stock_for) if order.swap_allowed else None
    preview = {
        "kerf_mm": KERF,
        "strategies": {"keep": keep, "rematch": rematch},
        "customer_promise": _customer_promise(order, targets, keep, rematch),
        "physical_facts": _physical_facts(by_position),
    }
    order.preview = preview
    await db.flush()
    return preview


def _piece_card(piece: Piece) -> dict:
    return {
        "piece_id": piece.id,
        "code": piece.code,
        "actual_length_mm": _actual_len(piece),
        "holes": piece.holes or [],
        "hole_count": _hole_count(piece),
        "finish_status": piece.finish_status,
        "site_status": piece.site_status,
        "position": piece.install_position,
        "status": piece.status,
    }


def _physical_facts(by_position: dict[str, list[Piece]]) -> list[dict]:
    return [
        {"position": pos, "pieces": [_piece_card(p) for p in plist]}
        for pos, plist in sorted(by_position.items())
    ]


async def _preview_keep(db, targets, by_position, stock_for) -> dict:
    """保留归属：旧件尽量留在原安装位；不够长就转余件并为该件位补开原材。"""
    actions: list[dict] = []
    for t in targets:
        pos, new_len = t["position"], t["new_length_mm"]
        plist = by_position.get(pos, [])
        piece = plist[-1] if plist else None
        if piece is None:
            bar = await stock_for(new_len)
            actions.append(_remake_dict(None, pos, new_len, bar, "该安装位当前没有实物成品，须补做"))
            continue
        if piece.site_status == PieceSiteStatus.INSTALLED:
            actions.append(_blocked_dict(piece, pos, new_len, "成品已安装，不能在改制单中直接处理，须现场拆装工单另行处置"))
            continue
        if _can_trim(piece, new_len):
            nums = _trim_numbers(piece, new_len)
            note = "等长无需动刀，仅换发件位标识" if nums["zero_cut"] else "原位裁短，孔位与饰面状态保留"
            if _hole_count(piece):
                note += "；含已钻孔，按原孔位核验，不得当作无孔坯料"
            actions.append(
                {
                    "action": ModifyAction.REWORK.value,
                    "piece": _piece_card(piece),
                    "source_position": pos,
                    "target_position": pos,
                    "from_length_mm": _actual_len(piece),
                    "target_length_mm": new_len,
                    **nums,
                    "relabel": True,
                    "constraint_note": note,
                    "stock_bar": None,
                }
            )
        else:
            # 实物短于新尺寸：短件不能变长 → 转余件 + 补做。
            bar = await stock_for(new_len)
            actions.append(
                {
                    "action": ModifyAction.SURPLUS.value,
                    "piece": _piece_card(piece),
                    "source_position": pos,
                    "target_position": None,
                    "from_length_mm": _actual_len(piece),
                    "target_length_mm": new_len,
                    "trim_mm": 0, "kerf_mm": 0, "offcut_mm": 0, "zero_cut": False,
                    "relabel": False,
                    "constraint_note": f"实物 {_actual_len(piece)}mm 短于新尺寸 {new_len}mm，不能改字段变长，转余件保留",
                    "stock_bar": None,
                }
            )
            actions.append(_remake_dict(None, pos, new_len, bar, f"原 {piece.code} 转余件，该件位须补开原材"))
    return _strategy_summary("keep", "保留归属（减少归属变更与现场重贴标）", actions)


async def _preview_rematch(db, targets, by_position, stock_for) -> dict:
    """在客户允许互换的范围内，为受影响件位上的未安装成品寻找最优再匹配。

    重匹配边界：只有「变更行涉及的安装位」上当前挂着的未安装实物进入匹配池；
    其它件位的成品不在本次变更范围内，保持不动。已安装件不参与，直接 blocked。
    """
    target_positions = [t["position"] for t in targets]
    target_set = set(target_positions)
    # 已安装件不进入匹配池，直接 blocked 并保留原件位。
    pool: list[Piece] = []
    fixed: list[dict] = []
    for pos, plist in by_position.items():
        if pos not in target_set:
            continue
        for p in plist:
            if p.site_status == PieceSiteStatus.INSTALLED:
                target = next((t for t in targets if t["position"] == pos), None)
                fixed.append(_blocked_dict(p, pos, target["new_length_mm"] if target else _actual_len(p),
                                           "成品已安装，不参与重匹配"))
            else:
                pool.append(p)

    old_piece_by_pos = {pos: (by_position.get(pos) or [None])[-1] for pos in target_positions}

    best = None
    block_notes: dict[int, list[str]] = {}
    # 每个目标件位选一个池内件或 None(补做)；枚举小规模指派，取复用最多、损耗最小。
    choices = list(pool) + [None]
    for assignment in itertools.permutations(choices, len(target_positions)):
        used = [a for a in assignment if a is not None]
        if len({p.id for p in used}) != len(used):
            continue
        candidate_actions, feasible, remakes, trim_loss, relabels, kerf_total = [], True, 0, 0, 0, 0
        used_ids = {p.id for p in used}
        for t, piece in zip(targets, assignment):
            pos, new_len = t["position"], t["new_length_mm"]
            old_piece = old_piece_by_pos.get(pos)
            if piece is None:
                # 纯重匹配的目标是不补开原材；需要补做即视为重匹配不可行，
                # 补开原材的处置交给「保留归属」策略。
                feasible = False
                bar = await stock_for(new_len)
                candidate_actions.append(_remake_dict(None, pos, new_len, bar, "重匹配后该件位无可用成品，须补做"))
                remakes += 1
                continue
            if not (_can_trim(piece, new_len)
                    and _holes_compatible(piece, old_piece)
                    and _finish_compatible(piece)):
                feasible = False
                reason = _rematch_block_reason(piece, old_piece, new_len)
                block_notes.setdefault(piece.id, [])
                if reason not in block_notes[piece.id]:
                    block_notes[piece.id].append(reason)
                candidate_actions.append(
                    _blocked_dict(piece, pos, new_len, reason)
                )
                continue
            nums = _trim_numbers(piece, new_len)
            moved = piece.install_position != pos
            if moved:
                relabels += 1
            trim_loss += nums["trim_mm"]
            kerf_total += nums["kerf_mm"]
            note = "重匹配换件位，须撤销旧标并重新交接" if moved else "件位不变，原位裁短"
            if _hole_count(piece):
                note += "；孔位数与目标件位一致，仍按钻孔件核验"
            candidate_actions.append(
                {
                    "action": ModifyAction.REWORK.value,
                    "piece": _piece_card(piece),
                    "source_position": piece.install_position,
                    "target_position": pos,
                    "from_length_mm": _actual_len(piece),
                    "target_length_mm": new_len,
                    **nums,
                    "relabel": True,
                    "constraint_note": note,
                    "stock_bar": None,
                }
            )
        # 未被指派的池内件 → 转余件。
        for p in pool:
            if p.id not in used_ids:
                candidate_actions.append(
                    {
                        "action": ModifyAction.SURPLUS.value,
                        "piece": _piece_card(p),
                        "source_position": p.install_position,
                        "target_position": None,
                        "from_length_mm": _actual_len(p),
                        "target_length_mm": 0,
                        "trim_mm": 0, "kerf_mm": 0, "offcut_mm": 0, "zero_cut": False,
                        "relabel": False,
                        "constraint_note": "重匹配后无件位可去，转余件保留实物",
                        "stock_bar": None,
                    }
                )
        if not feasible:
            continue
        score = (remakes, trim_loss, relabels, kerf_total)
        if best is None or score < best[0]:
            best = (score, candidate_actions)

    if best is None:
        # 找不到纯重匹配（孔位/长度/饰面限制）：把受限实物逐件列为 blocked 并给出
        # 枚举中出现过的全部原因，再逐件位给出补做建议，绝不静默覆盖订单。
        actions = list(fixed)
        blocked_piece_ids = {a["piece"]["piece_id"] for a in actions if a.get("piece")}
        for p in pool:
            if p.id in blocked_piece_ids:
                continue
            notes = block_notes.get(p.id) or ["在当前孔位/长度/饰面限制下无可互换件位"]
            actions.append(
                _blocked_dict(p, p.install_position or "",
                              next((t["new_length_mm"] for t in targets if t["position"] == p.install_position),
                                   _actual_len(p)),
                              "；".join(notes))
            )
        covered = {a.get("target_position") for a in actions}
        for t in targets:
            if t["position"] not in covered:
                bar = await stock_for(t["new_length_mm"])
                actions.append(_remake_dict(None, t["position"], t["new_length_mm"], bar, "无可行重匹配"))
        summary = _strategy_summary("rematch", "重新匹配（客户允许互换件位）", actions)
        summary["feasible"] = False
        return summary

    return _strategy_summary("rematch", "重新匹配（客户允许互换件位）", fixed + best[1])


def _rematch_block_reason(piece: Piece, old_piece: Piece | None, new_len: int) -> str:
    if not _can_trim(piece, new_len):
        return f"实物 {_actual_len(piece)}mm 不足新尺寸 {new_len}mm（含 {KERF}mm 锯缝），短件不能变长"
    if not _holes_compatible(piece, old_piece):
        return f"孔位不相容：候选件 {_hole_count(piece)} 孔，目标件位 {_hole_count(old_piece)} 孔；已钻孔件不能当无孔坯料"
    if not _finish_compatible(piece):
        return "饰面损伤，不能互换到其它件位"
    return "不满足改制限制"


def _remake_dict(piece, position: str, new_len: int, bar: Bar | None, note: str) -> dict:
    return {
        "action": ModifyAction.REMAKE.value,
        "piece": _piece_card(piece) if piece else None,
        "source_position": None,
        "target_position": position,
        "from_length_mm": None,
        "target_length_mm": new_len,
        "trim_mm": 0, "kerf_mm": 0, "offcut_mm": 0, "zero_cut": False,
        "relabel": True,
        "constraint_note": note,
        "stock_bar": (
            {"bar_id": bar.id, "tag": bar.tag, "measured_length_mm": bar.measured_length_mm}
            if bar else None
        ),
        "stock_available": bar is not None,
    }


def _blocked_dict(piece: Piece, position: str, new_len: int, note: str) -> dict:
    return {
        "action": ModifyAction.BLOCKED.value,
        "piece": _piece_card(piece),
        "source_position": piece.install_position,
        "target_position": position,
        "from_length_mm": _actual_len(piece),
        "target_length_mm": new_len,
        "trim_mm": 0, "kerf_mm": 0, "offcut_mm": 0, "zero_cut": False,
        "relabel": False,
        "constraint_note": note,
        "stock_bar": None,
    }


def _strategy_summary(key: str, label: str, actions: list[dict]) -> dict:
    def count(name):
        return len([a for a in actions if a["action"] == name])

    remakes = [a for a in actions if a["action"] == ModifyAction.REMAKE.value]
    missing_stock = [a for a in remakes if not a.get("stock_available")]
    return {
        "key": key,
        "label": label,
        "feasible": not missing_stock,
        "actions": actions,
        "lists": {
            ModifyAction.REWORK.value: [a for a in actions if a["action"] == ModifyAction.REWORK.value],
            ModifyAction.REMAKE.value: remakes,
            ModifyAction.SURPLUS.value: [a for a in actions if a["action"] == ModifyAction.SURPLUS.value],
            ModifyAction.BLOCKED.value: [a for a in actions if a["action"] == ModifyAction.BLOCKED.value],
        },
        "summary": {
            "rework_count": count(ModifyAction.REWORK.value),
            "remake_count": count(ModifyAction.REMAKE.value),
            "surplus_count": count(ModifyAction.SURPLUS.value),
            "blocked_count": count(ModifyAction.BLOCKED.value),
            "relabel_count": len([a for a in actions if a.get("relabel")]),
            "total_kerf_mm": sum(a["kerf_mm"] for a in actions),
            "total_trim_mm": sum(a["trim_mm"] for a in actions),
            "new_raw_bars": [a["stock_bar"] for a in remakes if a.get("stock_bar")],
            "missing_stock_positions": [a["target_position"] for a in missing_stock],
        },
    }


def _customer_promise(order: ChangeOrder, targets, keep, rematch) -> dict:
    """客户在批准前看到的承诺：每个件位的新尺寸与两种处置代价。"""
    def promise(strategy):
        if not strategy:
            return None
        return {
            "positions": [
                {
                    "position": t["position"],
                    "new_length_mm": t["new_length_mm"],
                    "handling": next(
                        (a["action"] for a in strategy["actions"] if a.get("target_position") == t["position"]),
                        "pending",
                    ),
                }
                for t in targets
            ],
            "remake_count": strategy["summary"]["remake_count"],
            "surplus_count": strategy["summary"]["surplus_count"],
            "relabel_count": strategy["summary"]["relabel_count"],
        }

    return {
        "customer_reference": order.customer_reference,
        "customer_confirmed": order.customer_confirmed,
        "swap_allowed": order.swap_allowed,
        "keep": promise(keep),
        "rematch": promise(rematch),
    }


# ---------------------------------------------------------------------- 批准


async def approve_change_order(db: AsyncSession, order_id: int, strategy: str, user: User) -> ChangeOrder:
    order = await db.get(
        ChangeOrder, order_id,
        options=[selectinload(ChangeOrder.lines), selectinload(ChangeOrder.actions)],
    )
    if order is None:
        raise DomainError("改制单不存在", code="not_found")
    if order.status != ChangeOrderStatus.DRAFT:
        raise DomainError(f"改制单状态为 {order.status}，不能批准", code="bad_status")
    if not order.customer_confirmed:
        raise DomainError("客户尚未确认，不能批准改制单", code="customer_not_confirmed")
    if any(not ln.customer_confirmed for ln in order.lines):
        raise DomainError("存在未逐行客户确认的变更行", code="line_not_confirmed")
    if strategy not in (ChangeStrategy.KEEP.value, ChangeStrategy.REMATCH.value):
        raise DomainError("策略只能是 keep 或 rematch", code="invalid_strategy")
    if strategy == ChangeStrategy.REMATCH.value and not order.swap_allowed:
        raise DomainError("客户未允许互换安装位，不能采用重匹配策略", code="swap_not_allowed")

    preview = order.preview or await preview_change_order(db, order)
    plan = preview["strategies"].get(strategy)
    if not plan or not plan.get("feasible"):
        raise DomainError(
            "所选策略当前不可行（存在缺料或受限件位），请先补库存或改用另一策略",
            code="strategy_infeasible",
            extra={"missing_stock_positions": (plan or {}).get("summary", {}).get("missing_stock_positions", [])},
        )

    order.chosen_strategy = strategy
    order.status = ChangeOrderStatus.APPROVED
    order.approved_by = user.id
    order.approved_at = _now()

    # 1) 落地逐件动作，并校验同一成品不被两张未结案改制单引用。
    created_actions: list[ChangeAction] = []
    for item in plan["actions"]:
        piece_id = item["piece"]["piece_id"] if item.get("piece") else None
        if piece_id is not None:
            await _ensure_piece_not_busy(db, piece_id, exclude_order_id=order.id)
        action = ChangeAction(
            change_order_id=order.id,
            action=item["action"],
            piece_id=piece_id,
            source_position=item.get("source_position"),
            target_position=item.get("target_position"),
            from_length_mm=item.get("from_length_mm"),
            target_length_mm=item["target_length_mm"],
            kerf_mm=item.get("kerf_mm", 0),
            expected_trim_mm=item.get("trim_mm", 0),
            expected_offcut_mm=item.get("offcut_mm", 0),
            source_bar_id=(item.get("stock_bar") or {}).get("bar_id") if item.get("stock_bar") else None,
            constraint_note=item.get("constraint_note", ""),
            status="blocked" if item["action"] == ModifyAction.BLOCKED.value else "pending",
            detail={"zero_cut": item.get("zero_cut", False), "relabel": item.get("relabel", False)},
        )
        db.add(action)
        created_actions.append(action)
    await db.flush()

    # 2) 尚未领取（未确认）的旧出库指令失效；已锁定/已开切的实物不动。
    tickets = (
        await db.scalars(
            select(PickTicket)
            .where(PickTicket.requirement_id == order.requirement_id)
            .where(PickTicket.status == PickStatus.PENDING)
        )
    ).all()
    for ticket in tickets:
        ticket.status = PickStatus.CANCELLED
        ticket.cancelled_reason = f"改制单 {order.code} 批准：尚未领取的旧出库指令失效"
        await audit(db, actor=user, action="change.void_pick_ticket", entity="pick_ticket",
                    entity_id=ticket.id, payload={"change_order_id": order.id})

    # 3) 作废旧件位标识（blocked 的已安装件保持现状，不触动其现场标识）；
    #    新标在动作完成时才发，现场过渡期只认 active 标识。
    for action in created_actions:
        if action.piece_id is None or action.action == ModifyAction.BLOCKED.value:
            continue
        active_tag = await db.scalar(
            select(PieceTag).where(
                PieceTag.piece_id == action.piece_id, PieceTag.status == PieceTagStatus.ACTIVE
            )
        )
        if active_tag is not None:
            active_tag.status = PieceTagStatus.VOID
            active_tag.void_reason = f"改制单 {order.code} 批准换版"
            active_tag.voided_at = _now()
            active_tag.change_order_id = order.id

    # 4) 补做动作：占用原材并预建补做成品（PLANNED），让原材占用可核对。
    for action in created_actions:
        if action.action != ModifyAction.REMAKE.value or action.source_bar_id is None:
            continue
        bar = await db.get(Bar, action.source_bar_id, with_for_update=True)
        if bar is None or bar.status != BarStatus.AVAILABLE:
            raise DomainError(
                f"补做原材 {(bar.tag if bar else action.source_bar_id)} 已不可用，请重新预览",
                code="stock_changed",
            )
        bar.status = BarStatus.RESERVED
        bar.note = (bar.note + f" | 改制单 {order.code} 补做占用（件位 {action.target_position}）").strip(" |")
        from ..models import Requirement

        requirement = await db.get(Requirement, order.requirement_id)
        new_piece = Piece(
            code=await next_code(db, Piece, "PC-R"),
            requirement_id=order.requirement_id,
            grade=bar.grade,
            length_mm=action.target_length_mm,
            bar_id=bar.id,
            status=PieceStatus.PLANNED,
            install_position=action.target_position,
            finish_status="none",
            note=f"改制单 {order.code} 补做件，目标件位 {action.target_position}",
        )
        db.add(new_piece)
        await db.flush()
        action.replacement_piece_id = new_piece.id
        db.add(
            ReworkTask(
                requirement_id=order.requirement_id,
                piece_id=new_piece.id,
                missing_length_mm=action.target_length_mm,
                grade=bar.grade,
                quantity=1,
                reason="change_remake",
                detail=f"改制单 {order.code}：件位 {action.target_position} 补做，占用原材 {bar.tag}",
            )
        )

    await db.flush()
    await audit(db, actor=user, action="change.approve", entity="change_order", entity_id=order.id,
                payload={"strategy": strategy, "actions": len(order.actions)})
    return order


# ------------------------------------------------------------- 现场扫码 / 退回补证


async def scan_verify(db: AsyncSession, order_id: int, scan_code: str, user: User) -> dict:
    """现场未安装件扫码核对回仓；远程无扫码不能推进改制。"""
    order = await _load_active_order(db, order_id)
    tag = await db.scalar(select(PieceTag).where(PieceTag.code == scan_code))
    piece = await db.scalar(select(Piece).where(Piece.code == scan_code))
    target = None
    void_tag = False
    if tag is not None:
        target = await db.get(Piece, tag.piece_id)
        void_tag = tag.status == PieceTagStatus.VOID
    elif piece is not None:
        target = piece
    if target is None:
        raise DomainError(f"扫码 {scan_code} 未匹配任何成品或件位标识", code="unknown_code")
    # 退回核对允许凭已作废旧标识别实物（现场物理件仍贴旧标）；但该标不能再用于出库交接。
    if void_tag:
        void_note = f"扫码为已作废旧标 {scan_code}，仅用于退回识别，禁止凭此标出库"
    else:
        void_note = ""

    action = next((a for a in order.actions if a.piece_id == target.id), None)
    if action is None:
        raise DomainError(f"成品 {target.code} 不属于改制单 {order.code} 的处置范围", code="not_in_change_order")
    if action.status == "done":
        raise DomainError("该件已完成改制，无需重复扫码", code="already_done")

    proof = ReturnProof(
        code=await next_code(db, ReturnProof, "RP"),
        change_order_id=order.id,
        piece_id=target.id,
        scan_code=scan_code,
        measured_length_mm=_actual_len(target),
        holes_confirmed=bool(target.holes),
        finish_status=target.finish_status,
        note=(action.constraint_note + (f" | {void_note}" if void_note else "")).strip(" |"),
        scanned_by=user.id,
    )
    db.add(proof)
    if target.site_status == PieceSiteStatus.ON_SITE_UNINSTALLED:
        target.site_status = PieceSiteStatus.RETURNED
    action.status = "scanned"
    action.detail = {**(action.detail or {}), "return_proof_code": proof.code,
                     "scanned_at": _now().isoformat(), "void_tag_used": void_tag}
    await db.flush()
    await audit(db, actor=user, action="change.scan_verify", entity="piece", entity_id=target.id,
                payload={"change_order_id": order.id, "scan_code": scan_code, "void_tag": void_tag})
    return {
        "return_proof_code": proof.code,
        "piece": _piece_card(target),
        "site_status": target.site_status,
        "void_tag_used": void_tag,
        "message": ("现场实物已扫码核对回仓，孔位/饰面/真实长度已留痕"
                    + ("；旧标仅作识别，出库须用新 active 标识" if void_tag else "")),
    }


async def verify_tag_code(db: AsyncSession, code: str) -> dict:
    """出库/交接前核验件位标识是否当前有效。"""
    tag = await db.scalar(select(PieceTag).where(PieceTag.code == code))
    if tag is None:
        piece = await db.scalar(select(Piece).where(Piece.code == code))
        if piece is None:
            raise DomainError(f"标识 {code} 不存在", code="unknown_code")
        raise DomainError(f"{code} 是成品编号而非件位标识，无有效出库标识", code="no_active_tag")
    if tag.status == PieceTagStatus.VOID:
        raise DomainError(
            f"件位标识 {code} 已作废（{tag.void_reason}），不能出库交接",
            code="tag_void",
            extra={"piece_id": tag.piece_id, "change_order_id": tag.change_order_id},
        )
    piece = await db.get(Piece, tag.piece_id)
    return {"code": tag.code, "status": tag.status, "position": tag.position, "version": tag.version,
            "piece_code": piece.code if piece else None, "valid": True}


# ----------------------------------------------------------------- 改制裁短


async def report_modify(
    db: AsyncSession,
    action_id: int,
    *,
    idempotency_key: str,
    user: User,
    measured_offcut_mm: int | None = None,
    note: str = "",
) -> dict:
    action = await db.get(ChangeAction, action_id, options=[selectinload(ChangeAction.change_order)])
    if action is None:
        raise DomainError("改制动作不存在", code="not_found")
    if action.action != ModifyAction.REWORK.value:
        raise DomainError(f"动作类型 {action.action} 不能裁短报工", code="not_rework")
    order = action.change_order
    if order.status not in (ChangeOrderStatus.APPROVED, ChangeOrderStatus.IN_PROGRESS):
        raise DomainError(f"改制单状态 {order.status}，不能执行改制", code="bad_status")

    dup = await db.scalar(select(ModifyJob).where(ModifyJob.idempotency_key == idempotency_key))
    if dup is not None:
        return {"duplicate": True, "message": "该报工单号已处理，返回首次结果，不重复扣料",
                "job_id": dup.id, "piece_id": dup.piece_id}

    piece = await db.get(Piece, action.piece_id, with_for_update=True)
    if piece is None:
        raise DomainError("成品不存在", code="not_found")
    if piece.site_status == PieceSiteStatus.ON_SITE_UNINSTALLED:
        raise DomainError(
            "该实物在现场但未安装，须先扫码核对回仓（退回补证），不能远程当作已回仓改制",
            code="must_scan_first",
        )
    actual = _actual_len(piece)
    target = action.target_length_mm
    zero_cut = bool((action.detail or {}).get("zero_cut")) or actual == target
    if not zero_cut and actual < target + KERF:
        raise DomainError(
            f"实物 {actual}mm 不足以裁到 {target}mm（需 {KERF}mm 锯缝），短件不能变长",
            code="cannot_lengthen",
        )

    if zero_cut:
        kerf, offcut, scrap, trim = 0, 0, 0, 0
    else:
        kerf = KERF
        offcut = measured_offcut_mm if measured_offcut_mm is not None else max(actual - target - kerf, 0)
        if offcut < 0 or offcut > actual - target:
            raise DomainError("余段实测长度超出可裁范围", code="invalid_offcut")
        trim = actual - target
        scrap = trim - kerf - offcut
        if scrap < 0:
            raise DomainError("改制台账出现负损耗，量测有误", code="ledger_error")

    job = ModifyJob(
        code=await next_code(db, ModifyJob, "MJ"),
        change_order_id=order.id,
        change_action_id=action.id,
        piece_id=piece.id,
        status="closed",
        source_length_mm=actual,
        result_length_mm=target,
        kerf_total_mm=kerf,
        offcut_mm=offcut,
        scrap_total_mm=scrap,
        idempotency_key=idempotency_key,
        closed_at=_now(),
    )
    db.add(job)

    # 实物事实：长度只减不增；孔位与饰面记录完整保留（已钻孔件永不能被当作无孔坯料）。
    before = actual
    piece.actual_length_mm = target
    piece.length_mm = target
    old_position = piece.install_position
    piece.install_position = action.target_position
    piece.status = PieceStatus.CUT
    piece.note = (piece.note + f" | 改制单 {order.code} 裁短 {before}→{target}mm").strip(" |")

    # 余段登记（仍须量测验收才能成库存；不足门槛按损耗）。
    remnant = None
    if offcut > 0 and piece.bar_id is not None:
        remnant = Remnant(
            code=await next_code(db, Remnant, "RM-MOD"),
            origin_bar_id=piece.bar_id,
            plan_id=None,
            measured_length_mm=offcut,
            status=RemnantStatus.CUT,
            note=f"改制单 {order.code} 裁短余段（锯缝 {kerf}mm 已扣）",
            cut_at=_now(),
            discarded_mm=scrap or None,
        )
        db.add(remnant)
    elif offcut > 0:
        # 无来源原材可追溯的实物（异常数据）：余段只能按损耗登记，不生成库存候选。
        scrap += offcut
        offcut = 0
        job.scrap_total_mm = scrap
        job.offcut_mm = 0

    # 发新版有效件位标识。
    tag = await _issue_tag(db, piece, order.id)
    action.status = "done"
    action.detail = {**(action.detail or {}), "modify_job_code": job.code,
                     "old_position": old_position, "new_tag_code": tag.code,
                     "remnant_code": remnant.code if remnant else None}
    order.status = ChangeOrderStatus.IN_PROGRESS
    await db.flush()
    await audit(db, actor=user, action="change.modify", entity="piece", entity_id=piece.id,
                payload={"change_order_id": order.id, "from": before, "to": target,
                         "kerf": kerf, "offcut": offcut, "tag": tag.code})
    return {
        "duplicate": False,
        "job": {"code": job.code, "source_mm": job.source_length_mm, "result_mm": target,
                "kerf_mm": kerf, "offcut_mm": offcut, "scrap_mm": scrap,
                "balanced": target + kerf + offcut + scrap == before},
        "piece": _piece_card(piece),
        "new_tag_code": tag.code,
        "remnant": ({"code": remnant.code, "measured_length_mm": offcut} if remnant else None),
        "holes_retained": len(piece.holes or []),
    }


async def confirm_remake(
    db: AsyncSession, action_id: int, *, idempotency_key: str, measured_length_mm: int, user: User
) -> dict:
    action = await db.get(ChangeAction, action_id, options=[selectinload(ChangeAction.change_order)])
    if action is None:
        raise DomainError("改制动作不存在", code="not_found")
    if action.action != ModifyAction.REMAKE.value:
        raise DomainError("该动作不是补做", code="not_remake")
    if action.status == "done":
        raise DomainError("补做已完成", code="already_done")
    dup = await db.scalar(select(ModifyJob).where(ModifyJob.idempotency_key == idempotency_key))
    if dup is not None:
        return {"duplicate": True, "job_id": dup.id}

    piece = await db.get(Piece, action.replacement_piece_id, with_for_update=True)
    if piece is None:
        raise DomainError("补做成品记录缺失", code="not_found")
    if measured_length_mm < action.target_length_mm:
        raise DomainError(
            f"实测 {measured_length_mm}mm 短于目标 {action.target_length_mm}mm，补做不合格",
            code="under_length",
        )
    bar = await db.get(Bar, action.source_bar_id)
    job = ModifyJob(
        code=await next_code(db, ModifyJob, "MJ-R"),
        change_order_id=action.change_order_id,
        change_action_id=action.id,
        piece_id=piece.id,
        status="closed",
        source_length_mm=action.target_length_mm + KERF,
        result_length_mm=action.target_length_mm,
        kerf_total_mm=KERF,
        offcut_mm=0,
        scrap_total_mm=0,
        idempotency_key=idempotency_key,
        closed_at=_now(),
    )
    db.add(job)
    piece.status = PieceStatus.CUT
    piece.actual_length_mm = measured_length_mm
    piece.cut_at = _now()
    piece.length_mm = action.target_length_mm
    piece.install_position = action.target_position
    if bar is not None:
        bar.status = BarStatus.IN_PROCESS
        bar.note = (bar.note + f" | 改制补做已切出件位 {action.target_position}").strip(" |")
    tag = await _issue_tag(db, piece, action.change_order_id)
    action.status = "done"
    action.detail = {**(action.detail or {}), "new_tag_code": tag.code, "modify_job_code": job.code}
    action.change_order.status = ChangeOrderStatus.IN_PROGRESS
    await db.flush()
    await audit(db, actor=user, action="change.remake", entity="piece", entity_id=piece.id,
                payload={"bar": bar.tag if bar else None, "tag": tag.code})
    return {"job_code": job.code, "piece": _piece_card(piece), "new_tag_code": tag.code,
            "bar_tag": bar.tag if bar else None}


async def confirm_surplus(db: AsyncSession, action_id: int, user: User) -> dict:
    action = await db.get(ChangeAction, action_id, options=[selectinload(ChangeAction.change_order)])
    if action is None:
        raise DomainError("改制动作不存在", code="not_found")
    if action.action != ModifyAction.SURPLUS.value:
        raise DomainError("该动作不是转余件", code="not_surplus")
    piece = await db.get(Piece, action.piece_id, with_for_update=True)
    piece.status = PieceStatus.SURPLUS
    piece.install_position = None
    piece.site_status = PieceSiteStatus.WAREHOUSE
    piece.note = (piece.note + f" | 改制单 {action.change_order.code} 转余件，实物保留").strip(" |")
    action.status = "done"
    await db.flush()
    await audit(db, actor=user, action="change.surplus", entity="piece", entity_id=piece.id,
                payload={"change_order_id": action.change_order_id})
    return {"piece_id": piece.id, "status": piece.status, "message": "已转余件，实物保留但退出安装位"}


async def _issue_tag(db: AsyncSession, piece: Piece, change_order_id: int) -> PieceTag:
    last = await db.scalar(
        select(PieceTag).where(PieceTag.piece_id == piece.id).order_by(PieceTag.version.desc()).limit(1)
    )
    version = (last.version + 1) if last else 1
    tag = PieceTag(
        code=await next_code(db, PieceTag, f"TAG-{piece.install_position or 'NA'}", field="code"),
        piece_id=piece.id,
        position=piece.install_position or "",
        version=version,
        status=PieceTagStatus.ACTIVE,
        change_order_id=change_order_id,
    )
    db.add(tag)
    await db.flush()
    return tag


async def issue_initial_tag(db: AsyncSession, piece: Piece) -> PieceTag:
    """切出登记安装位后发首版件位标识。"""
    existing = await db.scalar(
        select(PieceTag).where(PieceTag.piece_id == piece.id, PieceTag.status == PieceTagStatus.ACTIVE)
    )
    if existing is not None:
        return existing
    return await _issue_tag(db, piece, None)


# ---------------------------------------------------------------------- 撤回


async def withdraw_change_order(db: AsyncSession, order_id: int, note: str, user: User) -> dict:
    order = await _load_active_order(db, order_id)
    jobs = (
        await db.scalars(select(ModifyJob).where(ModifyJob.change_order_id == order.id))
    ).all()
    executed = len(jobs)
    order.status = ChangeOrderStatus.WITHDRAWN
    order.withdraw_note = note

    if executed == 0:
        # 未实际动刀：恢复被作废的旧标识，取消未完成动作，释放补做占用的原材。
        tags = (
            await db.scalars(
                select(PieceTag).where(PieceTag.change_order_id == order.id, PieceTag.status == PieceTagStatus.VOID)
            )
        ).all()
        for tag in tags:
            tag.status = PieceTagStatus.ACTIVE
            tag.void_reason = ""
            tag.voided_at = None
        for action in order.actions:
            if action.action == ModifyAction.REMAKE.value and action.replacement_piece_id:
                bar = await db.get(Bar, action.source_bar_id) if action.source_bar_id else None
                if bar and bar.status == BarStatus.RESERVED:
                    bar.status = BarStatus.AVAILABLE
                    bar.note = (bar.note + f" | 改制单 {order.code} 撤回，释放占用").strip(" |")
                rp = await db.get(Piece, action.replacement_piece_id)
                if rp:
                    rp.status = PieceStatus.SCRAPPED
            action.status = "cancelled"
    else:
        # 已开切再撤回：已减少的长度不得恢复，生成后续处置任务。
        for action in order.actions:
            if action.status != "done":
                action.status = "cancelled"
        done_pieces = {j.piece_id for j in jobs}
        for piece_id in done_pieces:
            db.add(
                ReworkTask(
                    requirement_id=order.requirement_id,
                    piece_id=piece_id,
                    missing_length_mm=0,
                    grade="A",
                    quantity=1,
                    reason="change_withdraw",
                    detail=f"改制单 {order.code} 已开切后撤回：实物长度不可恢复，按当前实际长度另行处置。{note}",
                )
            )
    await db.flush()
    await audit(db, actor=user, action="change.withdraw", entity="change_order", entity_id=order.id,
                payload={"executed_jobs": executed, "note": note})
    return {
        "change_order_id": order.id,
        "status": order.status,
        "executed_modify_jobs": executed,
        "length_restored": False,
        "message": "已开切的裁短不可恢复，已生成后续处置任务" if executed else "未动刀，旧件位标识已恢复，补做占用已释放",
    }


async def _load_active_order(db: AsyncSession, order_id: int) -> ChangeOrder:
    order = await db.get(
        ChangeOrder, order_id,
        options=[selectinload(ChangeOrder.lines), selectinload(ChangeOrder.actions)],
    )
    if order is None:
        raise DomainError("改制单不存在", code="not_found")
    if order.status in _TERMINAL:
        raise DomainError(f"改制单已结案（{order.status}）", code="already_terminal")
    return order


# ----------------------------------------------------------------- 交付核验


async def delivery_check(db: AsyncSession, order_id: int) -> dict:
    """批准后逐件位核对：缺件、真实长度、原材占用、当前有效交付标识。

    同一件位在过渡期可能同时挂着旧余件与新补做件，因此以改制动作最终指向的
    成品（rework 用原实物、remake 用补做件、blocked 用原实物）为准，而不是简单
    取该件位上最新的一件。
    """
    order = await db.get(
        ChangeOrder, order_id,
        options=[selectinload(ChangeOrder.lines), selectinload(ChangeOrder.actions)],
    )
    if order is None:
        raise DomainError("改制单不存在", code="not_found")

    async def active_tag_for(piece_id: int | None):
        if piece_id is None:
            return None
        return await db.scalar(
            select(PieceTag)
            .where(PieceTag.piece_id == piece_id, PieceTag.status == PieceTagStatus.ACTIVE)
            .order_by(PieceTag.version.desc())
            .limit(1)
        )

    rows = []
    for ln in sorted(order.lines, key=lambda l: l.old_position):
        pos = ln.old_position
        action = next((a for a in order.actions if a.target_position == pos), None)
        # 改制动作指向的最终实物：补做件优先，否则为被改制的原实物。
        piece_id = None
        if action is not None:
            piece_id = action.replacement_piece_id or action.piece_id
        piece = await db.get(Piece, piece_id) if piece_id else None
        active_tag = await active_tag_for(piece.id if piece else None)
        rows.append(
            {
                "position": pos,
                "new_length_mm": ln.new_length_mm,
                "piece_id": piece.id if piece else None,
                "piece_code": piece.code if piece else None,
                "actual_length_mm": _actual_len(piece) if piece else None,
                "length_matches": piece is not None and _actual_len(piece) == ln.new_length_mm,
                "holes": piece.holes if piece else [],
                "finish_status": piece.finish_status if piece else None,
                "active_tag_code": active_tag.code if active_tag else None,
                "has_valid_tag": active_tag is not None,
                "position_missing": active_tag is None or piece is None,
                "action": action.action if action else None,
                "action_status": action.status if action else None,
                "source_bar_id": action.source_bar_id if action else None,
            }
        )
    occupied = [
        {"bar_id": a.source_bar_id, "position": a.target_position}
        for a in order.actions
        if a.action == ModifyAction.REMAKE.value and a.source_bar_id
    ]
    return {
        "change_order_id": order.id,
        "status": order.status,
        "strategy": order.chosen_strategy,
        "positions": rows,
        "missing_positions": [r["position"] for r in rows if r["position_missing"]],
        "occupied_raw_bars": occupied,
        "customer_promise": (order.preview or {}).get("customer_promise"),
    }


async def list_change_orders(db: AsyncSession) -> list[ChangeOrder]:
    return (await db.scalars(select(ChangeOrder).order_by(ChangeOrder.id.desc()))).all()


async def change_order_dict(db: AsyncSession, order: ChangeOrder) -> dict:
    tags = (
        await db.scalars(select(PieceTag).where(PieceTag.change_order_id == order.id).order_by(PieceTag.id))
    ).all() if order.id else []
    proofs = (
        await db.scalars(select(ReturnProof).where(ReturnProof.change_order_id == order.id))
    ).all()
    return {
        "id": order.id,
        "code": order.code,
        "requirement_id": order.requirement_id,
        "title": order.title,
        "reason": order.reason,
        "status": order.status,
        "swap_allowed": order.swap_allowed,
        "customer_confirmed": order.customer_confirmed,
        "customer_reference": order.customer_reference,
        "chosen_strategy": order.chosen_strategy,
        "withdraw_note": order.withdraw_note,
        "created_at": order.created_at.isoformat() if order.created_at else None,
        "approved_at": order.approved_at.isoformat() if order.approved_at else None,
        "lines": [
            {"id": l.id, "old_position": l.old_position, "old_length_mm": l.old_length_mm,
             "new_length_mm": l.new_length_mm, "scope": l.scope, "customer_confirmed": l.customer_confirmed,
             "note": l.note}
            for l in order.lines
        ],
        "actions": [
            {"id": a.id, "action": a.action, "piece_id": a.piece_id, "source_position": a.source_position,
             "target_position": a.target_position, "from_length_mm": a.from_length_mm,
             "target_length_mm": a.target_length_mm, "kerf_mm": a.kerf_mm,
             "expected_trim_mm": a.expected_trim_mm, "expected_offcut_mm": a.expected_offcut_mm,
             "source_bar_id": a.source_bar_id, "replacement_piece_id": a.replacement_piece_id,
             "constraint_note": a.constraint_note, "status": a.status, "detail": a.detail}
            for a in order.actions
        ],
        "tags": [
            {"id": t.id, "code": t.code, "piece_id": t.piece_id, "position": t.position,
             "version": t.version, "status": t.status, "void_reason": t.void_reason}
            for t in tags
        ],
        "return_proofs": [
            {"code": p.code, "piece_id": p.piece_id, "scan_code": p.scan_code,
             "measured_length_mm": p.measured_length_mm, "holes_confirmed": p.holes_confirmed,
             "finish_status": p.finish_status}
            for p in proofs
        ],
        "preview": order.preview,
    }
