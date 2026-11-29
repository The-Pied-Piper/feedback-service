"""The 12-month purge: a scheduled task that deletes messages older than we promise to keep them.

Implements ScheduledTask; `scheduled_jobs.py` pairs it with a name and a schedule.
"""

from __future__ import annotations

from datetime import timedelta

from app.application.ports.clock import Clock
from app.application.ports.feedback_purger import FeedbackPurger

# 365 days, not a calendar year: a message goes at most a day early in a leap year, never late.
RETENTION = timedelta(days=365)


class PurgeOldFeedback:
    def __init__(self, purger: FeedbackPurger, clock: Clock) -> None:
        self._purger = purger
        self._clock = clock

    async def run(self) -> None:
        await self._purger.delete_older_than(self._clock.now() - RETENTION)
