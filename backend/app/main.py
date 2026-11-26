from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .config import settings
from .db import init_models
from .routers import api
from .seed import seed_if_empty

STATIC_DIR = Path(os.getenv("CUTPLAN_STATIC_DIR", Path(__file__).resolve().parents[2] / "frontend" / "dist"))


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_models()
    if os.getenv("CUTPLAN_AUTO_SEED", "1") == "1":
        await seed_if_empty()
    yield


app = FastAPI(title=settings.app_name, version="1.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.cors_origins.split(",")] if settings.cors_origins else ["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api.router)


@app.get("/api/health")
async def health():
    return {"status": "ok", "app": settings.app_name, "kerf_mm": settings.kerf_mm,
            "remnant_min_mm": settings.remnant_min_mm}


@app.get("/api/meta")
async def meta():
    from .models import GRADES

    return {
        "kerf_mm": settings.kerf_mm,
        "remnant_min_mm": settings.remnant_min_mm,
        "reuse_extra_allowance_mm": settings.reuse_extra_allowance_mm,
        "grades": list(GRADES),
        "strategies": [
            {"key": "min_material", "label": "少领料优先",
             "desc": "减少本次领出的原材总长度；可能只留下不可回用的小段"},
            {"key": "remnant_focus", "label": "余料回用优先",
             "desc": "多领一部分长料，把余料集中到单根长料尾部以取得回用资格"},
        ],
        "roles": {
            "planner": "项目负责人/工艺员：需求录入、排料比较、方案批准、项目签收",
            "picker": "领料员：扫码领料、确认锁定物理原材、退单",
            "cutter": "锯切员：开切、分刀报工、结束并登记余料",
            "inspector": "余料验收员：实测余料并决定是否取得可回用编号",
        },
    }


if STATIC_DIR.exists():
    app.mount("/assets", StaticFiles(directory=STATIC_DIR / "assets"), name="assets")

    @app.get("/{full_path:path}")
    async def spa(full_path: str):
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="接口不存在")
        candidate = STATIC_DIR / full_path
        if full_path and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(STATIC_DIR / "index.html")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:app", host="0.0.0.0", port=8000, reload=bool(os.getenv("CUTPLAN_RELOAD")))
