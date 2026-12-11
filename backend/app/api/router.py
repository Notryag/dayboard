"""Compose the product HTTP routers."""

from fastapi import APIRouter

from app.api import (
    account_recovery,
    auth,
    commands,
    conversations,
    health,
    reminders,
    runs,
    scheduling,
    voice,
)

router = APIRouter()

router.include_router(auth.router)
router.include_router(account_recovery.router)
router.include_router(health.router)
router.include_router(reminders.router)
router.include_router(scheduling.router)
router.include_router(conversations.router)
router.include_router(commands.router)
router.include_router(runs.router)
router.include_router(voice.router)
