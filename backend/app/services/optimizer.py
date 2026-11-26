"""Cut planning solver.

Key physical rules enforced here (not just arithmetic on totals):

* Every physical bar is planned separately — equal lengths are *not* interchangeable.
* Each finished piece consumes ``length + kerf``; the kerf is always 5 mm.
* A piece and its kerf may never overlap a defect / no-cut zone.  Defect zones
  are cut out as scrap, so a bar becomes a set of usable segments.
* Cutting always advances from the bar head; a bar's plan is an ordered list of
  cuts, so the plan can be executed as-is by the saw operator.
* Planned offcuts are *not* inventory.  They are only candidates; the remnant
  ledger decides after measurement.
* Two comparable strategies are produced under the same demand:
    - ``min_material``  : minimise total picked bar length.
    - ``remnant_focus`` : spend up to ``min + allowance`` to maximise measured
      reusable offcut (a bar only counts when its offcut >= 1000 mm).
* Default shop policy ``same_length`` batches one cut length per bar (fewer
  length changes / fewer mis-cuts).  ``allow_mix`` explores mixed bars and is
  reported as a heuristic alternative.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field

KERF_MM = 5
REMNANT_MIN_MM = 1000


@dataclass(frozen=True)
class BarSnapshot:
    id: int
    tag: str
    material: str
    grade: str
    length_mm: int
    defect_zones: tuple[tuple[int, int, str], ...] = ()
    location: str = ""

    @property
    def segments(self) -> list[tuple[int, int]]:
        """Usable [start, end) intervals, defect zones removed."""
        zones = sorted((max(0, s), min(self.length_mm, e)) for s, e, _ in self.defect_zones if e > s)
        merged: list[tuple[int, int]] = []
        for s, e in zones:
            if merged and s <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], e))
            else:
                merged.append((s, e))
        segments: list[tuple[int, int]] = []
        cursor = 0
        for s, e in merged:
            if s > cursor:
                segments.append((cursor, s))
            cursor = max(cursor, e)
        if cursor < self.length_mm:
            segments.append((cursor, self.length_mm))
        return [(s, e) for s, e in segments if e > s]

    @property
    def defect_total_mm(self) -> int:
        segments = self.segments
        usable = sum(e - s for s, e in segments)
        return self.length_mm - usable

    @property
    def zones(self) -> list[dict]:
        return [{"start_mm": s, "end_mm": e, "reason": r} for s, e, r in self.defect_zones]


@dataclass(frozen=True)
class DemandPiece:
    line_id: int
    length_mm: int
    grade: str
    allowed_grades: tuple[str, ...]
    material: str
    line_qty: int = 1


@dataclass
class Placement:
    line_id: int
    length_mm: int
    cut_no: int
    segment_index: int
    start_mm: int
    end_mm: int
    kerf_mm: int = KERF_MM

    @property
    def consumed_mm(self) -> int:
        return self.length_mm + self.kerf_mm


@dataclass
class BarLayout:
    bar: BarSnapshot
    placements: list[Placement] = field(default_factory=list)
    seg_index: int = 0
    seg_offset: int = 0          # mm consumed from the current segment head
    seg_used: list[int] = field(default_factory=list)
    piece_length: int | None = None   # for same_length batching

    def __post_init__(self) -> None:
        if not self.seg_used:
            self.seg_used = [0] * len(self.bar.segments)

    @property
    def mixed(self) -> bool:
        return len({p.length_mm for p in self.placements}) > 1

    def can_place(self, piece: DemandPiece, pure: bool) -> bool:
        if self.bar.grade not in piece.allowed_grades:
            return False
        if pure and self.piece_length is not None and self.piece_length != piece.length_mm:
            return False
        need = piece.length_mm + KERF_MM
        segs = self.bar.segments
        idx, off = self.seg_index, self.seg_offset
        while idx < len(segs):
            s, e = segs[idx]
            if (e - s) - off >= need:
                return True
            idx += 1
            off = 0
        return False

    def place(self, piece: DemandPiece) -> None:
        need = piece.length_mm + KERF_MM
        segs = self.bar.segments
        idx, off = self.seg_index, self.seg_offset
        while idx < len(segs):
            s, e = segs[idx]
            if (e - s) - off >= need:
                break
            idx += 1
            off = 0
        else:  # pragma: no cover - guarded by can_place
            raise ValueError("piece does not fit")

        start = segs[idx][0] + off
        end = start + piece.length_mm
        self.placements.append(
            Placement(
                line_id=piece.line_id,
                length_mm=piece.length_mm,
                cut_no=len(self.placements) + 1,
                segment_index=idx,
                start_mm=start,
                end_mm=end,
            )
        )
        self.seg_used[idx] += need
        self.seg_index, self.seg_offset = idx, off + need
        self.piece_length = piece.length_mm

    def state_signature(self) -> tuple:
        return (
            self.bar.id,
            tuple(p.length_mm for p in self.placements),
            self.seg_index,
            self.seg_offset,
        )

    def metrics(self) -> dict:
        segs = self.bar.segments
        leftovers: list[dict] = []
        for i, (s, e) in enumerate(segs):
            left = (e - s) - self.seg_used[i]
            leftovers.append(
                {
                    "segment_index": i,
                    "segment_start_mm": s,
                    "segment_end_mm": e,
                    # offcut occupies the tail of the segment
                    "start_mm": e - left,
                    "end_mm": e,
                    "leftover_mm": left,
                    "reusable": left >= REMNANT_MIN_MM,
                }
            )
        reusable = [x for x in leftovers if x["reusable"]]
        piece_len = sum(p.length_mm for p in self.placements)
        kerf = sum(p.kerf_mm for p in self.placements)
        leftover_total = sum(x["leftover_mm"] for x in leftovers)
        # source = pieces + kerf + defect scrap + leftover
        defect = self.bar.length_mm - sum(e - s for s, e in segs)
        waste = defect + (leftover_total - sum(x["leftover_mm"] for x in reusable))
        return {
            "source_length_mm": self.bar.length_mm,
            "piece_total_mm": piece_len,
            "kerf_total_mm": kerf,
            "defect_total_mm": defect,
            "leftover_total_mm": leftover_total,
            "reusable_remnant_total_mm": sum(x["leftover_mm"] for x in reusable),
            "reusable_remnant_count": len(reusable),
            "waste_mm": waste,
            "leftovers": leftovers,
            "piece_count": len(self.placements),
            "mixed": self.mixed,
        }

    def to_dict(self) -> dict:
        m = self.metrics()
        cuts = []
        for p in self.placements:
            cuts.append(
                {
                    "cut_no": p.cut_no,
                    "line_id": p.line_id,
                    "length_mm": p.length_mm,
                    "start_mm": p.start_mm,
                    "end_mm": p.end_mm,
                    "kerf_mm": p.kerf_mm,
                    "segment_index": p.segment_index,
                    "is_inventory": False,
                }
            )
        return {
            "bar_id": self.bar.id,
            "tag": self.bar.tag,
            "material": self.bar.material,
            "grade": self.bar.grade,
            "length_mm": self.bar.length_mm,
            "defect_zones": self.bar.zones,
            "usable_segments": [{"start_mm": s, "end_mm": e} for s, e in self.bar.segments],
            "cuts": cuts,
            "leftovers": m["leftovers"],
            "planned_remnants": [
                {
                    "segment_index": x["segment_index"],
                    "length_mm": x["leftover_mm"],
                    "start_mm": x["start_mm"],
                    "end_mm": x["end_mm"],
                    "threshold_met": True,
                    "is_inventory": False,
                    "note": "预计余料，未实际切出/量测前不得计入可回用库存",
                }
                for x in m["leftovers"]
                if x["reusable"]
            ],
            "piece_total_mm": m["piece_total_mm"],
            "kerf_total_mm": m["kerf_total_mm"],
            "defect_total_mm": m["defect_total_mm"],
            "leftover_total_mm": m["leftover_total_mm"],
            "waste_mm": m["waste_mm"],
            "reusable_remnant_total_mm": m["reusable_remnant_total_mm"],
            "reusable_remnant_count": m["reusable_remnant_count"],
            "piece_count": m["piece_count"],
            "mixed": m["mixed"],
            "conservation": {
                "source": self.bar.length_mm,
                "pieces": m["piece_total_mm"],
                "kerf": m["kerf_total_mm"],
                "defect": m["defect_total_mm"],
                "leftover": m["leftover_total_mm"],
                "balanced": (
                    m["piece_total_mm"] + m["kerf_total_mm"] + m["defect_total_mm"] + m["leftover_total_mm"]
                    == self.bar.length_mm
                ),
            },
        }


@dataclass
class Solution:
    strategy: str
    layouts: list[BarLayout]
    picked_total_mm: int
    mixed_bars: int
    reusable_total_mm: int
    reusable_count: int
    waste_mm: int
    nodes: int = 0
    complete: bool = True

    def score(self, strategy: str) -> tuple:
        if strategy == "min_material":
            return (self.picked_total_mm, self.mixed_bars, -self.reusable_total_mm, self.waste_mm)
        # 余料回用优先：先确保至少切出一段达到门槛的余料，再尽量少领料，
        # 然后在同等领料量下多留可回用余料。避免为了堆余料而无节制多领。
        unlocked = 0 if self.reusable_count > 0 else 1
        return (unlocked, self.picked_total_mm, -self.reusable_count, -self.reusable_total_mm, self.mixed_bars)


def _metrics_for(layouts: list[BarLayout]) -> tuple[int, int, int, int, int]:
    picked = sum(l.bar.length_mm for l in layouts)
    mixed = sum(1 for l in layouts if l.mixed)
    reusable = 0
    count = 0
    waste = 0
    for l in layouts:
        m = l.metrics()
        reusable += m["reusable_remnant_total_mm"]
        count += m["reusable_remnant_count"]
        waste += m["waste_mm"]
    return picked, mixed, reusable, count, waste


def _search(
    bars: list[BarSnapshot],
    pieces: list[DemandPiece],
    *,
    strategy: str,
    pure: bool,
    budget_mm: int | None,
    node_limit: int = 400_000,
) -> Solution | None:
    if not pieces:
        return Solution(strategy, [], 0, 0, 0, 0, 0, complete=True)

    ordered = sorted(
        pieces,
        key=lambda p: (p.length_mm, -len(p.allowed_grades), p.line_id),
        reverse=True,
    )
    bars_sorted = sorted(bars, key=lambda b: b.length_mm)
    best: Solution | None = None
    nodes = 0
    seen: set = set()

    def evaluate(layouts: list[BarLayout]) -> None:
        nonlocal best
        if sum(len(l.placements) for l in layouts) != len(pieces):
            return
        picked, mixed, reusable, count, waste = _metrics_for(layouts)
        cand = Solution(
            strategy=strategy,
            layouts=copy.deepcopy(layouts),
            picked_total_mm=picked,
            mixed_bars=mixed,
            reusable_total_mm=reusable,
            reusable_count=count,
            waste_mm=waste,
        )
        if best is None or cand.score(strategy) < best.score(strategy):
            best = cand

    def dfs(i: int, layouts: list[BarLayout], picked: int) -> None:
        nonlocal nodes
        nodes += 1
        if nodes > node_limit:
            return
        if i == len(ordered):
            evaluate(layouts)
            return

        piece = ordered[i]
        # Symmetry key: identical remaining demand + identical layout states.
        sig = (
            i,
            tuple(sorted((l.bar.id, tuple(p.length_mm for p in l.placements), l.seg_index, l.seg_offset) for l in layouts)),
        )
        if sig in seen:
            return
        seen.add(sig)

        if strategy == "min_material" and best is not None and picked > best.picked_total_mm:
            return
        if budget_mm is not None and picked > budget_mm:
            return

        used_ids = {l.bar.id for l in layouts}
        existing = [layout for layout in layouts if layout.can_place(piece, pure)]

        new_sigs: set = set()
        new_bars = []
        for bar in bars_sorted:
            if bar.id in used_ids:
                continue
            if bar.grade not in piece.allowed_grades:
                continue
            if not BarLayout(bar).can_place(piece, pure):
                continue
            bsig = (bar.length_mm, bar.grade, bar.defect_zones)
            if bsig in new_sigs:
                continue
            new_sigs.add(bsig)
            new_bars.append(bar)

        # Cheap options first to find a good incumbent early.
        if strategy == "min_material":
            new_bars.sort(key=lambda b: b.length_mm)
        else:
            new_bars.sort(key=lambda b: -b.length_mm)

        for layout in existing:
            saved = (layout.seg_index, layout.seg_offset, list(layout.seg_used), layout.piece_length)
            layout.place(piece)
            dfs(i + 1, layouts, picked)
            layout.placements.pop()
            layout.seg_index, layout.seg_offset, layout.seg_used, layout.piece_length = (
                saved[0], saved[1], saved[2], saved[3],
            )

        for bar in new_bars:
            layout = BarLayout(bar)
            layout.place(piece)
            layouts.append(layout)
            dfs(i + 1, layouts, picked + bar.length_mm)
            layouts.pop()

    dfs(0, [], 0)
    if best is not None:
        best.nodes = nodes
        best.complete = nodes <= node_limit
    return best


def solve(
    bars: list[BarSnapshot],
    pieces: list[DemandPiece],
    *,
    kerf_mm: int = KERF_MM,
    remnant_min_mm: int = REMNANT_MIN_MM,
    reuse_extra_allowance_mm: int = 2000,
    allow_mixed: bool = False,
) -> dict:
    """Produce both strategies plus a comparison narrative."""
    if kerf_mm != KERF_MM:  # pragma: no cover - fixed physical rule
        raise ValueError("kerf is fixed at 5 mm")
    if remnant_min_mm != REMNANT_MIN_MM:  # pragma: no cover
        raise ValueError("remnant threshold is fixed at 1000 mm")

    total_needed = sum(p.length_mm for p in pieces)
    total_stock = sum(b.length_mm for b in bars)

    # Feasibility per piece and per grade eligibility.
    for p in pieces:
        if not any(b.length_mm >= p.length_mm + KERF_MM and b.grade in p.allowed_grades for b in bars):
            return {
                "feasible": False,
                "reason": f"{p.length_mm}mm 定尺（等级 {p.grade}）无单根可用原材",
                "detail": "存在定尺超出所有可用原材或等级不可替代的情况",
            }
    if total_needed > total_stock:
        return {
            "feasible": False,
            "reason": "需求总长超过可用原材总长",
            "detail": f"需求 {total_needed}mm，可用原材 {total_stock}mm（仅作粗筛，实际以逐根排料为准）",
        }

    pure = not allow_mixed
    policy = "same_length" if pure else "allow_mix"
    min_sol = _search(bars, pieces, strategy="min_material", pure=pure, budget_mm=None)
    if min_sol is None and pure:
        # 单根同定尺策略无法完成时，自动放宽为允许同根混切，
        # 而不是把可行需求误判为不可行。
        pure = False
        policy = "fallback_mixed"
        min_sol = _search(bars, pieces, strategy="min_material", pure=False, budget_mm=None)
    if min_sol is None:
        return {"feasible": False, "reason": "在现有库存/等级/禁切区约束下无法完成排料", "detail": "请补充库存或放宽替代等级"}

    budget = min_sol.picked_total_mm + reuse_extra_allowance_mm
    rem_sol = _search(bars, pieces, strategy="remnant_focus", pure=pure, budget_mm=budget)
    if rem_sol is None:  # pragma: no cover - min_sol is within budget
        rem_sol = min_sol

    min_summary = _solution_summary(min_sol, bars, pieces, strategy="min_material")
    rem_summary = _solution_summary(rem_sol, bars, pieces, strategy="remnant_focus")

    extra = rem_sol.picked_total_mm - min_sol.picked_total_mm
    gained = rem_sol.reusable_total_mm - min_sol.reusable_total_mm
    untouched_min = {b.tag for b in bars} - {l.bar.tag for l in min_sol.layouts}
    untouched_rem = {b.tag for b in bars} - {l.bar.tag for l in rem_sol.layouts}
    lost_whole = sorted(untouched_min - untouched_rem)
    gained_whole = sorted(untouched_rem - untouched_min)

    comparison = {
        "min_picked_total_mm": min_sol.picked_total_mm,
        "remnant_picked_total_mm": rem_sol.picked_total_mm,
        "extra_picked_mm": extra,
        "allowance_mm": reuse_extra_allowance_mm,
        "min_reusable_remnant_mm": min_sol.reusable_total_mm,
        "remnant_reusable_remnant_mm": rem_sol.reusable_total_mm,
        "remnant_gain_mm": gained,
        "untouched_bars_min": sorted(untouched_min),
        "untouched_bars_remnant": sorted(untouched_rem),
        "whole_bars_lost": lost_whole,
        "whole_bars_gained": gained_whole,
        "same_piece_count": min_summary["piece_count"] == rem_summary["piece_count"] == len(pieces),
        "explanation": _explain(min_sol, rem_sol, extra, gained, lost_whole, gained_whole),
        "policy": policy,
        "note": (
            "两种方案都逐根排料并扣除 5mm 锯缝；预计余料仅是排料推演，"
            "未实际切出、量测合格前不计入可回用库存。未领出的整材仍保留在库存。"
        ),
    }

    return {
        "feasible": True,
        "kerf_mm": kerf_mm,
        "remnant_min_mm": remnant_min_mm,
        "policy": policy,
        "min_material": min_summary,
        "remnant_focus": rem_summary,
        "comparison": comparison,
        "solver": {
            "min_nodes": min_sol.nodes,
            "remnant_nodes": rem_sol.nodes,
            "min_search_complete": min_sol.complete,
            "remnant_search_complete": rem_sol.complete,
        },
    }


def _solution_summary(sol: Solution, bars: list[BarSnapshot], pieces: list[DemandPiece], *, strategy: str) -> dict:
    layouts = sol.layouts
    bar_dicts = [l.to_dict() for l in layouts]
    picked_total = sol.picked_total_mm
    total_needed = sum(p.length_mm for p in pieces)
    kerf_total = sum(d["kerf_total_mm"] for d in bar_dicts)
    leftovers_total = sum(d["leftover_total_mm"] for d in bar_dicts)
    reusable_total = sum(d["reusable_remnant_total_mm"] for d in bar_dicts)
    waste = sum(d["waste_mm"] for d in bar_dicts)
    untouched = [
        {
            "bar_id": b.id,
            "tag": b.tag,
            "length_mm": b.length_mm,
            "grade": b.grade,
            "status": "available",
            "note": "未领出，仍为在库整材",
        }
        for b in sorted(bars, key=lambda x: x.tag)
        if b.id not in {l.bar.id for l in layouts}
    ]
    return {
        "strategy": strategy,
        "strategy_label": "少领料优先" if strategy == "min_material" else "余料回用优先",
        "picked_total_mm": picked_total,
        "piece_count": sum(d["piece_count"] for d in bar_dicts),
        "demand_piece_count": len(pieces),
        "demand_total_mm": total_needed,
        "kerf_total_mm": kerf_total,
        "planned_remnant_total_mm": leftovers_total,
        "reusable_remnant_total_mm": reusable_total,
        "reusable_remnant_count": sum(d["reusable_remnant_count"] for d in bar_dicts),
        "waste_mm": waste,
        "bar_count": len(layouts),
        "mixed_bars": sum(1 for d in bar_dicts if d["mixed"]),
        "bars": bar_dicts,
        "untouched_bars": untouched,
        "length_conservation": {
            "picked": picked_total,
            "pieces": total_needed,
            "kerf": kerf_total,
            "defects": sum(d["defect_total_mm"] for d in bar_dicts),
            "leftovers": leftovers_total,
            "waste": waste,
            "balanced": total_needed + kerf_total + sum(d["defect_total_mm"] for d in bar_dicts) + leftovers_total == picked_total,
        },
        "planner_note": (
            f"领出 {len(layouts)} 根 / {picked_total}mm，切成 {len(pieces)} 件，"
            f"锯缝 {kerf_total}mm，预计可回用余料 {reusable_total}mm"
            f"（{sum(d['reusable_remnant_count'] for d in bar_dicts)} 段）。"
            "所有余料须经实际切出并量测合格后方可入库。"
        ),
    }


def _explain(min_sol: Solution, rem_sol: Solution, extra: int, gained: int, lost: list[str], gained_bars: list[str]) -> list[str]:
    lines = []
    if extra == 0:
        lines.append("余料回用方案未增加领出长度，属于无代价改进。")
    else:
        lines.append(
            f"余料回用方案多领 {extra} mm 原材（预算上限内），"
            f"换取可回用余料增加 {gained} mm。"
        )
    if lost:
        lines.append(
            f"代价：少保留 {len(lost)} 根未领整材（{', '.join(lost)}），后续长件可用的完整长料减少。"
        )
    if gained_bars:
        lines.append(f"额外保留的整材：{', '.join(gained_bars)}。")
    if min_sol.reusable_total_mm == 0:
        lines.append("少领料方案的余料低于 1000 mm 回用门槛，只能作为损耗/短废料，不能计入可售库存。")
    if rem_sol.reusable_total_mm > min_sol.reusable_total_mm:
        lines.append(
            "余料回用方案把余料集中到单根长料尾部，达到回用门槛，可用于后续短件；"
            "这是用当前多领料换取未来材料准备。"
        )
    return lines
