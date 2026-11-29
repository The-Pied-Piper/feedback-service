"""A reason a message was refused, in plain words the visitor can act on."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Problem:
    """What is wrong with one field. Knows nothing of how it is shown or sent."""

    field: str
    reason: str
