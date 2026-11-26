import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

os.environ.setdefault(
    "CUTPLAN_DATABASE_URL",
    "postgresql+asyncpg://ccdev:ccdev@127.0.0.1:5432/cutplan_test",
)
os.environ.setdefault("CUTPLAN_DB_NULLPOOL", "1")
os.environ.setdefault("CUTPLAN_AUTO_SEED", "0")

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from app.db import engine, init_models
from app.main import app
from app.seed import seed_if_empty


@pytest_asyncio.fixture(autouse=True)
async def clean_db():
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
    await init_models()
    await seed_if_empty()
    yield


@pytest_asyncio.fixture
async def client():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


@pytest_asyncio.fixture
async def tokens(client):
    async def login(u, p):
        r = await client.post("/api/auth/login", json={"username": u, "password": p})
        assert r.status_code == 200, r.text
        return r.json()["token"]

    return {
        "planner": await login("planner", "planner123"),
        "picker": await login("picker", "picker123"),
        "picker2": await login("picker2", "picker123"),
        "cutter": await login("cutter", "cutter123"),
        "inspector": await login("inspector", "inspector123"),
    }
