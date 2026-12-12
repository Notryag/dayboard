"""Compose the product HTTP routers."""

from fastapi import APIRouter

from app.api import (
    account_recovery,
    auth,
    calendar,
    commands,
    conversations,
    health,
    reminders,
    runs,
    tasks,
    voice,
)

router = APIRouter()

router.include_router(auth.router)
router.include_router(account_recovery.router)
router.include_router(health.router)
router.include_router(reminders.router)
router.include_router(calendar.router)
router.include_router(tasks.router)
router.include_router(conversations.router)
router.include_router(commands.router)
router.include_router(runs.router)
router.include_router(voice.router)
