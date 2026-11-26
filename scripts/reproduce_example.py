#!/usr/bin/env python3
"""Reproduce the brief's worked example through the live API."""
import json
import secrets
import sys

import httpx

B = "http://127.0.0.1:8000/api"


def login(u, p):
    return httpx.post(f"{B}/auth/login", json={"username": u, "password": p}).json()["token"]


pl = login("planner", "planner123")
H = {"Authorization": f"Bearer {pl}"}

EXAMPLE = ["Y-A-6000-01", "Y-A-6000-02", "Y-A-4000-01"]
inv = httpx.get(f"{B}/inventory/bars", headers=H).json()
status = {b["tag"]: b["status"] for b in inv["bars"]}
bad = [t for t in EXAMPLE if status.get(t) != "available"]
if bad:
    print("例题所需的原材当前不是「在库整材」：", ", ".join(f"{t}({status.get(t)})" for t in bad))
    print("请先执行 ./scripts/reset_db.sh 并重启后端，再运行本脚本。")
    sys.exit(2)

r = httpx.post(
    f"{B}/requirements",
    headers=H,
    json={
        "project": "例题复现",
        "code": f"REQ-EXAMPLE-{secrets.token_hex(2).upper()}",
        "material": "Q235方钢",
        "lines": [
            {"length_mm": 2500, "quantity": 2, "grade": "A"},
            {"length_mm": 1500, "quantity": 2, "grade": "A"},
        ],
    },
)
print("create req:", r.status_code)
if r.status_code != 200:
    print(r.text)
    sys.exit(1)
rid = r.json()["id"]
r = httpx.post(
    f"{B}/requirements/{rid}/plans",
    headers=H,
    json={"bar_tags": EXAMPLE},
)
print("generate:", r.status_code)
if r.status_code != 200:
    print(r.text)
    sys.exit(1)
d = r.json()
for p in d["plans"]:
    s = p["summary"]
    print(f"\n== {p['strategy_label']} ({p['strategy']}) picked={s['picked_total_mm']} reusable={s['reusable_remnant_total_mm']}")
    for b in p["bars"]:
        print(f"  原材 {b['tag']} ({b['length_mm']}mm)")
        for seg in b["segments"]:
            if seg["type"] == "cut":
                print(f"    第{seg['cut_no']}刀: {seg['start_mm']}-{seg['end_mm']} 成品 {seg['length_mm']}mm + 锯缝 {seg['kerf_mm']}mm")
            elif seg["type"] == "offcut":
                print(f"    余料: {seg['start_mm']}-{seg['end_mm']} {seg['length_mm']}mm 达门槛={seg['eligible_if_measured']}")
    print("  未领整材:", [u["tag"] + f"({u['length_mm']}mm)" for u in s["untouched_bars"]])
print("\n代价说明:")
for line in d["comparison"]["explanation"]:
    print(" -", line)
