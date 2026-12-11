"""Composition for the storage-free Dayboard command application service."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.run_result_projection import project_run_failure
from app.db.run_unit_of_work import SqlAlchemyRunUnitOfWork
from app.domain.execution import RunExecutionFailure
from app.services.clarifications import ClarificationService
from app.services.command_submission_service import CommandSubmissionService
from app.services.commands import CommandService
from app.services.run_execution_coordinator import RunExecutionCoordinator


def build_command_service(session: AsyncSession) -> CommandService:
    unit_of_work = SqlAlchemyRunUnitOfWork(session)
    submissions = CommandSubmissionService(unit_of_work)

    def project_failure(exc: Exception) -> RunExecutionFailure:
        return project_run_failure(exc, presentation_parts=[])

    return CommandService(
        submissions=submissions,
        clarifications=ClarificationService(submissions.conversations),
        execution=RunExecutionCoordinator(unit_of_work),
        failure_projector=project_failure,
    )
