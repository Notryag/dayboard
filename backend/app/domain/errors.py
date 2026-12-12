"""Product-neutral application errors."""


class IdentifierAlreadyRegisteredError(RuntimeError):
    """Raised when a username or email cannot be registered again."""


class ActiveThreadRunError(RuntimeError):
    """Raised when a conversation already has an active Run."""


class RunNotFoundError(LookupError):
    """Raised when a Run is outside the caller's trusted scope or missing."""


class ConversationNotFoundError(LookupError):
    """Raised when a conversation is outside the caller's trusted scope or missing."""


class ConversationArchivedError(RuntimeError):
    """Raised when a write targets an archived conversation."""


class IdempotencyConflictError(ValueError):
    """Raised when an idempotency key is reused for a different request."""


class IdempotencyTargetNotFoundError(RuntimeError):
    """Raised when a persisted idempotency claim references a missing target."""


class InteractionConflictError(RuntimeError):
    """Raised when a resumable interaction is missing, expired, or changed."""


class ScheduleItemConflictError(RuntimeError):
    """Raised when a calendar entry or task cannot make the requested transition."""
