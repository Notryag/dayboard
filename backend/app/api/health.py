from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status

from app.dependencies.common import DatabasePingDep
from app.dependencies.resources import get_command_dispatcher
from app.integrations.redis_command_dispatcher import RedisCommandDispatcher
from app.services.health_service import check_health

router = APIRouter()


@router.get("/health")
async def health(
    ping_database: DatabasePingDep,
    dispatcher: RedisCommandDispatcher = Depends(get_command_dispatcher),
) -> dict[str, str]:
    infrastructure = await check_health(ping_database, dispatcher.health)
    if not all(infrastructure.values()):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"status": "degraded", **infrastructure},
        )
    return {
        "status": "ok",
        "database": "ok",
        "redis": "ok",
        "worker": "ok",
    }
