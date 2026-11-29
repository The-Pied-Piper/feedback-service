"""Errors raised by the domain and application layers.

They carry no transport knowledge: the inbound adapter translates them into responses.
"""

from __future__ import annotations

from app.domain.problem import Problem


class DomainError(Exception):
    """Base class for all business-rule violations."""


class NotFoundError(DomainError):
    pass


class ConflictError(DomainError):
    pass


class ValidationError(DomainError):
    pass


class InvalidScheduleError(ValidationError):
    """A schedule that is out of bounds or never fires."""


class InvalidFeedbackError(ValidationError):
    """A message that breaks a rule; `problems` say which field and why, in plain words."""

    def __init__(self, problems: list[Problem]) -> None:
        self.problems = tuple(problems)
        super().__init__(" ".join(problem.reason for problem in problems))


class TooManyMessagesError(DomainError):
    """The service already took as many messages as it allows in the last hour."""


class StoreUnavailableError(DomainError):
    """The message could not be kept or counted. Carries no driver text: it may hold the message."""
