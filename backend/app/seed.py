"""Fictional inventory + demo accounts. Safe to run repeatedly."""
from __future__ import annotations

from sqlalchemy import select

from .db import SessionLocal
from .models import (
    Bar,
    BarStatus,
    Piece,
    PieceSiteStatus,
    PieceStatus,
    PieceTag,
    PieceTagStatus,
    Requirement,
    RequirementLine,
    User,
)
from .security import hash_password

DEMO_USERS = [
    ("planner", "项目负责人·李工", "planner", "planner123"),
    ("picker", "领料员·王师傅", "picker", "picker123"),
    ("picker2", "领料员·赵师傅", "picker", "picker123"),
    ("cutter", "锯切员·陈师傅", "cutter", "cutter123"),
    ("inspector", "余料验收员·周工", "inspector", "inspector123"),
]

# tag, material, grade, nominal, measured, defect zones, location, note
DEMO_BARS = [
    # The worked example from the brief: 6000 x2 + 4000 x1, all grade A
    ("Y-A-6000-01", "Q235方钢", "A", 6000, 6000, [], "A-01-01", "同等级库存，例题原材"),
    ("Y-A-6000-02", "Q235方钢", "A", 6000, 6000, [], "A-01-02", "同等级库存，例题原材"),
    ("Y-A-4000-01", "Q235方钢", "A", 4000, 4000, [], "A-01-03", "同等级库存，例题原材"),
    # Extra stock for other scenarios
    ("Y-A-6000-03", "Q235方钢", "A", 6000, 5988, [], "A-01-04", "实测比标称短 12mm"),
    (
        "Y-A-6000-04",
        "Q235方钢",
        "A",
        6000,
        6000,
        [{"start_mm": 2490, "end_mm": 2690, "reason": "结疤锈蚀"}],
        "A-02-01",
        "禁切区 2490-2690mm，成品不得跨越",
    ),
    (
        "Y-A-8000-01",
        "Q235方钢",
        "A",
        8000,
        8000,
        [{"start_mm": 3980, "end_mm": 4080, "reason": "夹渣"}],
        "A-02-02",
        "禁切区 3980-4080mm",
    ),
    ("Y-B-6000-01", "Q235方钢", "B", 6000, 6000, [], "B-01-01", "降低等级，可替代 A 用于非受力件"),
    ("Y-B-5000-01", "Q235方钢", "B", 5000, 4990, [], "B-01-02", "实测 4990mm"),
    ("Y-C-6000-01", "Q235方钢", "C", 6000, 6000, [], "C-01-01", "最低等级"),
    ("Y-A-3000-01", "Q235方钢", "A", 3000, 3000, [], "A-01-05", "短料"),
    # Different material must not be mixed into a Q235 plan
    ("Y-A-6061-01", "6061铝管", "A", 6000, 6000, [], "L-01-01", "其他材质，排料不得混用"),
]


async def seed_change_demo(db) -> None:
    """改制演示：同材无孔坯件 P1(3100@X)、P2(2600@Y)，另含已安装件与钻孔件。

    这些是已切出的实物成品（带真实长度、孔位、饰面与首版件位标识），可直接
    用来新建改制单复现 P1/P2 算例；函数幂等，按需求编号判重。
    """
    existing = await db.scalar(select(Requirement).where(Requirement.code == "REQ-CHG-DEMO"))
    if existing is not None:
        return

    req = Requirement(
        code="REQ-CHG-DEMO",
        project="改制演示-A栋",
        material="Q235方钢",
        grade="A",
        substitutable_grades=[],
        length_mm=3100,
        quantity=4,
        needed_by="2026-12-20",
    )
    db.add(req)
    await db.flush()
    for length, qty in ((3100, 2), (2600, 2)):
        db.add(RequirementLine(requirement_id=req.id, length_mm=length, quantity=qty,
                               grade="A", substitutable_grades=[]))
    await db.flush()

    # code, 真实长度, 安装位, 孔位, 饰面, 现场状态, 来源原材编号（血缘引用）
    demo_pieces = [
        ("PC-DEMO-P1", 3100, "X", [], "none", PieceSiteStatus.WAREHOUSE, "Y-A-6000-01"),
        ("PC-DEMO-P2", 2600, "Y", [], "none", PieceSiteStatus.WAREHOUSE, "Y-A-6000-02"),
        ("PC-DEMO-P3", 3100, "Z", [{"hole_id": "H1", "offset_mm": 500, "diameter_mm": 12}],
         "finished", PieceSiteStatus.WAREHOUSE, "Y-A-6000-03"),
        ("PC-DEMO-P4", 2600, "W", [], "finished", PieceSiteStatus.INSTALLED, "Y-A-6000-04"),
    ]
    bar_ids = {tag: id_ for tag, id_ in (await db.execute(select(Bar.tag, Bar.id))).all()}
    for code, length, position, holes, finish, site, origin_tag in demo_pieces:
        piece = Piece(
            code=code,
            requirement_id=req.id,
            grade="A",
            length_mm=length,
            actual_length_mm=length,
            status=PieceStatus.CUT,
            holes=holes,
            finish_status=finish,
            install_position=position,
            site_status=site,
            bar_id=bar_ids.get(origin_tag),
            note="改制演示实物：真实长度/孔位/饰面已登记",
        )
        db.add(piece)
        await db.flush()
        db.add(
            PieceTag(
                code=f"TAG-{position}-{code}",
                piece_id=piece.id,
                position=position,
                version=1,
                status=PieceTagStatus.ACTIVE,
            )
        )
    await db.flush()


async def seed_if_empty() -> None:
    async with SessionLocal() as db:
        users = (await db.scalars(select(User))).all()
        if not users:
            for username, display, role, pwd in DEMO_USERS:
                db.add(
                    User(
                        username=username,
                        display_name=display,
                        role=role,
                        password_hash=hash_password(pwd),
                    )
                )
        existing_tags = set((await db.scalars(select(Bar.tag))).all())
        for tag, material, grade, nominal, measured, zones, loc, note in DEMO_BARS:
            if tag in existing_tags:
                continue
            db.add(
                Bar(
                    tag=tag,
                    material=material,
                    grade=grade,
                    nominal_length_mm=nominal,
                    measured_length_mm=measured,
                    defect_zones=zones,
                    location=loc,
                    status=BarStatus.AVAILABLE,
                    note=note,
                )
            )
        await seed_change_demo(db)
        await db.commit()


if __name__ == "__main__":
    asyncio_run = __import__("asyncio").run
    asyncio_run(seed_if_empty())
    print("seed done")
