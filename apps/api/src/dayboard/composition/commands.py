"""Composition for the storage-free Dayboard command application service."""

from sqlalchemy.ext.asyncio import AsyncSession

from dayboard.domain.execution import RunExecutionFailure
from dayboard.agent.run_result_projection import project_run_failure
from dayboard.app.clarifications import ClarificationService
from dayboard.app.commands import CommandService
from dayboard.app.command_submission_service import CommandSubmissionService
from dayboard.app.run_execution_coordinator import RunExecutionCoordinator
from dayboard.db.run_unit_of_work import SqlAlchemyRunUnitOfWork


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
