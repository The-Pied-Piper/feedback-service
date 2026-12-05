"""A reason a message was refused, in plain words the visitor can act on."""

from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field as dataclass_field


@dataclass(frozen=True)
class Problem:
    """What is wrong with one field. Knows nothing of how it is shown or sent."""

    field: str
    reason: str
    # The text that broke the rule. Never sent to the visitor; the HTTP adapter logs it for
    # refused requests. Left out of equality and repr so it cannot leak through either.
    rejected: str | None = dataclass_field(default=None, compare=False, repr=False)
