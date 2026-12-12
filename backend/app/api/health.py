"""Liveness and readiness probes (outside ``/api``; no data, no details in failures)."""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api.deps import ServicesDep
from app.api.v1.schemas import HealthOut, ReadinessOut
from app.core.logging import get_logger
from app.domains.agents import registry as agent_registry
from app.domains.identity import rbac_sync

log = get_logger("kbt.health")
router = APIRouter(tags=["health"])


@router.get("/healthz", response_model=HealthOut)
async def healthz() -> HealthOut:
    return HealthOut(status="ok")


@router.get("/readyz", response_model=ReadinessOut, responses={503: {"model": ReadinessOut}})
async def readyz(services: ServicesDep) -> JSONResponse:
    checks = {"database": False, "redis": False, "rbac_mirror": False, "agent_registry": False}
    try:
        async with services.database.session() as session:
            await session.execute(text("SELECT 1"))
            checks["database"] = True
            checks["rbac_mirror"] = await rbac_sync.in_sync(session)
            # The worker refuses runs whose definition differs from the code; so does readiness.
            checks["agent_registry"] = await agent_registry.in_sync(session)
    except Exception as exc:  # noqa: BLE001 - a probe reports, it does not raise
        log.warning("readiness_database_failed", error_type=type(exc).__name__)
    try:
        checks["redis"] = bool(await services.redis.ping())
    except Exception as exc:  # noqa: BLE001
        log.warning("readiness_redis_failed", error_type=type(exc).__name__)
    ready = all(checks.values())
    body = ReadinessOut(status="ready" if ready else "not_ready", checks=checks)
    return JSONResponse(status_code=200 if ready else 503, content=body.model_dump())
