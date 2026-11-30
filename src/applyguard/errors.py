class ApplyGuardError(Exception):
    """Base application error."""


class GuardrailBlocked(ApplyGuardError):
    """Raised when an enforceable safety policy blocks an action."""


class NotFound(ApplyGuardError):
    """Raised when a durable record does not exist."""


class InvalidInput(ApplyGuardError):
    """Raised for malformed or hostile external input."""


class ExternalServiceError(ApplyGuardError):
    """Raised when an external site fails without exposing internals."""


class Conflict(ApplyGuardError):
    """Raised when a state transition loses a concurrency race."""
