#!/usr/bin/env python3
"""复现设计改制 P1/P2 算例（基于种子演示需求 REQ-CHG-DEMO，需后端在 8000 端口运行）。

P1=3100mm@X、P2=2600mm@Y（同材无孔坯件），另有 4000mm 原材；客户允许互换。
新 X 需 2500、新 Y 需 3000。每次裁短扣 5mm 锯缝。
"""
import sys

import httpx

B = "http://127.0.0.1:8000/api"


def login(u, p):
    return httpx.post(f"{B}/auth/login", json={"username": u, "password": p}).json()["token"]


pl = login("planner", "planner123")
H = {"Authorization": f"Bearer {pl}"}

reqs = httpx.get(f"{B}/requirements", headers=H).json()["requirements"]
req = next((r for r in reqs if r["code"] == "REQ-CHG-DEMO"), None)
if req is None:
    print("未找到种子演示需求 REQ-CHG-DEMO；请先 ./scripts/reset_db.sh 并重启后端。")
    sys.exit(2)

r = httpx.post(
    f"{B}/change-orders", headers=H,
    json={
        "requirement_id": req["id"], "title": "P1/P2 改制算例（脚本复现）",
        "lines": [
            {"old_position": "X", "old_length_mm": 3100, "new_length_mm": 2500, "customer_confirmed": True},
            {"old_position": "Y", "old_length_mm": 2600, "new_length_mm": 3000, "customer_confirmed": True},
        ],
        "swap_allowed": True, "customer_confirmed": True, "customer_reference": "客户函-REPRO",
    },
)
r.raise_for_status()
order = r.json()
pv = httpx.post(f"{B}/change-orders/{order['id']}/preview", headers=H).json()

for key in ("keep", "rematch"):
    s = pv["strategies"][key]
    print(f"\n== {s['label']}（feasible={s['feasible']}）")
    sm = s["summary"]
    print(f"  可改制 {sm['rework_count']} · 需补做 {sm['remake_count']} · 转余件 {sm['surplus_count']} "
          f"· 不可处理 {sm['blocked_count']} · 锯缝合计 {sm['total_kerf_mm']}mm")
    print("  新占原材:", [b["tag"] for b in sm["new_raw_bars"]] or "无")
    for a in s["actions"]:
        piece = a["piece"]["code"] if a.get("piece") else "补做新件"
        print(f"   - {a['action']:7s} {piece:12s} {a.get('source_position') or '—'}→{a.get('target_position') or '余件'} "
              f"{a.get('from_length_mm') or '—'}→{a['target_length_mm']} "
              f"裁短{a.get('trim_mm', 0)}/锯缝{a.get('kerf_mm', 0)}/余段{a.get('offcut_mm', 0)}mm")

print("\n客户承诺（rematch）:")
for p in pv["customer_promise"]["rematch"]["positions"]:
    print("  件位", p["position"], "新尺寸", p["new_length_mm"], "处置", p["handling"])

# 批准重匹配并执行，核验台账与标识
ap = httpx.post(f"{B}/change-orders/{order['id']}/approve", headers=H, json={"strategy": "rematch"})
ap.raise_for_status()
cu = login("cutter", "cutter123")
hc = {"Authorization": f"Bearer {cu}"}
for a in ap.json()["actions"]:
    if a["action"] != "rework":
        continue
    d = httpx.post(f"{B}/change-actions/{a['id']}/modify", headers=hc,
                   json={"idempotency_key": f"REPRO-{a['id']}"}).json()
    print(f"\n裁短 {a['target_position']}: {d['job']} 新标 {d['new_tag_code']}")

chk = httpx.get(f"{B}/change-orders/{order['id']}/delivery-check", headers=H).json()
print("\n交付核验：缺件", chk["missing_positions"] or "无", "| 占用原材", chk["occupied_raw_bars"] or "无")
for row in chk["positions"]:
    print(f"  {row['position']}: 真实长度 {row['actual_length_mm']}mm 相符={row['length_matches']} 标识={row['active_tag_code']}")
print("\nREPRO OK")
