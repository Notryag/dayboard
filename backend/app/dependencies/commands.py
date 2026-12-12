"""Composition for the storage-free Dayboard command application service."""

from app.agent.run_result_projection import project_run_failure
from app.db.run_unit_of_work import SqlAlchemyRunUnitOfWork
from app.dependencies.conversation_and_runs import build_run_coordinator
from app.dependencies.session import SessionDep
from app.domain.execution import RunExecutionFailure
from app.services.clarification_service import ClarificationService
from app.services.command_submission_service import CommandSubmissionService
from app.services.command_service import CommandService
from app.services.idempotency_service import IdempotencyService
from app.services.run_execution_coordinator import RunExecutionCoordinator


def build_submission_service(execution: RunExecutionCoordinator) -> CommandSubmissionService:
    return CommandSubmissionService(
        unit_of_work=execution.unit_of_work,
        runs=execution.runs,
        conversations=execution.conversations,
        idempotency=IdempotencyService(execution.unit_of_work.idempotency),
    )


def build_command_service(session: SessionDep) -> CommandService:
    execution = build_run_coordinator(SqlAlchemyRunUnitOfWork(session))

    def project_failure(exc: Exception) -> RunExecutionFailure:
        return project_run_failure(exc, presentation_parts=[])

    return CommandService(
        submissions=build_submission_service(execution),
        clarifications=ClarificationService(execution.conversations),
        execution=execution,
        failure_projector=project_failure,
    )
