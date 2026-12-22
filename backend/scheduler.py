"""APScheduler background job manager with non-overlapping per-watch intervals."""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

from backend.database import db_session
from backend.models.db_models import Watch
from backend.services.monitor_service import run_watch_check

logger = logging.getLogger(__name__)


class MonitorScheduler:
    """Manages independent APScheduler jobs for all active BookMyShow watches."""

    def __init__(self, timezone_name: str = "Asia/Kolkata") -> None:
        self._scheduler = AsyncIOScheduler(
            timezone=timezone_name,
            job_defaults={
                "coalesce": True,
                "max_instances": 1,
                "misfire_grace_time": 30,
            },
        )
        self._started = False

    @property
    def is_running(self) -> bool:
        return self._started and self._scheduler.running

    def start(self) -> None:
        if not self._started:
            self._scheduler.start()
            self._started = True
            self.sync_all_watches()
            logger.info("APScheduler started with %d scheduled watch job(s).", len(self._scheduler.get_jobs()))

    def shutdown(self) -> None:
        if self._started:
            try:
                self._scheduler.shutdown(wait=False)
            except Exception as exc:
                logger.warning("Scheduler shutdown warning: %s", exc)
            self._started = False
            logger.info("APScheduler stopped gracefully.")

    @staticmethod
    def _job_id(watch_id: int) -> str:
        return f"bms_watch_{watch_id}"

    async def _execute_watch_safely(self, watch_id: int) -> None:
        """Isolated wrapper so one failing watch never stops the scheduler."""
        try:
            await run_watch_check(watch_id, manual=False)
        except Exception as exc:
            logger.exception("Unhandled error in scheduled job for watch #%s: %s", watch_id, exc)

    def schedule_watch(self, watch_id: int, interval_seconds: int, is_paused: bool = False) -> None:
        """Add, update, or remove a watch job in APScheduler."""
        if not self._started:
            return
        job_id = self._job_id(watch_id)
        if is_paused:
            self.remove_watch(watch_id)
            return

        safe_interval = max(30, int(interval_seconds or 120))
        self._scheduler.add_job(
            self._execute_watch_safely,
            trigger=IntervalTrigger(seconds=safe_interval),
            args=[watch_id],
            id=job_id,
            replace_existing=True,
            next_run_time=datetime.now(timezone.utc),
        )
        logger.info("Scheduled watch #%s every %ds", watch_id, safe_interval)

    def remove_watch(self, watch_id: int) -> None:
        if not self._started:
            return
        job_id = self._job_id(watch_id)
        if self._scheduler.get_job(job_id):
            self._scheduler.remove_job(job_id)
            logger.info("Unscheduled watch #%s", watch_id)

    def sync_all_watches(self) -> None:
        """Recover all active unpaused watches from SQLite on startup."""
        if not self._started:
            return
        with db_session() as session:
            watches = session.query(Watch).filter(Watch.is_active.is_(True)).all()
            active_ids = set()
            for w in watches:
                if not w.is_paused:
                    active_ids.add(self._job_id(w.id))
                    safe_interval = max(30, int(w.interval_seconds or 120))
                    self._scheduler.add_job(
                        self._execute_watch_safely,
                        trigger=IntervalTrigger(seconds=safe_interval),
                        args=[w.id],
                        id=self._job_id(w.id),
                        replace_existing=True,
                    )
            for job in self._scheduler.get_jobs():
                if job.id.startswith("bms_watch_") and job.id not in active_ids:
                    self._scheduler.remove_job(job.id)

    def job_count(self) -> int:
        if not self._started:
            return 0
        return len(self._scheduler.get_jobs())


_scheduler_instance: MonitorScheduler | None = None


def get_scheduler() -> MonitorScheduler:
    global _scheduler_instance
    if _scheduler_instance is None:
        _scheduler_instance = MonitorScheduler()
    return _scheduler_instance


def init_scheduler(timezone_name: str = "Asia/Kolkata") -> MonitorScheduler:
    global _scheduler_instance
    _scheduler_instance = MonitorScheduler(timezone_name=timezone_name)
    return _scheduler_instance
