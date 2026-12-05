"""Composition root for the HTTP server: wires services into adapters and creates the ASGI app.

Together with `worker.py` (the job runner) and the shared `wiring.py`, this is where concrete
implementations are chosen. Swap outbound adapters (databases, clients) there, never inside the
domain or application layers.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from connexion import AsyncApp
from connexion.middleware import MiddlewarePosition
from connexion.resolver import Resolver
from starlette.middleware.cors import CORSMiddleware

from app.adapters.inbound import http_errors
from app.adapters.inbound.body_limit import BodyLimitMiddleware
from app.adapters.inbound.data_removal_adapter import DataRemovalRequestAdapter
from app.adapters.inbound.feedback_adapter import FeedbackRequestAdapter
from app.adapters.inbound.status_adapter import StatusRequestAdapter
from app.adapters.outbound.db import DatabaseProbe
from app.application.services.data_removal_service import RemoveFeedbackByEmail
from app.application.services.feedback_service import ReceiveFeedback
from app.application.services.status_service import StatusService
from app.generated.handlers import Adapters, build_operations
from app.settings import Settings
from app.wiring import Wiring, build_wiring

SPEC_PATH = Path(__file__).resolve().parent.parent / "openapi" / "openapi.yml"


def build_adapters(settings: Settings, wiring: Wiring) -> Adapters:
    """Construct outbound adapters -> services -> inbound request adapters.

    Repositories take `wiring.session_factory` and are passed into the services they back.
    A repository the job runner needs too belongs on `Wiring` (see `wiring.py`).
    """
    # The layer rules keep ports out of main, so for more probes pass them inline or as a
    # tuple; a `list[ReadinessProbe]` annotation would import the port.
    probes = [DatabaseProbe(wiring.engine)]
    receive_feedback = ReceiveFeedback(
        wiring.feedback,
        wiring.ids,
        wiring.clock,
        hourly_limit=settings.hourly_message_limit,
    )
    remove_feedback = RemoveFeedbackByEmail(
        wiring.feedback,
        wiring.feedback,
        wiring.clock,
        hourly_limit=settings.hourly_message_limit,
    )
    return Adapters(
        data_removal=DataRemovalRequestAdapter(remove_feedback),
        feedback=FeedbackRequestAdapter(receive_feedback),
        status=StatusRequestAdapter(StatusService(probes)),
    )


def create_app(settings: Settings | None = None) -> AsyncApp:
    settings = settings or Settings()
    # Connexion logs the value of a field that failed validation, valid or not; only the refusal log
    # (refusal_log.py) writes refused text, cut and with emails left out.
    # Connexion logs the value of a field that failed validation; a visitor's text is never logged.
    logging.getLogger("connexion.validators.json").setLevel(logging.WARNING)
    wiring = build_wiring(settings)

    @asynccontextmanager
    async def lifespan(_: Any) -> AsyncGenerator[None]:
        yield
        await wiring.dispose()

    operations = build_operations(build_adapters(settings, wiring))
    app = AsyncApp(__name__, lifespan=lifespan)
    app.add_api(
        SPEC_PATH,
        resolver=Resolver(function_resolver=operations.__getitem__),
        pythonic_params=True,
        strict_validation=True,
        validate_responses=settings.validate_responses,
    )
    http_errors.register_error_handlers(app)
    if settings.cors_allowed_origins:
        # Browser access from the website's own origins only. Methods and headers match the
        # spec today (GET/POST, no header parameters); revisit them with any new operation
        # or auth. Credentials stay off, and no response header is exposed to page scripts.
        app.add_middleware(
            CORSMiddleware,
            position=MiddlewarePosition.BEFORE_EXCEPTION,
            allow_origins=settings.cors_allowed_origins,
            allow_credentials=False,
            allow_methods=["GET", "POST"],
            allow_headers=["Content-Type"],
        )
    app.add_middleware(
        BodyLimitMiddleware,
        position=MiddlewarePosition.BEFORE_EXCEPTION,
        max_bytes=settings.max_body_bytes,
    )
    return app


app = create_app()
