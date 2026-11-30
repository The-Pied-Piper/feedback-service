"""Composition root for the job runner: runs the scheduled jobs that are due, then exits.

The second way to start the service, next to the HTTP server in `main.py`. It builds no web
application and loads no web framework. The command line (`python -m app run-due-jobs`, and the
review commands `list-feedback` and `mark-reviewed`) ends here, and so does the AWS Lambda
function of the `jobs` image (`lambda_handler`). Something outside fires the runner, at midnight
UTC for example. The jobs themselves are built in `scheduled_jobs.py`. `build_runner` is public so
a service that triggers the runner another way adds its own inbound adapter and an entry function
here that builds the runner and calls that adapter, as `lambda_handler` does.
"""

from __future__ import annotations

import asyncio
import logging
import sys
from collections.abc import Awaitable, Callable

from app.adapters.inbound.feedback_cli import list_feedback_command, mark_reviewed_command
from app.adapters.inbound.jobs_cli import run_due_jobs_command
from app.adapters.inbound.lambda_jobs import handle_invoke
from app.adapters.outbound.db import AlembicMigrator, SqlJobRunStore
from app.application.scheduling.due_job_runner import DueJobRunner
from app.application.services.review_service import ListUnreviewed, MarkReviewed
from app.scheduled_jobs import build_scheduled_jobs
from app.settings import Settings
from app.wiring import Wiring, build_wiring


def build_runner(settings: Settings, wiring: Wiring) -> DueJobRunner:
    jobs = build_scheduled_jobs(settings, wiring)
    return DueJobRunner(jobs, SqlJobRunStore(wiring.session_factory), wiring.clock)


async def _with_wiring[T](settings: Settings, command: Callable[[Wiring], Awaitable[T]]) -> T:
    wiring = build_wiring(settings)
    try:
        return await command(wiring)
    finally:
        await wiring.dispose()


def run_due_jobs(settings: Settings | None = None) -> int:
    """`python -m app run-due-jobs`: exit code 0, or 1 when a job failed."""
    settings = settings or Settings()
    logging.basicConfig(level=settings.log_level)

    async def command(wiring: Wiring) -> int:
        return await run_due_jobs_command(build_runner(settings, wiring), sys.stdout)

    return asyncio.run(_with_wiring(settings, command))


def list_feedback(settings: Settings | None = None) -> int:
    """`python -m app list-feedback`: print the messages not yet reviewed; changes nothing."""
    settings = settings or Settings()
    logging.basicConfig(level=settings.log_level)

    async def command(wiring: Wiring) -> int:
        return await list_feedback_command(ListUnreviewed(wiring.feedback), sys.stdout)

    return asyncio.run(_with_wiring(settings, command))


def mark_reviewed(id_text: str, settings: Settings | None = None) -> int:
    """`python -m app mark-reviewed ID`: exit code 0 when marked, 1 when there is no such id."""
    settings = settings or Settings()
    logging.basicConfig(level=settings.log_level)

    async def command(wiring: Wiring) -> int:
        return await mark_reviewed_command(MarkReviewed(wiring.feedback), id_text, sys.stdout)

    return asyncio.run(_with_wiring(settings, command))


def lambda_handler(
    event: object, context: object = None, settings: Settings | None = None
) -> dict[str, object]:
    """The AWS Lambda entry of the `jobs` image (`app.worker.lambda_handler`).

    The event names `run-due-jobs`, `list-feedback`, `migrate` or `mark-reviewed` (with an `id`);
    anything else is refused and a command that fails raises, so AWS records the invoke as failed.
    """
    settings = settings or Settings()
    logging.getLogger().setLevel(settings.log_level)

    async def command(wiring: Wiring) -> dict[str, object]:
        return await handle_invoke(
            event,
            runner=build_runner(settings, wiring),
            reviews=ListUnreviewed(wiring.feedback),
            marks=MarkReviewed(wiring.feedback),
            migrator=AlembicMigrator(wiring.engine),
        )

    return asyncio.run(_with_wiring(settings, command))
