"""The invoke event of the jobs function: which of three commands to run, and what it answers.

The function is invoked by AWS (a schedule at midnight UTC, and the owner by hand), never by the
internet, but the event is still checked: it must be an object whose `command` is one of
`COMMANDS`, and nothing else in it is read. A refusal says only that the command is unknown; it
never repeats what the event held. The three commands run the same code as the command line:
`run-due-jobs`, `list-feedback` (read-only) and `migrate`.

A command that fails raises, so the invoke is marked failed and the failure shows in AWS's own
metrics. Messages are written by strangers: what `list-feedback` shows is returned to the caller
and put in no error, so it can reach a log in no way but the caller's own.
"""

from __future__ import annotations

import io
from collections.abc import Mapping

from app.adapters.inbound.feedback_cli import list_feedback_command
from app.adapters.inbound.jobs_cli import run_due_jobs_command
from app.application.ports.job_runner import JobRunner
from app.application.ports.migrator import Migrator
from app.application.ports.review_port import ListUnreviewedPort

RUN_DUE_JOBS = "run-due-jobs"
LIST_FEEDBACK = "list-feedback"
MIGRATE = "migrate"
COMMANDS = (RUN_DUE_JOBS, LIST_FEEDBACK, MIGRATE)


class UnknownCommandError(ValueError):
    """The event names no command we run. The message is fixed text, never the event's."""


class CommandFailedError(RuntimeError):
    """A command ran and failed; the message names it and the exit code."""


async def handle_invoke(
    event: object,
    *,
    runner: JobRunner,
    reviews: ListUnreviewedPort,
    migrator: Migrator,
) -> dict[str, object]:
    """Run the command the event names and answer `{"command", "exit_code", "output"}`."""
    command = _command_of(event)
    out = io.StringIO()
    if command == RUN_DUE_JOBS:
        exit_code = await run_due_jobs_command(runner, out)
    elif command == LIST_FEEDBACK:
        exit_code = await list_feedback_command(reviews, out)
    else:
        await migrator.upgrade_to_latest()
        print("migrations applied", file=out)
        exit_code = 0
    if exit_code != 0:
        # The output of list-feedback is visitors' text: it is never put in an error.
        detail = "" if command == LIST_FEEDBACK else f":\n{out.getvalue()}"
        raise CommandFailedError(f"{command} exited with code {exit_code}{detail}")
    return {"command": command, "exit_code": exit_code, "output": out.getvalue()}


def _command_of(event: object) -> str:
    command = event.get("command") if isinstance(event, Mapping) else None
    if isinstance(command, str) and command in COMMANDS:
        return command
    raise UnknownCommandError(f"unknown command: expected one of {', '.join(COMMANDS)}")
