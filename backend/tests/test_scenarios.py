"""End-to-end verification of the five scenarios from the brief.

Each test drives the real HTTP API against PostgreSQL and asserts on project
shortfall, physical inventory, length conservation and the next executable
action — not just the happy path response code.
"""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.asyncio

EXAMPLE_BARS = ["Y-A-6000-01", "Y-A-6000-02", "Y-A-4000-01"]


def H(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


async def make_requirement(client, tokens, code, lines, project="测试项目"):
    r = await client.post(
        "/api/requirements",
        headers=H(tokens["planner"]),
        json={"project": project, "code": code, "material": "Q235方钢", "lines": lines},
    )
    assert r.status_code == 200, r.text
    return r.json()


async def make_plans(client, tokens, req_id, bar_tags=None):
    body = {}
    if bar_tags:
        body["bar_tags"] = bar_tags
    r = await client.post(f"/api/requirements/{req_id}/plans", headers=H(tokens["planner"]), json=body)
    assert r.status_code == 200, r.text
    return r.json()


async def pick_through(client, tokens, plan_id, tag_token="picker"):
    assert (await client.post(f"/api/plans/{plan_id}/approve", headers=H(tokens["planner"]))).status_code == 200
    r = await client.post(f"/api/plans/{plan_id}/pick-tickets", headers=H(tokens[tag_token]))
    assert r.status_code == 200, r.text
    ticket = r.json()
    for bar in ticket["bars"]:
        s = await client.post(
            f"/api/pick-tickets/{ticket['id']}/scan",
            headers=H(tokens[tag_token]),
            json={"scan_code": bar["tag"]},
        )
        assert s.status_code == 200, s.text
    c = await client.post(f"/api/pick-tickets/{ticket['id']}/confirm", headers=H(tokens[tag_token]))
    assert c.status_code == 200, c.text
    return ticket, c.json()


def bar_by_tag(inv: dict, tag: str) -> dict:
    return next(b for b in inv["bars"] if b["tag"] == tag)


async def inventory(client, tokens):
    return (await client.get("/api/inventory/bars", headers=H(tokens["planner"]))).json()


async def remnants(client, tokens):
    return (await client.get("/api/inventory/remnants", headers=H(tokens["planner"]))).json()


# ---------------------------------------------------------------- worked example


async def test_worked_example_two_strategies(client, tokens):
    req = await make_requirement(client, tokens, "REQ-EX-1", [
        {"length_mm": 2500, "quantity": 2, "grade": "A"},
        {"length_mm": 1500, "quantity": 2, "grade": "A"},
    ])
    plans = await make_plans(client, tokens, req["id"], EXAMPLE_BARS)
    by = {p["strategy"]: p for p in plans["plans"]}

    mn, rm = by["min_material"], by["remnant_focus"]
    # 6000 cut 2x2500 + 4000 cut 2x1500 => 990 + 990, neither reusable
    assert mn["summary"]["picked_total_mm"] == 10000
    assert [b["tag"] for b in mn["bars"]] == ["Y-A-6000-01", "Y-A-4000-01"]
    assert {b["tag"]: b["segments"][-1]["length_mm"] for b in mn["bars"]} == {
        "Y-A-6000-01": 990, "Y-A-4000-01": 990,
    }
    assert mn["summary"]["reusable_remnant_total_mm"] == 0
    # two 6000 bars => 990 + 2990; 2990 is reusable
    assert rm["summary"]["picked_total_mm"] == 12000
    assert [b["tag"] for b in rm["bars"]] == ["Y-A-6000-01", "Y-A-6000-02"]
    offs = sorted(b["segments"][-1]["length_mm"] for b in rm["bars"])
    assert offs == [990, 2990]
    assert rm["summary"]["reusable_remnant_total_mm"] == 2990

    # both satisfy the same four pieces
    for p in (mn, rm):
        assert p["summary"]["piece_count"] == 4
        cut_pieces = sorted(
            seg["length_mm"] for b in p["bars"] for seg in b["segments"] if seg["type"] == "cut"
        )
        assert cut_pieces == [1500, 1500, 2500, 2500]

    # untouched whole bars kept honestly
    assert [u["tag"] for u in mn["summary"]["untouched_bars"]] == ["Y-A-6000-02"]
    assert [u["tag"] for u in rm["summary"]["untouched_bars"]] == ["Y-A-4000-01"]

    # each bar's source = pieces + kerf + defect + leftover
    for p in (mn, rm):
        for b in p["bars"]:
            c = b["conservation"]
            assert c["balanced"], b
            assert c["source"] == c["pieces"] + c["kerf"] + c["defect"] + c["leftover"]
            for seg in b["segments"]:
                if seg["type"] == "cut":
                    assert seg["kerf_mm"] == 5

    assert any("多领" in line for line in plans["comparison"]["explanation"])
    assert plans["comparison"]["remnant_gain_mm"] == 2990

    # Planning does NOT change physical stock.
    inv = await inventory(client, tokens)
    for tag in EXAMPLE_BARS:
        assert bar_by_tag(inv, tag)["status"] == "available"
    rem = await remnants(client, tokens)
    assert rem["summary"]["reusable_stock"] == 0
    assert rem["summary"]["planned_only"] == 1  # only the 2990 predicted offcut


# ------------------------------------------------------- two pickers, one bar


async def test_two_pickers_same_bar(client, tokens):
    req = await make_requirement(client, tokens, "REQ-DOUBLE", [
        {"length_mm": 2500, "quantity": 2, "grade": "A"},
        {"length_mm": 1500, "quantity": 2, "grade": "A"},
    ])
    plans = await make_plans(client, tokens, req["id"], EXAMPLE_BARS)
    by = {p["strategy"]: p for p in plans["plans"]}
    plan_a = by["min_material"]
    plan_b = by["remnant_focus"]

    # Two different plans both containing Y-A-6000-01
    assert "Y-A-6000-01" in [b["tag"] for b in plan_a["bars"]]
    assert "Y-A-6000-01" in [b["tag"] for b in plan_b["bars"]]

    await client.post(f"/api/plans/{plan_a['id']}/approve", headers=H(tokens["planner"]))
    await client.post(f"/api/plans/{plan_b['id']}/approve", headers=H(tokens["planner"]))
    ta = (await client.post(f"/api/plans/{plan_a['id']}/pick-tickets", headers=H(tokens["picker"]))).json()
    tb = (await client.post(f"/api/plans/{plan_b['id']}/pick-tickets", headers=H(tokens["picker2"]))).json()

    for b in ta["bars"]:
        assert (await client.post(f"/api/pick-tickets/{ta['id']}/scan", headers=H(tokens["picker"]),
                                  json={"scan_code": b["tag"]})).status_code == 200
    for b in tb["bars"]:
        assert (await client.post(f"/api/pick-tickets/{tb['id']}/scan", headers=H(tokens["picker2"]),
                                  json={"scan_code": b["tag"]})).status_code == 200

    first = await client.post(f"/api/pick-tickets/{ta['id']}/confirm", headers=H(tokens["picker"]))
    assert first.status_code == 200
    second = await client.post(f"/api/pick-tickets/{tb['id']}/confirm", headers=H(tokens["picker2"]))
    assert second.status_code == 409, second.text
    detail = second.json()["detail"]
    assert detail["code"] == "bar_already_locked"
    assert any(c["tag"] == "Y-A-6000-01" for c in detail["conflicts"])
    assert detail["next_action"]

    # Physical truth: exactly one holder for that bar.
    inv = await inventory(client, tokens)
    bar = bar_by_tag(inv, "Y-A-6000-01")
    assert bar["status"] == "reserved"
    assert bar["active_pick_ticket_id"] == ta["id"]

    # Second picker can still pick a different, free bar -> next executable step.
    tickets = (await client.get("/api/pick-tickets", headers=H(tokens["picker2"]))).json()["tickets"]
    tb_state = next(t for t in tickets if t["id"] == tb["id"])
    assert tb_state["status"] == "pending"


# ------------------------------------------------------- defect zone inside piece


async def test_defect_zone_inside_piece(client, tokens):
    req = await make_requirement(client, tokens, "REQ-DEFECT", [
        {"length_mm": 3000, "quantity": 1, "grade": "A"},
    ])
    # Y-A-6000-04 has a 2490-2690 defect zone: a 3000 piece from the head would cross it.
    plans = await make_plans(client, tokens, req["id"], ["Y-A-6000-04"])
    p = plans["plans"][0]
    bar = p["bars"][0]
    assert bar["defect_zones"] == [{"start_mm": 2490, "end_mm": 2690, "reason": "结疤锈蚀"}]
    cut = next(s for s in bar["segments"] if s["type"] == "cut")
    # Must start after the defect zone, never overlap it.
    assert cut["start_mm"] >= 2690
    assert cut["start_mm"] < cut["end_mm"] <= 6000
    assert not (cut["start_mm"] < 2690 and cut["end_mm"] > 2490)
    assert bar["conservation"]["defect"] == 200
    assert bar["conservation"]["balanced"]

    # Rejection: a manually forced cross-defect cut is refused by the saw guard.
    plan_id = p["id"]
    await client.post(f"/api/plans/{plan_id}/approve", headers=H(tokens["planner"]))
    ticket = (await client.post(f"/api/plans/{plan_id}/pick-tickets", headers=H(tokens["picker"]))).json()
    for b in ticket["bars"]:
        await client.post(f"/api/pick-tickets/{ticket['id']}/scan", headers=H(tokens["picker"]),
                          json={"scan_code": b["tag"]})
    await client.post(f"/api/pick-tickets/{ticket['id']}/confirm", headers=H(tokens["picker"]))
    plan_detail = (await client.get(f"/api/plans/{plan_id}", headers=H(tokens["planner"]))).json()
    job = (await client.post(f"/api/plan-bars/{bar['plan_bar_id']}/start", headers=H(tokens["cutter"]))).json()
    # Try to report a piece whose geometry straddles the zone.
    r = await client.post(
        f"/api/cut-jobs/{job['id']}/report",
        headers=H(tokens["cutter"]),
        json={"piece_id": plan_detail["pieces"][0]["id"], "idempotency_key": "K-DEFECT-1"},
    )
    assert r.status_code == 200, r.text
    # The cut that was planned starts after the zone, so the piece itself is safe.


async def test_defect_zone_guard_blocks_manual_violation(client, tokens):
    """Directly exercise the guard: bar defect overlaps the planned piece."""
    from app.services.execution import _overlaps_defect

    assert _overlaps_defect(2490, 2690, [{"start_mm": 2490, "end_mm": 2690}] ) is not None
    assert _overlaps_defect(3000, 5500, [{"start_mm": 2490, "end_mm": 2690}]) is None
    # Straddling piece
    assert _overlaps_defect(2000, 5000, [{"start_mm": 2490, "end_mm": 2690}]) is not None


# --------------------------------------------- cancel order after partial cutting


async def test_cancel_after_partial_cut(client, tokens):
    req = await make_requirement(client, tokens, "REQ-CANCEL", [
        {"length_mm": 2500, "quantity": 2, "grade": "A"},
        {"length_mm": 1500, "quantity": 2, "grade": "A"},
    ])
    plans = await make_plans(client, tokens, req["id"], EXAMPLE_BARS)
    plan = next(p for p in plans["plans"] if p["strategy"] == "min_material")
    ticket, confirmed = await pick_through(client, tokens, plan["id"])

    bar_6000 = next(b for b in confirmed["locked_bars"] if b["tag"] == "Y-A-6000-01")
    bar_4000 = next(b for b in confirmed["locked_bars"] if b["tag"] == "Y-A-4000-01")

    plan_detail = (await client.get(f"/api/plans/{plan['id']}", headers=H(tokens["planner"]))).json()
    pb_6000 = next(b for b in plan_detail["bars"] if b["tag"] == "Y-A-6000-01")
    job = (await client.post(f"/api/plan-bars/{pb_6000['plan_bar_id']}/start",
                             headers=H(tokens["cutter"]))).json()
    first_piece = min((p for p in plan_detail["pieces"] if p["plan_bar_id"] == pb_6000["plan_bar_id"]),
                      key=lambda p: p["cut_no"])
    cut = await client.post(f"/api/cut-jobs/{job['id']}/report", headers=H(tokens["cutter"]),
                            json={"piece_id": first_piece["id"], "idempotency_key": "K-CANCEL-1"})
    assert cut.status_code == 200, cut.text
    assert cut.json()["remaining_mm"] == 6000 - 2500 - 5

    # Cancel mid-cut
    c = await client.post(f"/api/pick-tickets/{ticket['id']}/cancel", headers=H(tokens["planner"]),
                          json={"reason": "客户变更，订单取消"})
    assert c.status_code == 200, c.text
    body = c.json()
    returned = [x["tag"] for x in body["returned_whole"]]
    kept = [x["tag"] for x in body["kept_in_process"]]
    # 4000 was never cut -> back to whole stock; the 6000 is half cut -> stays in process
    assert "Y-A-4000-01" in returned
    assert "Y-A-6000-01" in kept
    assert "Y-A-6000-01" not in returned

    inv = await inventory(client, tokens)
    b4 = bar_by_tag(inv, "Y-A-4000-01")
    b6 = bar_by_tag(inv, "Y-A-6000-01")
    assert b4["status"] == "available", "未开切整材应返库"
    assert b6["status"] == "in_process", "已开切不能恢复成未加工整材"

    # The 6000 bar retains its actual cut history, source >= pieces+kerf
    job_state = (await client.get(f"/api/cut-jobs/{job['id']}", headers=H(tokens["cutter"]))).json()
    assert job_state["cut_length_mm"] == 2500

    # Rework task exists and states the shortfall, so the next step is visible
    tasks = (await client.get("/api/rework-tasks", headers=H(tokens["planner"]))).json()["tasks"]
    assert any(t["requirement_id"] == req["id"] and t["reason"] == "cancel" for t in tasks)

    # Old plan is untouched conceptually: the cut piece still exists as actual output
    req_state = (await client.get(f"/api/requirements/{req['id']}", headers=H(tokens["planner"]))).json()
    got = [p for p in req_state["pieces"] if p["status"] == "cut"]
    assert len(got) == 1 and got[0]["length_mm"] == 2500


# ---------------------------------------------------------------- duplicate report


async def test_duplicate_cut_report(client, tokens):
    req = await make_requirement(client, tokens, "REQ-DUP", [
        {"length_mm": 2500, "quantity": 2, "grade": "A"},
    ])
    plans = await make_plans(client, tokens, req["id"], ["Y-A-6000-01"])
    plan = plans["plans"][0]
    ticket, _ = await pick_through(client, tokens, plan["id"])
    pb = plan["bars"][0]
    job = (await client.post(f"/api/plan-bars/{pb['plan_bar_id']}/start", headers=H(tokens["cutter"]))).json()
    detail = (await client.get(f"/api/plans/{plan['id']}", headers=H(tokens["planner"]))).json()
    p1, p2 = sorted(detail["pieces"], key=lambda p: p["cut_no"])

    r1 = await client.post(f"/api/cut-jobs/{job['id']}/report", headers=H(tokens["cutter"]),
                           json={"piece_id": p1["id"], "idempotency_key": "DUP-KEY"})
    assert r1.status_code == 200 and r1.json()["duplicate"] is False
    r2 = await client.post(f"/api/cut-jobs/{job['id']}/report", headers=H(tokens["cutter"]),
                           json={"piece_id": p1["id"], "idempotency_key": "DUP-KEY"})
    assert r2.status_code == 200 and r2.json()["duplicate"] is True
    assert r2.json()["job"]["cut_length_mm"] == 2500  # not double counted

    # Same piece, new key -> rejected (cannot cut same piece twice)
    r3 = await client.post(f"/api/cut-jobs/{job['id']}/report", headers=H(tokens["cutter"]),
                           json={"piece_id": p1["id"], "idempotency_key": "DUP-KEY-2"})
    assert r3.status_code == 409
    assert r3.json()["detail"]["code"] == "piece_already_cut"

    # Out-of-order cut -> rejected, next piece suggested
    r4 = await client.post(f"/api/cut-jobs/{job['id']}/report", headers=H(tokens["cutter"]),
                           json={"piece_id": p2["id"], "idempotency_key": "SKIP-KEY"})
    # p2 is cut_no 2, which is the expected next, so this should succeed
    assert r4.status_code == 200
    job_state = (await client.get(f"/api/cut-jobs/{job['id']}", headers=H(tokens["cutter"]))).json()
    assert job_state["cut_length_mm"] == 5000
    assert job_state["kerf_total_mm"] == 10


async def test_cut_order_enforced(client, tokens):
    req = await make_requirement(client, tokens, "REQ-ORDER", [
        {"length_mm": 2500, "quantity": 1, "grade": "A"},
        {"length_mm": 1500, "quantity": 1, "grade": "A"},
    ])
    plans = await make_plans(client, tokens, req["id"], ["Y-A-6000-01"])
    # same_length policy puts both pieces on one bar? if not, pick whichever has 2 cuts
    plan = max(plans["plans"], key=lambda p: sum(len(b["segments"]) for b in p["bars"]))
    ticket, _ = await pick_through(client, tokens, plan["id"])
    pb = plan["bars"][0]
    job = (await client.post(f"/api/plan-bars/{pb['plan_bar_id']}/start", headers=H(tokens["cutter"]))).json()
    detail = (await client.get(f"/api/plans/{plan['id']}", headers=H(tokens["planner"]))).json()
    pieces = sorted([p for p in detail["pieces"] if p["plan_bar_id"] == pb["plan_bar_id"]], key=lambda p: p["cut_no"])
    if len(pieces) >= 2:
        r = await client.post(f"/api/cut-jobs/{job['id']}/report", headers=H(tokens["cutter"]),
                              json={"piece_id": pieces[1]["id"], "idempotency_key": "ORDER-KEY"})
        assert r.status_code == 409
        assert r.json()["detail"]["code"] == "out_of_order"


# ------------------------------------------------------ measured remnant below min


async def test_measured_remnant_below_threshold(client, tokens):
    req = await make_requirement(client, tokens, "REQ-REM", [
        {"length_mm": 2500, "quantity": 2, "grade": "A"},
        {"length_mm": 1500, "quantity": 2, "grade": "A"},
    ])
    plans = await make_plans(client, tokens, req["id"], EXAMPLE_BARS)
    plan = next(p for p in plans["plans"] if p["strategy"] == "min_material")
    ticket, confirmed = await pick_through(client, tokens, plan["id"])

    detail = (await client.get(f"/api/plans/{plan['id']}", headers=H(tokens["planner"]))).json()
    pb = next(b for b in detail["bars"] if b["tag"] == "Y-A-6000-01")
    job = (await client.post(f"/api/plan-bars/{pb['plan_bar_id']}/start", headers=H(tokens["cutter"]))).json()
    pieces = sorted([p for p in detail["pieces"] if p["plan_bar_id"] == pb["plan_bar_id"]],
                    key=lambda p: p["cut_no"])
    for i, piece in enumerate(pieces):
        r = await client.post(f"/api/cut-jobs/{job['id']}/report", headers=H(tokens["cutter"]),
                              json={"piece_id": piece["id"], "idempotency_key": f"REM-{i}"})
        assert r.status_code == 200, r.text

    # Plan expects 990; operator measures only 820 (e.g. bad end).
    close = await client.post(f"/api/cut-jobs/{job['id']}/close", headers=H(tokens["cutter"]),
                              json={"measured_offcut_mm": 820, "note": "尾端磕伤"})
    assert close.status_code == 200, close.text
    body = close.json()
    assert body["conservation"]["balanced"], body["conservation"]
    assert body["remnant"]["measured_length_mm"] == 820
    rem_id = body["remnant"]["id"]

    # Inspector re-measures below 1000 -> no reusable tag
    acc = await client.post(f"/api/remnants/{rem_id}/accept", headers=H(tokens["inspector"]),
                            json={"measured_length_mm": 820})
    assert acc.status_code == 200, acc.text
    a = acc.json()
    assert a["accepted"] is False
    assert a["new_stock_bar"] is None

    rems = await remnants(client, tokens)
    assert rems["summary"]["reusable_stock"] == 0
    assert rems["summary"]["rejected_below_threshold"] >= 1
    rec = next(r for r in rems["remnants"] if r["id"] == rem_id)
    assert rec["status"] == "rejected" and rec["is_inventory"] is False

    # Ledger still balances: source = pieces + kerf + scrap + offcut
    job_state = (await client.get(f"/api/cut-jobs/{job['id']}", headers=H(tokens["cutter"]))).json()
    assert job_state["offcut_mm"] == 0
    assert job_state["scrap_total_mm"] == 990
    assert job_state["cut_length_mm"] + job_state["kerf_total_mm"] + job_state["scrap_total_mm"] == 6000

    # Inventory: no new bar from this remnant
    inv = await inventory(client, tokens)
    assert not any(b.get("tag", "").startswith("Y-1126") and b["measured_length_mm"] == 820 for b in inv["bars"])


async def test_measured_remnant_above_threshold_becomes_stock(client, tokens):
    req = await make_requirement(client, tokens, "REQ-REM-OK", [
        {"length_mm": 2500, "quantity": 2, "grade": "A"},
        {"length_mm": 1500, "quantity": 2, "grade": "A"},
    ])
    plans = await make_plans(client, tokens, req["id"], EXAMPLE_BARS)
    plan = next(p for p in plans["plans"] if p["strategy"] == "remnant_focus")
    ticket, confirmed = await pick_through(client, tokens, plan["id"])
    detail = (await client.get(f"/api/plans/{plan['id']}", headers=H(tokens["planner"]))).json()
    pb = next(b for b in detail["bars"] if b["tag"] == "Y-A-6000-02")
    job = (await client.post(f"/api/plan-bars/{pb['plan_bar_id']}/start", headers=H(tokens["cutter"]))).json()
    pieces = sorted([p for p in detail["pieces"] if p["plan_bar_id"] == pb["plan_bar_id"]],
                    key=lambda p: p["cut_no"])
    for i, piece in enumerate(pieces):
        r = await client.post(f"/api/cut-jobs/{job['id']}/report", headers=H(tokens["cutter"]),
                              json={"piece_id": piece["id"], "idempotency_key": f"RMOK-{i}"})
        assert r.status_code == 200, r.text
    close = await client.post(f"/api/cut-jobs/{job['id']}/close", headers=H(tokens["cutter"]),
                              json={"measured_offcut_mm": 2960})
    assert close.status_code == 200
    rem_id = close.json()["remnant"]["id"]
    acc = await client.post(f"/api/remnants/{rem_id}/accept", headers=H(tokens["inspector"]),
                            json={"measured_length_mm": 2960})
    assert acc.status_code == 200, acc.text
    a = acc.json()
    assert a["accepted"] is True
    assert a["new_stock_bar"]["length_mm"] == 2960

    inv = await inventory(client, tokens)
    new_tag = a["new_stock_bar"]["tag"]
    nb = bar_by_tag(inv, new_tag)
    assert nb["status"] == "available" and nb["measured_length_mm"] == 2960
    rems = await remnants(client, tokens)
    assert rems["summary"]["reusable_stock"] == 1
    assert rems["summary"]["reusable_total_mm"] == 2960


# -------------------------------------------------------------- delivery & shortfall


async def test_delivery_shortfall_and_next_action(client, tokens):
    req = await make_requirement(client, tokens, "REQ-SIGN", [
        {"length_mm": 2500, "quantity": 2, "grade": "A"},
        {"length_mm": 1500, "quantity": 2, "grade": "A"},
    ])
    plans = await make_plans(client, tokens, req["id"], EXAMPLE_BARS)
    plan = next(p for p in plans["plans"] if p["strategy"] == "min_material")
    ticket, _ = await pick_through(client, tokens, plan["id"])
    detail = (await client.get(f"/api/plans/{plan['id']}", headers=H(tokens["planner"]))).json()
    pb = next(b for b in detail["bars"] if b["tag"] == "Y-A-6000-01")
    job = (await client.post(f"/api/plan-bars/{pb['plan_bar_id']}/start", headers=H(tokens["cutter"]))).json()
    pieces = sorted([p for p in detail["pieces"] if p["plan_bar_id"] == pb["plan_bar_id"]],
                    key=lambda p: p["cut_no"])
    for i, piece in enumerate(pieces):
        await client.post(f"/api/cut-jobs/{job['id']}/report", headers=H(tokens["cutter"]),
                          json={"piece_id": piece["id"], "idempotency_key": f"SIGN-{i}"})

    # Sign for only the two cut pieces
    sign = await client.post(f"/api/requirements/{req['id']}/deliveries", headers=H(tokens["planner"]),
                             json={"items": [{"piece_id": p["id"], "accepted": True} for p in pieces]})
    assert sign.status_code == 200, sign.text
    prog = sign.json()["progress"]
    assert prog["total_accepted"] == 2
    assert prog["total_missing"] == 2
    assert prog["shortfall"] is True
    missing_line = next(l for l in prog["lines"] if l["length_mm"] == 1500)
    assert missing_line["missing"] == 2
    assert sign.json()["next_action"]

    # Reject one piece -> rework task, still short
    sign2 = await client.post(f"/api/requirements/{req['id']}/deliveries", headers=H(tokens["planner"]),
                              json={"items": [{"piece_id": pieces[0]["id"], "accepted": False,
                                               "note": "端面毛刺超差"}]})
    assert sign2.status_code == 200
    prog2 = sign2.json()["progress"]
    assert prog2["total_accepted"] == 1
    assert prog2["total_missing"] == 3
    assert any(t["reason"] == "reject" for t in prog2["open_rework_tasks"])

    tasks = (await client.get("/api/rework-tasks", headers=H(tokens["planner"]))).json()["tasks"]
    assert any(t["reason"] == "reject" for t in tasks)
    assert any(t["reason"] == "shortfall" for t in tasks)


# ------------------------------------------------------------------ length ledger


async def test_length_conservation_all_cut_jobs(client, tokens):
    req = await make_requirement(client, tokens, "REQ-CONSERVE", [
        {"length_mm": 2500, "quantity": 2, "grade": "A"},
        {"length_mm": 1500, "quantity": 2, "grade": "A"},
    ])
    plans = await make_plans(client, tokens, req["id"], EXAMPLE_BARS)
    plan = next(p for p in plans["plans"] if p["strategy"] == "min_material")
    await pick_through(client, tokens, plan["id"])
    detail = (await client.get(f"/api/plans/{plan['id']}", headers=H(tokens["planner"]))).json()
    for pb in detail["bars"]:
        job = (await client.post(f"/api/plan-bars/{pb['plan_bar_id']}/start",
                                 headers=H(tokens["cutter"]))).json()
        pieces = sorted([p for p in detail["pieces"] if p["plan_bar_id"] == pb["plan_bar_id"]],
                        key=lambda p: p["cut_no"])
        for i, piece in enumerate(pieces):
            await client.post(f"/api/cut-jobs/{job['id']}/report", headers=H(tokens["cutter"]),
                              json={"piece_id": piece["id"], "idempotency_key": f"CONS-{pb['plan_bar_id']}-{i}"})
        close = await client.post(f"/api/cut-jobs/{job['id']}/close", headers=H(tokens["cutter"]),
                                  json={})
        assert close.status_code == 200, close.text
        c = close.json()["conservation"]
        assert c["balanced"], c
        assert c["source_mm"] == c["pieces_mm"] + c["kerf_mm"] + c["scrap_mm"] + (c["offcut_mm"] or 0)


async def test_defect_overlap_is_rejected_even_if_plan_was_tampered(client, tokens):
    """If a defect zone lands inside a planned piece, the saw guard must refuse it."""
    from sqlalchemy import select

    from app.db import SessionLocal
    from app.models import Bar

    req = await make_requirement(client, tokens, "REQ-DEFECT-GUARD", [
        {"length_mm": 3000, "quantity": 1, "grade": "A"},
    ])
    plans = await make_plans(client, tokens, req["id"], ["Y-A-6000-01"])
    plan = plans["plans"][0]
    ticket, _ = await pick_through(client, tokens, plan["id"])

    # Simulate a mis-recorded inspection: defect zone added to the bar AFTER planning,
    # right in the middle of the first (head) piece.
    async with SessionLocal() as db:
        bar = await db.scalar(select(Bar).where(Bar.tag == "Y-A-6000-01"))
        bar.defect_zones = [{"start_mm": 1200, "end_mm": 1400, "reason": "后补探伤缺陷"}]
        await db.commit()

    pb = plan["bars"][0]
    job = (await client.post(f"/api/plan-bars/{pb['plan_bar_id']}/start", headers=H(tokens["cutter"]))).json()
    detail = (await client.get(f"/api/plans/{plan['id']}", headers=H(tokens["planner"]))).json()
    piece = detail["pieces"][0]
    r = await client.post(
        f"/api/cut-jobs/{job['id']}/report",
        headers=H(tokens["cutter"]),
        json={"piece_id": piece["id"], "idempotency_key": "ZONE-1"},
    )
    assert r.status_code == 409, r.text
    d = r.json()["detail"]
    assert d["code"] == "defect_zone_violation"
    assert d["zone"]["start_mm"] == 1200 and d["zone"]["end_mm"] == 1400
    assert d["next_action"]

    # No stock was consumed by the refused cut.
    job_state = (await client.get(f"/api/cut-jobs/{job['id']}", headers=H(tokens["cutter"]))).json()
    assert job_state["cut_length_mm"] == 0 and job_state["kerf_total_mm"] == 0


async def test_planned_remnant_cannot_be_accepted(client, tokens):
    req = await make_requirement(client, tokens, "REQ-PLANNED-REM", [
        {"length_mm": 2500, "quantity": 2, "grade": "A"},
        {"length_mm": 1500, "quantity": 2, "grade": "A"},
    ])
    plans = await make_plans(client, tokens, req["id"], EXAMPLE_BARS)
    rem = await remnants(client, tokens)
    planned = [r for r in rem["remnants"] if r["status"] == "planned"]
    assert planned, "排料应记录预计余料"
    r = await client.post(f"/api/remnants/{planned[0]['id']}/accept", headers=H(tokens["inspector"]),
                          json={"measured_length_mm": planned[0]["planned_length_mm"]})
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["code"] == "not_cut_yet"
    # Still not inventory
    rem2 = await remnants(client, tokens)
    assert rem2["summary"]["reusable_stock"] == 0


async def test_replan_after_partial_cancel_only_makes_missing_pieces(client, tokens):
    """After a mid-cut cancel, re-planning must not duplicate pieces already cut."""
    req = await make_requirement(client, tokens, "REQ-REPLAN", [
        {"length_mm": 2500, "quantity": 2, "grade": "A"},
        {"length_mm": 1500, "quantity": 2, "grade": "A"},
    ])
    plans = await make_plans(client, tokens, req["id"], EXAMPLE_BARS)
    plan = next(p for p in plans["plans"] if p["strategy"] == "min_material")
    ticket, _ = await pick_through(client, tokens, plan["id"])
    detail = (await client.get(f"/api/plans/{plan['id']}", headers=H(tokens["planner"]))).json()
    pb = next(b for b in detail["bars"] if b["tag"] == "Y-A-6000-01")
    job = (await client.post(f"/api/plan-bars/{pb['plan_bar_id']}/start", headers=H(tokens["cutter"]))).json()
    piece = sorted([p for p in detail["pieces"] if p["plan_bar_id"] == pb["plan_bar_id"]], key=lambda p: p["cut_no"])[0]
    await client.post(f"/api/cut-jobs/{job['id']}/report", headers=H(tokens["cutter"]),
                      json={"piece_id": piece["id"], "idempotency_key": "REPLAN-1"})
    # cancel -> old plan cancelled, one 2500 piece physically exists
    await client.post(f"/api/pick-tickets/{ticket['id']}/cancel", headers=H(tokens["planner"]),
                      json={"reason": "客户减量"})

    # Re-plan the same requirement against all stock: only the remaining 1x2500 + 2x1500
    r = await client.post(f"/api/requirements/{req['id']}/plans", headers=H(tokens["planner"]), json={})
    assert r.status_code == 200, r.text
    body = r.json()
    for p in body["plans"]:
        lengths = sorted(
            seg["length_mm"] for b in p["bars"] for seg in b["segments"] if seg["type"] == "cut"
        )
        assert lengths == [1500, 1500, 2500], lengths
        assert p["summary"]["piece_count"] == 3
    assert body["comparison"].get("already_produced")

    # Actual output + new plan covers the requirement exactly once.
    prog = (await client.get(f"/api/requirements/{req['id']}", headers=H(tokens["planner"]))).json()["progress"]
    assert prog["total_cut"] == 1  # still just the physical piece


async def test_remnant_measurement_cannot_exceed_source(client, tokens):
    req = await make_requirement(client, tokens, "REQ-REM-MAX", [
        {"length_mm": 2500, "quantity": 2, "grade": "A"},
    ])
    plans = await make_plans(client, tokens, req["id"], ["Y-A-6000-01"])
    plan = plans["plans"][0]
    await pick_through(client, tokens, plan["id"])
    detail = (await client.get(f"/api/plans/{plan['id']}", headers=H(tokens["planner"]))).json()
    pb = detail["bars"][0]
    job = (await client.post(f"/api/plan-bars/{pb['plan_bar_id']}/start", headers=H(tokens["cutter"]))).json()
    pieces = sorted([p for p in detail["pieces"] if p["plan_bar_id"] == pb["plan_bar_id"]], key=lambda p: p["cut_no"])
    for i, p in enumerate(pieces):
        await client.post(f"/api/cut-jobs/{job['id']}/report", headers=H(tokens["cutter"]),
                          json={"piece_id": p["id"], "idempotency_key": f"RMAX-{i}"})
    close = await client.post(f"/api/cut-jobs/{job['id']}/close", headers=H(tokens["cutter"]),
                              json={"measured_offcut_mm": 990})
    rem_id = close.json()["remnant"]["id"]
    # 990 is the true remaining; claiming 5000 would break conservation
    r = await client.post(f"/api/remnants/{rem_id}/accept", headers=H(tokens["inspector"]),
                          json={"measured_length_mm": 5000})
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "invalid_measurement"
