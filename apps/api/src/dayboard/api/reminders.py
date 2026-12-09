from __future__ import annotations

from uuid import UUID

from dayboard.domain.identity import UserContext
from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from dayboard.api.auth import get_user_context
from dayboard.api.errors import ApiProblem
from dayboard.composition.reminders import build_reminder_service
from dayboard.db.session import SessionLocal, get_session
from dayboard.domain.reminders import ReminderDelivery, ReminderInboxItem

router = APIRouter()


@router.get("/api/reminders", response_model=list[ReminderInboxItem])
async def list_reminders(
    session: AsyncSession = Depends(get_session),
    user_context: UserContext = Depends(get_user_context),
) -> list[ReminderInboxItem]:
    return await build_reminder_service(session).list_inbox(user_context)


@router.post("/api/reminders/{delivery_id}/read", response_model=ReminderDelivery)
async def mark_reminder_read(
    delivery_id: UUID,
    user_context: UserContext = Depends(get_user_context),
) -> ReminderDelivery:
    async with SessionLocal.begin() as session:
        reminder, changed = await build_reminder_service(session).mark_read(user_context, delivery_id)
        if reminder is None:
            raise ApiProblem(status_code=404, code="REMINDER_NOT_FOUND", message="Reminder not found")
        if not changed:
            raise ApiProblem(
                status_code=409,
                code="REMINDER_STATE_CONFLICT",
                message="Only delivered reminders can be marked read",
            )
    return reminder


@router.post("/api/reminders/{delivery_id}/retry", response_model=ReminderDelivery)
async def retry_failed_reminder(
    delivery_id: UUID,
    user_context: UserContext = Depends(get_user_context),
) -> ReminderDelivery:
    async with SessionLocal.begin() as session:
        reminder, changed = await build_reminder_service(session).retry_failed(
            user_context, delivery_id
        )
        if reminder is None:
            raise ApiProblem(status_code=404, code="REMINDER_NOT_FOUND", message="Reminder not found")
        if not changed:
            raise ApiProblem(
                status_code=409,
                code="REMINDER_STATE_CONFLICT",
                message="Reminder cannot be retried in its current state",
            )
    return reminder
