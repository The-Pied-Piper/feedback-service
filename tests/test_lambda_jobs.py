"""The jobs function's invoke event: which commands run, what they answer, what is refused."""

import io
from datetime import UTC, datetime
from uuid import UUID

import pytest

from app.adapters.inbound.lambda_jobs import (
    COMMANDS,
    CommandFailedError,
    UnknownCommandError,
    handle_invoke,
)
from app.application.ports.job_runner import JobResult, JobStatus, RunReport
from app.domain.feedback import GeneralMessage, ReceivedFeedback


class FakeRunner:
    def __init__(self, *results: JobResult) -> None:
        self.results = results
        self.runs = 0

    async def run_due_jobs(self) -> RunReport:
        self.runs += 1
        return RunReport(self.results)


class FakeReviews:
    def __init__(self, *messages: ReceivedFeedback) -> None:
        self.messages = list(messages)
        self.listed = 0

    async def list_unreviewed(self) -> list[ReceivedFeedback]:
        self.listed += 1
        return self.messages


class FakeMigrator:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.upgrades = 0

    async def upgrade_to_latest(self) -> None:
        self.upgrades += 1
        if self.error:
            raise self.error


class World:
    def __init__(
        self,
        runner: FakeRunner | None = None,
        reviews: FakeReviews | None = None,
        migrator: FakeMigrator | None = None,
    ) -> None:
        self.runner = runner or FakeRunner(JobResult("purge-old-feedback", JobStatus.RAN))
        self.reviews = reviews or FakeReviews()
        self.migrator = migrator or FakeMigrator()

    async def invoke(self, event: object) -> dict[str, object]:
        return await handle_invoke(
            event, runner=self.runner, reviews=self.reviews, migrator=self.migrator
        )

    def touched_nothing(self) -> bool:
        return not (self.runner.runs or self.reviews.listed or self.migrator.upgrades)


def received(message: str) -> ReceivedFeedback:
    return ReceivedFeedback(
        id=UUID(int=1),
        received_at=datetime(2026, 11, 29, 12, 0, tzinfo=UTC),
        feedback=GeneralMessage(message=message),
    )


async def test_run_due_jobs_runs_the_runner_and_answers_with_its_report() -> None:
    world = World(
        FakeRunner(
            JobResult("purge-old-feedback", JobStatus.RAN),
            JobResult("other", JobStatus.NOT_DUE),
        )
    )
    answer = await world.invoke({"command": "run-due-jobs"})
    assert answer == {
        "command": "run-due-jobs",
        "exit_code": 0,
        "output": "purge-old-feedback: ran\nother: not due\n",
    }
    assert world.runner.runs == 1
    assert world.reviews.listed == 0 and world.migrator.upgrades == 0


async def test_a_failed_job_fails_the_invoke_and_says_which() -> None:
    world = World(FakeRunner(JobResult("purge-old-feedback", JobStatus.FAILED, "OperationalError")))
    with pytest.raises(CommandFailedError) as raised:
        await world.invoke({"command": "run-due-jobs"})
    assert "run-due-jobs exited with code 1" in str(raised.value)
    assert "purge-old-feedback: failed: OperationalError" in str(raised.value)


async def test_list_feedback_answers_with_the_same_text_as_the_command_line() -> None:
    from app.adapters.inbound.feedback_cli import list_feedback_command

    messages = [received("Hello")]
    expected = io.StringIO()
    await list_feedback_command(FakeReviews(*messages), expected)

    world = World(reviews=FakeReviews(*messages))
    answer = await world.invoke({"command": "list-feedback"})
    assert answer == {"command": "list-feedback", "exit_code": 0, "output": expected.getvalue()}
    assert "1 unreviewed" in expected.getvalue()
    assert world.runner.runs == 0 and world.migrator.upgrades == 0


async def test_list_feedback_shows_terminal_codes_as_visible_text() -> None:
    world = World(reviews=FakeReviews(received("a\x1b[31mred\x1b]0;title\x07 ‮b")))
    output = str((await world.invoke({"command": "list-feedback"}))["output"])
    assert "\x1b" not in output and "\x07" not in output and "‮" not in output
    assert "a\\x1b[31mred\\x1b]0;title\\x07 \\u202eb" in output


async def test_migrate_upgrades_once_and_changes_nothing_else() -> None:
    world = World()
    answer = await world.invoke({"command": "migrate"})
    assert answer == {"command": "migrate", "exit_code": 0, "output": "migrations applied\n"}
    assert world.migrator.upgrades == 1
    assert world.runner.runs == 0 and world.reviews.listed == 0


async def test_a_failed_migration_fails_the_invoke() -> None:
    world = World(migrator=FakeMigrator(RuntimeError("boom")))
    with pytest.raises(RuntimeError, match="boom"):
        await world.invoke({"command": "migrate"})


@pytest.mark.parametrize(
    "event",
    [
        None,
        {},
        [],
        "run-due-jobs",
        b"run-due-jobs",
        42,
        ["run-due-jobs"],
        {"command": None},
        {"command": ""},
        {"command": "purge"},
        {"command": "mark-reviewed"},
        {"command": "serve"},
        {"command": "RUN-DUE-JOBS"},
        {"command": " run-due-jobs"},
        {"command": "run-due-jobs\n"},
        {"command": "run-due-jobs;migrate"},
        {"command": ["run-due-jobs"]},
        {"command": {"run-due-jobs": 1}},
        {"command": 1},
        {"Command": "run-due-jobs"},
        {"detail": {"command": "run-due-jobs"}},
        {"args": "run-due-jobs"},
    ],
)
async def test_anything_but_a_listed_command_is_refused_and_nothing_runs(event: object) -> None:
    world = World()
    with pytest.raises(UnknownCommandError) as raised:
        await world.invoke(event)
    assert str(raised.value) == f"unknown command: expected one of {', '.join(COMMANDS)}"
    assert world.touched_nothing()


async def test_a_refusal_never_repeats_the_event() -> None:
    world = World()
    with pytest.raises(UnknownCommandError) as raised:
        await world.invoke({"command": "secret-token-123\x1b[31m"})
    assert "secret-token-123" not in str(raised.value)
    assert "\x1b" not in str(raised.value)


async def test_nothing_in_the_event_but_the_command_is_read() -> None:
    world = World()
    plain = await world.invoke({"command": "list-feedback"})
    busy = await world.invoke(
        {
            "command": "list-feedback",
            "limit": 1,
            "id": "00000000-0000-0000-0000-000000000001",
            "settings": {"database_url": "postgresql://elsewhere"},
            "detail-type": "Scheduled Event",
        }
    )
    assert busy == plain
