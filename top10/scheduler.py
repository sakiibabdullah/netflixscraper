"""Daily scheduler (APScheduler) that runs the collector at COLLECT_TIME in TIMEZONE."""

from __future__ import annotations

import asyncio
import logging

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger

from top10.collector import AlreadyRunningError, collect
from top10.db import get_sessionmaker
from top10.settings import Settings

log = logging.getLogger(__name__)


def run_job(settings: Settings) -> None:
    try:
        run = asyncio.run(collect(settings, get_sessionmaker(settings.database_url)))
        log.info("Scheduled run finished: %s", run.status)
    except AlreadyRunningError as exc:
        log.warning("Skipped scheduled run: %s", exc)
    except Exception:
        log.exception("Scheduled run crashed")


def build_scheduler(settings: Settings) -> BlockingScheduler:
    sched = BlockingScheduler(timezone=settings.tz)
    t = settings.run_time
    sched.add_job(
        run_job,
        CronTrigger(hour=t.hour, minute=t.minute, timezone=settings.tz),
        args=[settings],
        id="daily_collect",
        name="Netflix US Top 10 daily collection",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=3 * 3600,
        replace_existing=True,
    )
    return sched


def start(settings: Settings) -> None:
    sched = build_scheduler(settings)
    log.info("Scheduler started: daily at %s %s", settings.collect_time, settings.timezone)
    sched.start()
