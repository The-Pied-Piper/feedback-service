"""One warning-level log record for every refused request, so probing of the form is noticed.

A refused request is invalid input, not user data so what was refused is
logged: the status, the problem type, the path, and for each refused field its name, the reason
and the rejected text cut to `MAX_INPUT` characters. A request that was accepted is never logged
here. The record is one JSON document inside the message, so a quote, a line break or any other
control character in the input is escaped and cannot start a line of its own or forge a record.
Email addresses are kept private: for those fields only the name and the reason are logged.
"""

from __future__ import annotations

import json
import logging

from app.domain.feedback import PRIVATE_FIELDS
from app.domain.problem import Problem

logger = logging.getLogger(__name__)

# The statuses that mean "this request was refused". Other errors (404, 409, 5xx) are not.
REFUSED_STATUSES = frozenset({400, 413, 415, 422, 429})
MAX_INPUT = 200
# Set in the ASGI scope by whoever logged the refusal first, so a request is logged once.
REFUSAL_LOGGED = "refusal_logged"


def cut(text: str) -> str:
    """At most `MAX_INPUT` characters."""
    return text[:MAX_INPUT]


def _entry(refused: Problem) -> dict[str, str]:
    entry = {"field": cut(refused.field), "reason": cut(refused.reason)}
    if refused.rejected is not None and refused.field not in PRIVATE_FIELDS:
        entry["input"] = cut(refused.rejected)
    return entry


def log_refusal(
    status: int,
    problem_type: str,
    path: str,
    refused: list[Problem] | None = None,
    detail: str | None = None,
) -> None:
    """Write the record. Does nothing for a status that is not a refusal."""
    if status not in REFUSED_STATUSES:
        return
    record: dict[str, object] = {"status": status, "type": problem_type, "path": cut(path)}
    if refused:
        record["violations"] = [_entry(item) for item in refused]
    if detail is not None:
        record["detail"] = cut(detail)
    # ensure_ascii escapes every control character, line separators and lone surrogates.
    logger.warning("Refused request %s", json.dumps(record, ensure_ascii=True))
