from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from dayboard.api.dependencies import get_command_dispatcher
from dayboard.app.command_dispatcher import RedisCommandDispatcher
from dayboard.db.session import get_session

router = APIRouter()


@router.get("/health")
async def health(
    session: AsyncSession = Depends(get_session),
    dispatcher: RedisCommandDispatcher = Depends(get_command_dispatcher),
) -> dict[str, str]:
    await session.execute(text("select 1"))
    infrastructure = await dispatcher.health()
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
