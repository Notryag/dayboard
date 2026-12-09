"""Composition root for the Dayboard Reminder service."""

from sqlalchemy.ext.asyncio import AsyncSession

from dayboard.app.reminders import ReminderService
from dayboard.db.reminder_repositories import ReminderDeliveryRepository, ReminderSourceRepository


def build_reminder_service(session: AsyncSession) -> ReminderService:
    return ReminderService(
        ReminderDeliveryRepository(session),
        ReminderSourceRepository(session),
    )
