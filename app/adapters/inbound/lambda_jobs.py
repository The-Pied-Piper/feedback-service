"""The invoke event of the jobs function: which of four commands to run, and what it answers.

The function is invoked by AWS (a schedule at midnight UTC, and the owner by hand), never by the
internet, but the event is still checked: it must be an object whose `command` is one of
`COMMANDS`, and nothing else in it is read, except the `id` of `mark-reviewed`, which must be text.
A refusal never repeats what the event held. The four commands run the same code as the command
line: `run-due-jobs`, `list-feedback` (read-only), `migrate` and `mark-reviewed`.

A command that fails raises, so the invoke is marked failed and the failure shows in AWS's own
metrics. Messages are written by strangers: what `list-feedback` shows is returned to the caller
and put in no error, so it can reach a log in no way but the caller's own.
"""

from __future__ import annotations

import io
from collections.abc import Mapping
from typing import TextIO

from app.adapters.inbound.feedback_cli import list_feedback_command, mark_reviewed_command
from app.adapters.inbound.jobs_cli import run_due_jobs_command
from app.application.ports.job_runner import JobRunner
from app.application.ports.migrator import Migrator
from app.application.ports.review_port import ListUnreviewedPort, MarkReviewedPort
from app.domain.feedback import ReceivedFeedback

RUN_DUE_JOBS = "run-due-jobs"
LIST_FEEDBACK = "list-feedback"
MIGRATE = "migrate"
MARK_REVIEWED = "mark-reviewed"
COMMANDS = (RUN_DUE_JOBS, LIST_FEEDBACK, MIGRATE, MARK_REVIEWED)

# A synchronous Lambda answer is at most 6 MB once written as JSON, where one character can take
# up to 12 bytes (a character outside the basic plane, escaped as a surrogate pair). The listing
# is cut at a message boundary within this many characters (4.8 MB at the worst), so a pile of
# unread messages can never make the answer too large to return.
MAX_LISTING_CHARACTERS = 400_000


async def migrate_command(migrator: Migrator, out: TextIO) -> int:
    """The `migrate` command: bring the schema up to date; a failed migration raises."""
    await migrator.upgrade_to_latest()
    print("migrations applied", file=out)
    return 0


class _CountingReviews:
    """A `ListUnreviewedPort` that remembers how many messages it handed out."""

    def __init__(self, inner: ListUnreviewedPort) -> None:
        self._inner = inner
        self.count = 0

    async def list_unreviewed(self) -> list[ReceivedFeedback]:
        messages = await self._inner.list_unreviewed()
        self.count = len(messages)
        return messages


async def list_feedback_bounded_command(reviews: ListUnreviewedPort, out: TextIO) -> int:
    """`list-feedback`, cut at a message boundary when the listing would be too long to return.

    Each message is followed by one blank line and no line of a message is blank (they are
    indented), so a blank line ends exactly one message. The oldest are listed first.
    """
    counting = _CountingReviews(reviews)
    full = io.StringIO()
    exit_code = await list_feedback_command(counting, full)
    text = full.getvalue()
    if len(text) <= MAX_LISTING_CHARACTERS:
        out.write(text)
        return exit_code
    kept = text[: text.rfind("\n\n", 0, MAX_LISTING_CHARACTERS) + 2]
    shown = kept.count("\n\n")
    out.write(kept)
    print(
        f"{counting.count - shown} more not shown (oldest first); {counting.count} unreviewed",
        file=out,
    )
    return exit_code


_REFUSAL = f"unknown command: expected one of {', '.join(COMMANDS)}"


class UnknownCommandError(ValueError):
    """The event names no command we run. The message is fixed text, never the event's."""


class MissingIdError(ValueError):
    """`mark-reviewed` came without an id in text. The message is fixed text, never the event's."""


class CommandFailedError(RuntimeError):
    """A command ran and failed; the message names it and the exit code."""


async def handle_invoke(
    event: object,
    *,
    runner: JobRunner,
    reviews: ListUnreviewedPort,
    marks: MarkReviewedPort,
    migrator: Migrator,
) -> dict[str, object]:
    """Run the command the event names and answer `{"command", "exit_code", "output"}`."""
    command = _command_of(event)
    out = io.StringIO()
    if command == RUN_DUE_JOBS:
        exit_code = await run_due_jobs_command(runner, out)
    elif command == LIST_FEEDBACK:
        exit_code = await list_feedback_bounded_command(reviews, out)
    elif command == MIGRATE:
        exit_code = await migrate_command(migrator, out)
    elif command == MARK_REVIEWED:
        exit_code = await mark_reviewed_command(marks, _id_of(event), out)
    else:
        # Unreachable while every listed command has a branch above: a command added to
        # COMMANDS without one is refused, never run as the last branch.
        raise UnknownCommandError(_REFUSAL)
    if exit_code != 0:
        # The output of list-feedback is visitors' text: it is never put in an error.
        detail = "" if command == LIST_FEEDBACK else f":\n{out.getvalue()}"
        raise CommandFailedError(f"{command} exited with code {exit_code}{detail}")
    return {"command": command, "exit_code": exit_code, "output": out.getvalue()}


def _command_of(event: object) -> str:
    command = event.get("command") if isinstance(event, Mapping) else None
    if isinstance(command, str) and command in COMMANDS:
        return command
    raise UnknownCommandError(_REFUSAL)


def _id_of(event: object) -> str:
    id_text = event.get("id") if isinstance(event, Mapping) else None
    if isinstance(id_text, str):
        return id_text
    raise MissingIdError("mark-reviewed needs an id, as text")
