from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends

from app.dependencies.auth import get_user_context
from app.dependencies.reminders import ReminderDep
from app.dependencies.session import commit_on_success
from app.domain.identity import UserContext
from app.domain.reminders import ReminderDelivery, ReminderInboxItem

router = APIRouter()


@router.get("/api/reminders", response_model=list[ReminderInboxItem])
async def list_reminders(
    service: ReminderDep,
    user_context: UserContext = Depends(get_user_context),
) -> list[ReminderInboxItem]:
    return await service.list_inbox(user_context)


@router.post(
    "/api/reminders/{delivery_id}/read",
    response_model=ReminderDelivery,
    dependencies=[commit_on_success],
)
async def mark_reminder_read(
    delivery_id: UUID,
    service: ReminderDep,
    user_context: UserContext = Depends(get_user_context),
) -> ReminderDelivery:
    return await service.mark_read(user_context, delivery_id)


@router.post(
    "/api/reminders/{delivery_id}/retry",
    response_model=ReminderDelivery,
    dependencies=[commit_on_success],
)
async def retry_failed_reminder(
    delivery_id: UUID,
    service: ReminderDep,
    user_context: UserContext = Depends(get_user_context),
) -> ReminderDelivery:
    return await service.retry_failed(user_context, delivery_id)
