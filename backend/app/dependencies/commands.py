"""Compose the command service with one shared Run transaction."""

from typing import Annotated
from uuid import UUID

from fastapi import Depends

from app.agent.run_result_projection import project_run_failure
from app.dependencies.conversation_and_runs import build_run_coordinator
from app.dependencies.session import SessionDep
from app.domain.identity import UserContext
from app.services.clarification_service import ClarificationService
from app.services.command_service import CommandService


def build_command_service(session: SessionDep) -> CommandService:
    execution = build_run_coordinator(session)

    async def on_enqueue_failure(context: UserContext, run_id: UUID, exc: Exception) -> None:
        await execution.fail(context, run_id, project_run_failure(exc))

    return CommandService(
        unit_of_work=execution.unit_of_work,
        conversations=execution.conversations,
        runs=execution.runs,
        clarifications=ClarificationService(execution.conversations),
        on_enqueue_failure=on_enqueue_failure,
    )


CommandDep = Annotated[CommandService, Depends(build_command_service)]
