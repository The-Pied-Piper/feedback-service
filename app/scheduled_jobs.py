"""The service's scheduled jobs: the one file you edit to add one.

Part of the job runner's composition root (`worker.py` calls `build_scheduled_jobs`). Like
`build_adapters()` in `main.py` it constructs concretes only: repositories from `wiring`, then
your use cases, then the name and schedule each one runs under.
"""

from __future__ import annotations

from app.adapters.inbound.cron import parse_cron
from app.application.scheduling.task import ScheduledJob
from app.application.services.purge_service import PurgeOldFeedback
from app.settings import Settings
from app.wiring import Wiring


def build_scheduled_jobs(settings: Settings, wiring: Wiring) -> tuple[ScheduledJob, ...]:
    """Pair each of your task use cases with a name and a UTC cron schedule.

    A task is a use case (in `application/services/`) with `async def run(self) -> None` that
    knows nothing of being scheduled. For example, with
    `from app.adapters.inbound.cron import parse_cron`:

        return (
            ScheduledJob(
                "purge-old-messages",
                parse_cron("0 0 * * *"),
                PurgeOldMessages(MessageRepository(wiring.session_factory)),
            ),
        )

    The name is the key of the job's row in `job_runs` (the job's last run); renaming it starts a
    new row. Pass `stale_after=` for a task that can run longer than an hour. A repository that a
    request and a job both use belongs on `Wiring`.
    """
    return (
        # Nightly, at midnight UTC: the runner is fired then.
        ScheduledJob(
            "purge-old-feedback",
            parse_cron("0 0 * * *"),
            PurgeOldFeedback(wiring.feedback, wiring.clock),
        ),
    )
