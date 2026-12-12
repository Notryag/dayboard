from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status

from app.dependencies.resources import check_infrastructure

router = APIRouter()


@router.get("/health")
async def health(
    infrastructure: dict[str, bool] = Depends(check_infrastructure),
) -> dict[str, str]:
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
