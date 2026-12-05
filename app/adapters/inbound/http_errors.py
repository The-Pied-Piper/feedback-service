"""HTTP error responses: translates domain and application errors into problem+json (RFC 9457).

Errors carry no HTTP knowledge; this inbound adapter owns the status codes and bodies. The body is
``{"type", "title", "status", "detail"}`` plus, when fields were refused, ``violations`` naming
each field and the reason in plain words. What a visitor typed is never put in any of them.
`create_app` in `main.py` only registers it.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from connexion import AsyncApp
from connexion.exceptions import ProblemException
from connexion.lifecycle import ConnexionRequest, ConnexionResponse
from pydantic import ValidationError as PydanticValidationError

from app.application.ports.health import NotReadyError
from app.domain.errors import (
    ConflictError,
    DomainError,
    InvalidFeedbackError,
    NotFoundError,
    StoreUnavailableError,
    TooManyMessagesError,
    ValidationError,
)

# Most specific first; DomainError is the fallback.
_DOMAIN_ERROR_STATUS: dict[type[DomainError], int] = {
    NotFoundError: 404,
    ConflictError: 409,
    TooManyMessagesError: 429,
    StoreUnavailableError: 503,
    ValidationError: 422,
    DomainError: 400,
}

# Status -> (problem type, title). The type is a relative reference, as in tax-service.
_PROBLEMS = {
    400: ("/problems/invalid-argument", "Invalid argument"),
    404: ("/problems/not-found", "Not found"),
    409: ("/problems/already-exists", "Already exists"),
    413: ("/problems/invalid-argument", "Request too large"),
    415: ("/problems/invalid-argument", "Unsupported media type"),
    422: ("/problems/invalid-argument", "Invalid argument"),
    429: ("/problems/resource-exhausted", "Too many messages"),
    500: ("/problems/internal", "Internal error"),
    501: ("/problems/unimplemented", "Not implemented"),
    503: ("/problems/unavailable", "Service unavailable"),
}

# Connexion's validation messages quote the value that failed ("'<what was sent>' is too long -
# 'message'"). What a visitor typed is never echoed back, so only the field name is taken from them.
_TOO_LONG = re.compile(r" is too long - '([^']+)'$", re.DOTALL)
_REQUIRED = re.compile(r"^'([^']+)' is a required property$")
_UNEXPECTED = re.compile(
    r"^Additional properties are not allowed \('([^']+)' (?:was|were) unexpected\)$"
)
_FIELD_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")


def register_error_handlers(app: AsyncApp) -> None:
    app.add_error_handler(DomainError, _domain_error)
    app.add_error_handler(ProblemException, _problem)
    app.add_error_handler(PydanticValidationError, _bad_request)
    app.add_error_handler(NotReadyError, _not_ready)
    app.add_error_handler(NotImplementedError, _not_implemented)
    app.add_error_handler(UnicodeDecodeError, _undecodable)
    app.add_error_handler(RecursionError, _too_deep)
    app.add_error_handler(Exception, _unexpected)


def error_response(
    status: int, detail: str, violations: list[tuple[str, str]] | None = None
) -> ConnexionResponse:
    type_, title = _PROBLEMS.get(status, ("about:blank", "Error"))
    body: dict[str, Any] = {"type": type_, "title": title, "status": status, "detail": detail}
    if violations:
        body["violations"] = [
            {"field": field, "description": description} for field, description in violations
        ]
    return ConnexionResponse(
        status_code=status,
        content_type="application/problem+json",
        body=json.dumps(body),
    )


def _domain_error(request: ConnexionRequest, exc: Exception) -> ConnexionResponse:
    status = next(code for cls, code in _DOMAIN_ERROR_STATUS.items() if isinstance(exc, cls))
    violations = (
        [(problem.field, problem.reason) for problem in exc.problems]
        if isinstance(exc, InvalidFeedbackError)
        else None
    )
    return error_response(status, str(exc), violations)


def _problem(request: ConnexionRequest, exc: Exception) -> ConnexionResponse:
    """Connexion's own refusals: a body that does not match the spec, a wrong content type."""
    assert isinstance(exc, ProblemException)
    status = exc.status or 400
    detail = str(exc.detail or exc.title or "Bad request")
    if (found := _TOO_LONG.search(detail)) and _FIELD_NAME.match(found.group(1)):
        field = found.group(1)
        return error_response(status, f"{field} is too long.", [(field, "This is too long.")])
    if (found := _REQUIRED.match(detail)) and _FIELD_NAME.match(found.group(1)):
        field = found.group(1)
        return error_response(status, f"{field} is required.", [(field, "This is required.")])
    if (found := _UNEXPECTED.match(detail)) and _FIELD_NAME.match(found.group(1)):
        field = found.group(1)
        return error_response(
            status, f"{field} is not a field of this form.", [(field, "Not a field of this form.")]
        )
    if status == 415:
        return error_response(status, "Send the message as JSON.")
    # Anything else: never repeat what the visitor sent.
    return error_response(status, "The request does not match what this endpoint accepts.")


def _bad_request(request: ConnexionRequest, exc: Exception) -> ConnexionResponse:
    """Handler-level coercion failed. Only the field names are sent back, never the library's
    wording or what was sent."""
    assert isinstance(exc, PydanticValidationError)
    violations = [
        (".".join(str(part) for part in e["loc"]) or "value", "This is not valid.")
        for e in exc.errors()
    ]
    return error_response(400, "The request does not match what this endpoint accepts.", violations)


def _undecodable(request: ConnexionRequest, exc: Exception) -> ConnexionResponse:
    """A body that is not UTF-8. The exception's text holds the whole body, so it is not logged."""
    return error_response(400, "Send the message as UTF-8 text.")


def _too_deep(request: ConnexionRequest, exc: Exception) -> ConnexionResponse:
    """JSON nested far deeper than any message."""
    return error_response(400, "The request does not match what this endpoint accepts.")


def _unexpected(request: ConnexionRequest, exc: Exception) -> ConnexionResponse:
    """Anything else. Only the exception's class is logged: its text may hold what was sent."""
    logging.getLogger(__name__).error("Unhandled %s", type(exc).__name__)
    return error_response(500, "Something went wrong. Please try again later.")


def _not_ready(request: ConnexionRequest, exc: Exception) -> ConnexionResponse:
    return error_response(503, str(exc))


def _not_implemented(request: ConnexionRequest, exc: Exception) -> ConnexionResponse:
    return error_response(501, str(exc))
