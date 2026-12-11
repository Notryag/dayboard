"""Composition root for the Dayboard Reminder service."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.services.reminders import ReminderService
from app.repositories.reminder_repositories import ReminderDeliveryRepository, ReminderSourceRepository


def build_reminder_service(session: AsyncSession) -> ReminderService:
    return ReminderService(
        ReminderDeliveryRepository(session),
        ReminderSourceRepository(session),
    )
