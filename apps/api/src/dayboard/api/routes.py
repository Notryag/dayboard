"""Compose the product HTTP routers."""

from fastapi import APIRouter

from dayboard.api import health, reminders, scheduling, conversations, commands, runs, voice

router = APIRouter()

router.include_router(health.router)
router.include_router(reminders.router)
router.include_router(scheduling.router)
router.include_router(conversations.router)
router.include_router(commands.router)
router.include_router(runs.router)
router.include_router(voice.router)
