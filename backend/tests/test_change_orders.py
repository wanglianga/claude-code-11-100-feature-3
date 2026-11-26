"""设计改量与成品改制的端到端场景测试。

覆盖题目要求：
* P1/P2 算例的两种处置策略（保留归属 / 客户允许范围内重匹配），含 5mm 锯缝余段；
* 一件已安装 → 不可直接处理清单；
* 孔位阻止互换（已钻孔件不能当无孔坯料）；
* 两份变更引用同一成品的冲突；
* 旧标签出库与改制同时发生（旧标作废、新标有效）；
* 现场未安装件退回补证（不扫码不能改制）；
* 撤回修改单：未动刀可恢复，已开切长度不可恢复；
* 短件不能变长、安装位缺件、真实长度、原材占用、有效交付标识与客户承诺。
"""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.asyncio


def H(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


async def _cut_everything(client, tokens, req_id, plan, bar_tag="Y-A-6000-01"):
    """批准→领料→扫码→锁定→逐刀报工→结束，返回该需求全部已切成品。"""
    await client.post(f"/api/plans/{plan['id']}/approve", headers=H(tokens["planner"]))
    ticket = (await client.post(f"/api/plans/{plan['id']}/pick-tickets",
                                headers=H(tokens["picker"]))).json()
    for b in ticket["bars"]:
        r = await client.post(f"/api/pick-tickets/{ticket['id']}/scan", headers=H(tokens["picker"]),
                              json={"scan_code": b["tag"]})
        assert r.status_code == 200, r.text
    assert (await client.post(f"/api/pick-tickets/{ticket['id']}/confirm",
                              headers=H(tokens["picker"]))).status_code == 200
    detail = (await client.get(f"/api/plans/{plan['id']}", headers=H(tokens["planner"]))).json()
    plan_bar_ids = sorted({p["plan_bar_id"] for p in detail["pieces"]})
    for pb_id in plan_bar_ids:
        job = (await client.post(f"/api/plan-bars/{pb_id}/start", headers=H(tokens["cutter"]))).json()
        pieces = sorted([p for p in detail["pieces"] if p["plan_bar_id"] == pb_id], key=lambda p: p["cut_no"])
        for i, p in enumerate(pieces):
            r = await client.post(f"/api/cut-jobs/{job['id']}/report", headers=H(tokens["cutter"]),
                                  json={"piece_id": p["id"], "idempotency_key": f"BASE-{pb_id}-{i}"})
            assert r.status_code == 200, r.text
        close = await client.post(f"/api/cut-jobs/{job['id']}/close", headers=H(tokens["cutter"]), json={})
        assert close.status_code == 200, close.text
    req = (await client.get(f"/api/requirements/{req_id}", headers=H(tokens["planner"]))).json()
    return {p["length_mm"]: p for p in req["pieces"] if p["status"] == "cut"}


async def _make_cut_requirement(client, tokens, code, lengths, bar_tag="Y-A-6000-01"):
    r = await client.post("/api/requirements", headers=H(tokens["planner"]), json={
        "project": "改制演示项目", "code": code, "material": "Q235方钢",
        "lines": [{"length_mm": ln, "quantity": 1, "grade": "A"} for ln in lengths],
    })
    assert r.status_code == 200, r.text
    req = r.json()
    plans = (await client.post(f"/api/requirements/{req['id']}/plans", headers=H(tokens["planner"]),
                               json={"bar_tags": [bar_tag]})).json()
    plan = next(p for p in plans["plans"] if p["strategy"] == "min_material")
    pieces = await _cut_everything(client, tokens, req["id"], plan, bar_tag)
    return req, pieces


async def _set_facts(client, tokens, piece_id, *, position, holes=None, finish="none", site="warehouse"):
    r = await client.post(f"/api/pieces/{piece_id}/physical-facts", headers=H(tokens["planner"]), json={
        "install_position": position, "holes": holes or [], "finish_status": finish, "site_status": site,
    })
    assert r.status_code == 200, r.text
    t = await client.post(f"/api/pieces/{piece_id}/issue-tag", headers=H(tokens["planner"]))
    assert t.status_code == 200, t.text
    return t.json()["code"]


async def _create_order(client, tokens, req_id, lines, *, swap=True, confirmed=True, ref="客户函-CG-1"):
    r = await client.post("/api/change-orders", headers=H(tokens["planner"]), json={
        "requirement_id": req_id, "title": "设计尺寸变更", "reason": "现场复尺后调整",
        "lines": lines, "swap_allowed": swap, "customer_confirmed": confirmed,
        "customer_reference": ref,
    })
    assert r.status_code == 200, r.text
    order = r.json()
    pv = await client.post(f"/api/change-orders/{order['id']}/preview", headers=H(tokens["planner"]))
    assert pv.status_code == 200, pv.text
    return order, pv.json()


def _line(position, old, new):
    return {"old_position": position, "old_length_mm": old, "new_length_mm": new,
            "scope": "uninstalled_only", "customer_confirmed": True}


# ------------------------------------------------------------- P1/P2 算例


async def test_worked_example_rematch_no_new_raw_material(client, tokens):
    """P1=3100@X, P2=2600@Y；新 X=2500、新 Y=3000；客户允许互换。"""
    req, pieces = await _make_cut_requirement(client, tokens, "REQ-MOD-1", [3100, 2600])
    p1, p2 = pieces[3100], pieces[2600]
    tag_p1 = await _set_facts(client, tokens, p1["id"], position="X")
    tag_p2 = await _set_facts(client, tokens, p2["id"], position="Y")

    order, preview = await _create_order(
        client, tokens, req["id"], [_line("X", 3100, 2500), _line("Y", 2600, 3000)]
    )
    keep, rematch = preview["strategies"]["keep"], preview["strategies"]["rematch"]

    # 保留归属：P1 原位 3100→2500；P2(2600) 不能变长 → 转余件 + 领 4000 原材补做 Y。
    assert keep["summary"]["rework_count"] == 1
    assert keep["summary"]["surplus_count"] == 1
    assert keep["summary"]["remake_count"] == 1
    assert keep["summary"]["blocked_count"] == 0
    assert keep["summary"]["new_raw_bars"][0]["tag"] == "Y-A-4000-01"
    rework_keep = keep["lists"]["rework"][0]
    # 裁短 600mm：5mm 锯缝，可登记余段 595mm，而不是把 600mm 全当余料。
    assert rework_keep["trim_mm"] == 600 and rework_keep["kerf_mm"] == 5
    assert rework_keep["offcut_mm"] == 595

    # 重匹配：P1→Y(3000)、P2→X(2500)，两件都裁 100mm，不用新原材，但两件都要重发标识。
    assert rematch["feasible"] is True
    assert rematch["summary"]["rework_count"] == 2
    assert rematch["summary"]["remake_count"] == 0
    assert rematch["summary"]["surplus_count"] == 0
    assert rematch["summary"]["new_raw_bars"] == []
    assert rematch["summary"]["relabel_count"] == 2
    for a in rematch["lists"]["rework"]:
        assert a["trim_mm"] == 100 and a["kerf_mm"] == 5 and a["offcut_mm"] == 95

    # 客户在批准前能看到逐件位承诺。
    promise = preview["customer_promise"]["rematch"]
    assert {x["position"] for x in promise["positions"]} == {"X", "Y"}
    assert all(x["handling"] == "rework" for x in promise["positions"])

    # 批准重匹配策略。
    ap = await client.post(f"/api/change-orders/{order['id']}/approve", headers=H(tokens["planner"]),
                           json={"strategy": "rematch"})
    assert ap.status_code == 200, ap.text
    detail = ap.json()

    # 旧标已作废，现场不能再凭旧标出库。
    for old_tag in (tag_p1, tag_p2):
        v = await client.post("/api/piece-tags/verify", headers=H(tokens["planner"]), json={"code": old_tag})
        assert v.status_code == 409 and v.json()["detail"]["code"] == "tag_void"

    # 逐件执行改制裁短。
    rework_actions = [a for a in detail["actions"] if a["action"] == "rework"]
    assert len(rework_actions) == 2
    new_tags = []
    for i, a in enumerate(rework_actions):
        r = await client.post(f"/api/change-actions/{a['id']}/modify", headers=H(tokens["cutter"]),
                              json={"idempotency_key": f"MOD-{i}"})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["job"]["balanced"] is True
        assert body["job"]["kerf_mm"] == 5 and body["job"]["offcut_mm"] == 95
        new_tags.append(body["new_tag_code"])

    # 新标有效，且按新件位签发。
    for code in new_tags:
        v = await client.post("/api/piece-tags/verify", headers=H(tokens["planner"]), json={"code": code})
        assert v.status_code == 200 and v.json()["valid"] is True

    # 交付核验：两件位都不缺件，真实长度等于新尺寸。
    check = (await client.get(f"/api/change-orders/{order['id']}/delivery-check",
                              headers=H(tokens["planner"]))).json()
    assert check["missing_positions"] == []
    by_pos = {r["position"]: r for r in check["positions"]}
    assert by_pos["X"]["actual_length_mm"] == 2500 and by_pos["X"]["length_matches"] is True
    assert by_pos["Y"]["actual_length_mm"] == 3000 and by_pos["Y"]["length_matches"] is True
    assert all(r["has_valid_tag"] for r in check["positions"])
    # 重匹配不占用新原材。
    assert check["occupied_raw_bars"] == []

    # 实物真实长度已落库且只减不增；标签按本改制单范围核对（旧标作废、新标有效）。
    order_tags = (await client.get(f"/api/change-orders/{order['id']}", headers=H(tokens["planner"]))).json()["tags"]
    active = [t for t in order_tags if t["status"] == "active"]
    voided = [t for t in order_tags if t["status"] == "void"]
    assert len(active) == 2 and len(voided) == 2
    assert {t["position"] for t in active} == {"X", "Y"}
    assert {t["position"] for t in voided} == {"X", "Y"}


async def test_keep_strategy_remakes_y_and_holds_surplus(client, tokens):
    req, pieces = await _make_cut_requirement(client, tokens, "REQ-MOD-2", [3100, 2600])
    p1, p2 = pieces[3100], pieces[2600]
    await _set_facts(client, tokens, p1["id"], position="X")
    await _set_facts(client, tokens, p2["id"], position="Y")

    order, preview = await _create_order(
        client, tokens, req["id"], [_line("X", 3100, 2500), _line("Y", 2600, 3000)]
    )
    ap = await client.post(f"/api/change-orders/{order['id']}/approve", headers=H(tokens["planner"]),
                           json={"strategy": "keep"})
    assert ap.status_code == 200, ap.text
    detail = ap.json()
    actions = {a["action"]: a for a in detail["actions"]}

    # 4000 原材被补做占用。
    inv = (await client.get("/api/inventory/bars", headers=H(tokens["planner"]))).json()
    bar_4000 = next(b for b in inv["bars"] if b["tag"] == "Y-A-4000-01")
    assert bar_4000["status"] == "reserved"

    # 转余件：P2 实物保留但退出 Y 件位。
    sp = await client.post(f"/api/change-actions/{actions['surplus']['id']}/surplus",
                           headers=H(tokens["cutter"]))
    assert sp.status_code == 200, sp.text
    assert sp.json()["status"] == "surplus"

    # 补做：占用 4000 切出 3000 件给 Y。
    rk = await client.post(f"/api/change-actions/{actions['remake']['id']}/remake",
                           headers=H(tokens["cutter"]),
                           json={"idempotency_key": "RK-1", "measured_length_mm": 3000})
    assert rk.status_code == 200, rk.text
    assert rk.json()["bar_tag"] == "Y-A-4000-01"

    # 原位改制 X：3100→2500。
    rm = await client.post(f"/api/change-actions/{actions['rework']['id']}/modify",
                           headers=H(tokens["cutter"]), json={"idempotency_key": "RM-KEEP-1"})
    assert rm.status_code == 200 and rm.json()["job"]["result_mm"] == 2500

    check = (await client.get(f"/api/change-orders/{order['id']}/delivery-check",
                              headers=H(tokens["planner"]))).json()
    by_pos = {r["position"]: r for r in check["positions"]}
    assert by_pos["X"]["actual_length_mm"] == 2500
    assert by_pos["Y"]["actual_length_mm"] == 3000
    assert check["missing_positions"] == []
    assert len(check["occupied_raw_bars"]) == 1 and check["occupied_raw_bars"][0]["position"] == "Y"


# ------------------------------------------------------------- 已安装不可处理


async def test_installed_piece_is_blocked_not_touched(client, tokens):
    req, pieces = await _make_cut_requirement(client, tokens, "REQ-MOD-3", [3100])
    p1 = pieces[3100]
    tag = await _set_facts(client, tokens, p1["id"], position="X", site="installed")

    order, preview = await _create_order(client, tokens, req["id"], [_line("X", 3100, 2500)])
    for strategy in ("keep", "rematch"):
        blocked = preview["strategies"][strategy]["lists"]["blocked"]
        assert len(blocked) == 1 and "已安装" in blocked[0]["constraint_note"]

    ap = await client.post(f"/api/change-orders/{order['id']}/approve", headers=H(tokens["planner"]),
                           json={"strategy": "keep"})
    assert ap.status_code == 200, ap.text
    action = next(a for a in ap.json()["actions"] if a["action"] == "blocked")
    assert action["status"] == "blocked"

    # 已安装件的现场标识不作废，仍有效。
    v = await client.post("/api/piece-tags/verify", headers=H(tokens["planner"]), json={"code": tag})
    assert v.status_code == 200 and v.json()["valid"] is True

    check = (await client.get(f"/api/change-orders/{order['id']}/delivery-check",
                              headers=H(tokens["planner"]))).json()
    row = next(r for r in check["positions"] if r["position"] == "X")
    assert row["action"] == "blocked" and row["actual_length_mm"] == 3100
    assert row["length_matches"] is False  # 新尺寸 2500 未落实，提示现场仍需处置


# ------------------------------------------------------------- 孔位阻止互换


async def test_holes_block_rematch_and_blank_stock_rule(client, tokens):
    req, pieces = await _make_cut_requirement(client, tokens, "REQ-MOD-4", [3100, 2600])
    p1, p2 = pieces[3100], pieces[2600]
    await _set_facts(client, tokens, p1["id"], position="X")  # 无孔
    await _set_facts(client, tokens, p2["id"], position="Y",
                     holes=[{"hole_id": "H1", "offset_mm": 500, "diameter_mm": 12}])  # 已钻孔

    order, preview = await _create_order(
        client, tokens, req["id"], [_line("X", 3100, 2500), _line("Y", 2600, 3000)]
    )
    rematch = preview["strategies"]["rematch"]
    # 互换会把钻孔件放到无孔件位（或反之），孔位不相容 → 重匹配不可行。
    assert rematch["feasible"] is False
    reasons = " ".join(a["constraint_note"] for a in rematch["lists"]["blocked"])
    assert "孔位" in reasons

    # 保留归属仍可行：X 原位改制，Y 走补做，绝不把钻孔的 P2 当无孔坯料拉长。
    keep = preview["strategies"]["keep"]
    assert keep["feasible"] is True
    assert keep["summary"]["remake_count"] == 1


# ------------------------------------------------------------- 两份变更引用同一成品


async def test_two_change_orders_cannot_claim_same_piece(client, tokens):
    req, pieces = await _make_cut_requirement(client, tokens, "REQ-MOD-5", [3100])
    p1 = pieces[3100]
    await _set_facts(client, tokens, p1["id"], position="X")

    order_a, _ = await _create_order(client, tokens, req["id"], [_line("X", 3100, 2500)])
    order_b, _ = await _create_order(client, tokens, req["id"], [_line("X", 3100, 2400)])

    ok = await client.post(f"/api/change-orders/{order_b['id']}/approve", headers=H(tokens["planner"]),
                           json={"strategy": "keep"})
    assert ok.status_code == 200, ok.text
    clash = await client.post(f"/api/change-orders/{order_a['id']}/approve", headers=H(tokens["planner"]),
                              json={"strategy": "keep"})
    assert clash.status_code == 409
    assert clash.json()["detail"]["code"] == "piece_already_on_change_order"


# ------------------------------------------------------------- 旧标签出库与改制并发


async def test_old_tag_rejected_for_outbound_after_approval(client, tokens):
    req, pieces = await _make_cut_requirement(client, tokens, "REQ-MOD-6", [3100])
    p1 = pieces[3100]
    old_tag = await _set_facts(client, tokens, p1["id"], position="X")

    order, _ = await _create_order(client, tokens, req["id"], [_line("X", 3100, 2500)])
    ap = await client.post(f"/api/change-orders/{order['id']}/approve", headers=H(tokens["planner"]),
                           json={"strategy": "keep"})
    detail = ap.json()
    rework = next(a for a in detail["actions"] if a["action"] == "rework")

    # 改制批准的同时，旧标立即失效，出库核验被拒。
    bad = await client.post("/api/piece-tags/verify", headers=H(tokens["planner"]), json={"code": old_tag})
    assert bad.status_code == 409 and bad.json()["detail"]["code"] == "tag_void"

    # 改制继续推进并签发新标。
    done = await client.post(f"/api/change-actions/{rework['id']}/modify", headers=H(tokens["cutter"]),
                             json={"idempotency_key": "MOD-CONC-1"})
    assert done.status_code == 200
    good = await client.post("/api/piece-tags/verify", headers=H(tokens["planner"]),
                             json={"code": done.json()["new_tag_code"]})
    assert good.status_code == 200 and good.json()["valid"] is True


# ------------------------------------------------------------- 退回补证


async def test_on_site_piece_requires_scan_before_modify(client, tokens):
    req, pieces = await _make_cut_requirement(client, tokens, "REQ-MOD-7", [3100])
    p1 = pieces[3100]
    old_tag = await _set_facts(client, tokens, p1["id"], position="X", site="on_site_uninstalled")

    order, _ = await _create_order(client, tokens, req["id"], [_line("X", 3100, 2500)])
    ap = await client.post(f"/api/change-orders/{order['id']}/approve", headers=H(tokens["planner"]),
                           json={"strategy": "keep"})
    rework = next(a for a in ap.json()["actions"] if a["action"] == "rework")

    # 未扫码核对，远程改制被拒。
    no_scan = await client.post(f"/api/change-actions/{rework['id']}/modify", headers=H(tokens["cutter"]),
                                json={"idempotency_key": "MOD-NS-1"})
    assert no_scan.status_code == 409 and no_scan.json()["detail"]["code"] == "must_scan_first"

    # 凭已作废旧标扫码退回（现场实物仍贴旧标），生成退回补证。
    scan = await client.post(f"/api/change-orders/{order['id']}/scan-verify", headers=H(tokens["picker"]),
                             json={"scan_code": old_tag})
    assert scan.status_code == 200, scan.text
    assert scan.json()["void_tag_used"] is True
    assert scan.json()["piece"]["actual_length_mm"] == 3100

    # 之后才能改制。
    ok = await client.post(f"/api/change-actions/{rework['id']}/modify", headers=H(tokens["cutter"]),
                           json={"idempotency_key": "MOD-NS-2"})
    assert ok.status_code == 200 and ok.json()["job"]["result_mm"] == 2500

    full = (await client.get(f"/api/change-orders/{order['id']}", headers=H(tokens["planner"]))).json()
    assert len(full["return_proofs"]) == 1
    assert full["return_proofs"][0]["measured_length_mm"] == 3100


# ------------------------------------------------------------- 撤回修改单


async def test_withdraw_after_cut_keeps_reduced_length(client, tokens):
    req, pieces = await _make_cut_requirement(client, tokens, "REQ-MOD-8", [3100, 2600])
    p1, p2 = pieces[3100], pieces[2600]
    await _set_facts(client, tokens, p1["id"], position="X")
    await _set_facts(client, tokens, p2["id"], position="Y")
    order, _ = await _create_order(
        client, tokens, req["id"], [_line("X", 3100, 2500), _line("Y", 2600, 3000)]
    )
    ap = await client.post(f"/api/change-orders/{order['id']}/approve", headers=H(tokens["planner"]),
                           json={"strategy": "rematch"})
    rework = next(a for a in ap.json()["actions"] if a["target_position"] == "Y")
    done = await client.post(f"/api/change-actions/{rework['id']}/modify", headers=H(tokens["cutter"]),
                             json={"idempotency_key": "MOD-WD-1"})
    assert done.status_code == 200 and done.json()["piece"]["actual_length_mm"] == 3000

    wd = await client.post(f"/api/change-orders/{order['id']}/withdraw", headers=H(tokens["planner"]),
                           json={"note": "客户暂缓变更"})
    assert wd.status_code == 200, wd.text
    body = wd.json()
    assert body["executed_modify_jobs"] == 1 and body["length_restored"] is False

    # 已减少的长度不得恢复。
    check = (await client.get(f"/api/change-orders/{order['id']}/delivery-check",
                              headers=H(tokens["planner"]))).json()
    y_row = next(r for r in check["positions"] if r["position"] == "Y")
    assert y_row["actual_length_mm"] == 3000

    tasks = (await client.get("/api/rework-tasks", headers=H(tokens["planner"]))).json()["tasks"]
    assert any(t["reason"] == "change_withdraw" for t in tasks)


async def test_clean_withdraw_restores_tags_and_releases_stock(client, tokens):
    req, pieces = await _make_cut_requirement(client, tokens, "REQ-MOD-9", [3100, 2600])
    p1, p2 = pieces[3100], pieces[2600]
    tag = await _set_facts(client, tokens, p1["id"], position="X")
    await _set_facts(client, tokens, p2["id"], position="Y")
    order, _ = await _create_order(
        client, tokens, req["id"], [_line("X", 3100, 2500), _line("Y", 2600, 3000)]
    )
    ap = await client.post(f"/api/change-orders/{order['id']}/approve", headers=H(tokens["planner"]),
                           json={"strategy": "keep"})
    assert ap.status_code == 200
    # 未动刀即撤回。
    wd = await client.post(f"/api/change-orders/{order['id']}/withdraw", headers=H(tokens["planner"]),
                           json={"note": "变更取消"})
    assert wd.json()["executed_modify_jobs"] == 0

    # 旧标识恢复有效；补做占用的 4000 原材释放。
    v = await client.post("/api/piece-tags/verify", headers=H(tokens["planner"]), json={"code": tag})
    assert v.status_code == 200 and v.json()["valid"] is True
    inv = (await client.get("/api/inventory/bars", headers=H(tokens["planner"]))).json()
    bar_4000 = next(b for b in inv["bars"] if b["tag"] == "Y-A-4000-01")
    assert bar_4000["status"] == "available"


# ------------------------------------------------------------- 短件不能变长 / 客户确认


async def test_short_piece_cannot_lengthen_and_customer_confirmation_required(client, tokens):
    req, pieces = await _make_cut_requirement(client, tokens, "REQ-MOD-10", [2600])
    p2 = pieces[2600]
    await _set_facts(client, tokens, p2["id"], position="Y")

    # 实物档案接口本身拒绝把真实长度改大。
    bad = await client.post(f"/api/pieces/{p2['id']}/physical-facts", headers=H(tokens["planner"]), json={
        "install_position": "Y", "holes": [], "finish_status": "none",
        "site_status": "warehouse", "actual_length_mm": 3000,
    })
    assert bad.status_code == 409 and bad.json()["detail"]["code"] == "cannot_lengthen"

    # 未客户确认不得批准。
    order, _ = await _create_order(client, tokens, req["id"], [_line("Y", 2600, 3000)],
                                   swap=False, confirmed=False)
    no_cust = await client.post(f"/api/change-orders/{order['id']}/approve", headers=H(tokens["planner"]),
                                json={"strategy": "keep"})
    assert no_cust.status_code == 409 and no_cust.json()["detail"]["code"] == "customer_not_confirmed"

    # 客户未允许互换时 rematch 策略被拒。
    order2, preview2 = await _create_order(client, tokens, req["id"], [_line("Y", 2600, 3000)],
                                           swap=False, confirmed=True)
    no_swap = await client.post(f"/api/change-orders/{order2['id']}/approve", headers=H(tokens["planner"]),
                                json={"strategy": "rematch"})
    assert no_swap.status_code == 409 and no_swap.json()["detail"]["code"] == "swap_not_allowed"
    # 预览里 rematch 为 None（未允许互换）。
    assert preview2["strategies"]["rematch"] is None
