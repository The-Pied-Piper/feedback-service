"""What a visitor can send us: four kinds, each with its own fields and its own rules.

Each kind is a frozen value that checks itself with `problems()`. The application treats them
all alike and never asks which kind it holds. Identity and time are not here: the application
stamps them (`ReceivedFeedback`).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from app.domain.problem import Problem
from app.domain.spam import spam_reason

MESSAGE_MAX = 4000
EMAIL_MAX = 254
PAGE_ADDRESS_MAX = 500
BENEFIT_MAX = 500
ORGANISATION_MAX = 200
WHERE_IT_APPEARS_MAX = 500

_EMAIL = re.compile(
    r"[^@\s\x00-\x1f\x7f-\x9f]+@[^@\s.\x00-\x1f\x7f-\x9f]+(\.[^@\s.\x00-\x1f\x7f-\x9f]+)+"
)

# Line breaks and tabs are ordinary text; every other control character is refused.
_ALLOWED_CONTROL = frozenset("\n\r\t")


def _clean(value: str | None) -> str | None:
    """Trim the ends; an empty optional field is no field."""
    if value is None:
        return None
    return value.strip() or None


def _has_forbidden_character(text: str) -> bool:
    """NUL and other control characters, and lone surrogates the database cannot store."""
    return any(
        unicodedata.category(character) in ("Cc", "Cs") and character not in _ALLOWED_CONTROL
        for character in text
    )


def _text_problems(
    field: str, label: str, value: str | None, *, maximum: int, required: bool = False
) -> list[Problem]:
    """Presence, length and characters of one text field."""
    if value is None:
        return [Problem(field, f"Please fill in {label}.")] if required else []
    if len(value) > maximum:
        return [Problem(field, f"Please keep {label} under {maximum} characters.", value)]
    if _has_forbidden_character(value):
        return [Problem(field, f"Please remove the special characters from {label}.", value)]
    return []


def _free_text_problems(
    field: str, label: str, value: str | None, *, maximum: int, required: bool = False
) -> list[Problem]:
    """A text field that is also checked for spam."""
    found = _text_problems(field, label, value, maximum=maximum, required=required)
    if found or value is None:
        return found
    reason = spam_reason(value)
    return [Problem(field, reason, value)] if reason else []


# Fields whose text is private even when it was refused: no `Problem` carries it, and adapters
# that see a refusal before the domain does (a schema check) must not log it either.
PRIVATE_FIELDS = frozenset({"email"})


def _email_problems(value: str | None, *, required: bool) -> list[Problem]:
    found = _text_problems(
        "email", "your email address", value, maximum=EMAIL_MAX, required=required
    )
    if found or value is None:
        return [Problem(problem.field, problem.reason) for problem in found]
    # One line, no whitespace or control characters; a local part, one "@", a dotted domain.
    if not _EMAIL.fullmatch(value):
        return [Problem("email", "Please check your email address.")]
    return []


@dataclass(frozen=True, kw_only=True)
class Feedback:
    """What every kind carries: the message, and an email address to answer on."""

    message: str
    email: str | None = None

    def __post_init__(self) -> None:
        # A frozen value tidies itself once, at birth: trimmed text, lowercased email.
        object.__setattr__(self, "message", (self.message or "").strip())
        email = _clean(self.email)
        object.__setattr__(self, "email", email.lower() if email else None)

    def problems(self) -> list[Problem]:
        return [
            *_free_text_problems(
                "message", "your message", self.message or None, maximum=MESSAGE_MAX, required=True
            ),
            *_email_problems(self.email, required=False),
        ]


@dataclass(frozen=True, kw_only=True)
class BugReport(Feedback):
    """Something is wrong; the page it happened on is optional."""

    page_address: str | None = None

    def __post_init__(self) -> None:
        super().__post_init__()
        object.__setattr__(self, "page_address", _clean(self.page_address))

    def problems(self) -> list[Problem]:
        return [
            *super().problems(),
            *_text_problems(
                "page_address", "the page address", self.page_address, maximum=PAGE_ADDRESS_MAX
            ),
        ]


@dataclass(frozen=True, kw_only=True)
class ImprovementRequest(Feedback):
    """A suggestion; what it would improve is optional."""

    benefit: str | None = None

    def __post_init__(self) -> None:
        super().__post_init__()
        object.__setattr__(self, "benefit", _clean(self.benefit))

    def problems(self) -> list[Problem]:
        return [
            *super().problems(),
            *_free_text_problems("benefit", "the benefit", self.benefit, maximum=BENEFIT_MAX),
        ]


@dataclass(frozen=True, kw_only=True)
class ContentRequest(Feedback):
    """A request to use or share our content: we need an email address to answer it."""

    organisation: str | None = None
    where_it_appears: str | None = None

    def __post_init__(self) -> None:
        super().__post_init__()
        object.__setattr__(self, "organisation", _clean(self.organisation))
        object.__setattr__(self, "where_it_appears", _clean(self.where_it_appears))

    def problems(self) -> list[Problem]:
        found = super().problems()
        if self.email is None:
            found.append(Problem("email", "Please give an email address so we can reply."))
        return [
            *found,
            *_free_text_problems(
                "organisation", "the organisation", self.organisation, maximum=ORGANISATION_MAX
            ),
            *_free_text_problems(
                "where_it_appears",
                "where it will appear",
                self.where_it_appears,
                maximum=WHERE_IT_APPEARS_MAX,
            ),
        ]


@dataclass(frozen=True, kw_only=True)
class GeneralMessage(Feedback):
    """Anything else: only the message and an optional email."""


@dataclass(frozen=True)
class DataRemovalRequest:
    """A request to delete every message sent from one email address. It is never kept."""

    email: str

    def __post_init__(self) -> None:
        # The same tidying a message's email gets, so the two compare equal.
        email = _clean(self.email)
        object.__setattr__(self, "email", email.lower() if email else "")

    def problems(self) -> list[Problem]:
        return _email_problems(self.email or None, required=True)


@dataclass(frozen=True)
class ReceivedFeedback:
    """A message with the identity and time the application gave it when it arrived."""

    id: UUID
    received_at: datetime
    feedback: Feedback
