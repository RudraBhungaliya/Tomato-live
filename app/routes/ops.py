"""Probes and metrics. Keep /metrics off the public load balancer."""

import asyncio

from fastapi import APIRouter, Response
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import text

from app.db import read_session
from app.redis_client import get_redis
from app.sse import hub

router = APIRouter(tags=["ops"])


@router.get("/")
async def index() -> dict:
    return {
        "service": "Tomato Live",
        "description": "Food ordering with live dispatch and tracking",
        "status": "ok",
        "links": {"docs": "/docs", "ready": "/health/ready", "metrics": "/metrics"},
    }


@router.get("/health/live")
async def live() -> dict:
    return {"status": "ok"}


async def _postgres() -> None:
    async with read_session() as session:
        await session.execute(text("SELECT 1"))


async def _redis() -> None:
    await get_redis().ping()


async def _status(check) -> str:
    try:
        await asyncio.wait_for(check(), timeout=3)
        return "ok"
    except Exception as exc:
        return f"unavailable ({type(exc).__name__})"


@router.get("/health/ready")
async def ready() -> JSONResponse:
    postgres, redis = await asyncio.gather(_status(_postgres), _status(_redis))
    checks = {"postgres": postgres, "redis": redis}
    ok = all(v == "ok" for v in checks.values()) and not hub.draining
    state = "draining" if hub.draining else "ok" if ok else "unavailable"
    return JSONResponse({"status": state, "checks": checks}, 200 if ok else 503)


@router.get("/metrics", include_in_schema=False)
async def metrics() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
