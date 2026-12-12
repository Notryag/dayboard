"""Composition root for the Dayboard Reminder service."""

from typing import Annotated

from fastapi import Depends

from app.dependencies.session import SessionDep
from app.repositories.reminder_repository import (
    ReminderDeliveryRepository,
    ReminderSourceRepository,
)
from app.services.reminder_service import ReminderService


def build_reminder_service(session: SessionDep) -> ReminderService:
    return ReminderService(
        ReminderDeliveryRepository(session),
        ReminderSourceRepository(session),
    )


ReminderDep = Annotated[ReminderService, Depends(build_reminder_service)]
