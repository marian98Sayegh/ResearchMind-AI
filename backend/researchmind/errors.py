class ControllerError(Exception):
    """Base class for refusals raised by the controller layer."""


class Unauthorized(ControllerError):
    """Not the owner, not in the approved plan, not allowed for the role, or references outside the project."""


class ResearchDisabled(ControllerError):
    """This server was started with research execution switched off (the public demo). Raised by the Controller itself, so no caller can bypass it."""


class InvalidTask(ControllerError):
    """Malformed, duplicate, cyclic, expired or mismatched task or help request."""


class InvalidState(ControllerError):
    """Operation not valid for the current project/run/task state."""


class StoppingCriteriaMet(InvalidState):
    """The approved plan's target is reached and nothing is unfinished: another run would repeat work. Approve a plan version with a higher target to continue."""


class RunBlocked(InvalidState):
    """Work remains, but no paper can be admitted now (daily cap reached, or every target slot is held). A run would change nothing."""


class BudgetExceeded(ControllerError):
    """Reservation or estimate would exceed the approved ceiling; nothing was reserved."""


class StaleLease(ControllerError):
    """The caller no longer holds the run lease (expired or taken over); its write was refused."""


class ReportValidationError(ControllerError):
    """Report citations are not backed by the current PASS verification; problems = [{claim_id, kind, ...}]."""

    def __init__(self, problems):
        self.problems = problems
        super().__init__("; ".join(f"{p['kind']}:{p['claim_id']}" for p in problems))


class IdempotencyConflict(ControllerError):
    """The same idempotency key was already used for a different request body."""


class RoutingRefused(InvalidState):
    """Model routing cannot be used as configured; nothing was started and no provider was called."""


class RoutingNotApproved(RoutingRefused):
    """Paid routing lacks an approval that matches the active plan version and budget."""


class ProviderKeyMissing(RoutingRefused):
    """A paid provider is assigned but no API key is stored on the backend."""
