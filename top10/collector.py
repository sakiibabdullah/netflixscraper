"""One collection run: browser -> parse -> save -> run record -> e-mails."""

from __future__ import annotations

import logging
import sys
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from datetime import date, timedelta
from functools import partial
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from top10 import notify
from top10.browser import CollectorError, NetflixClient, with_client
from top10.mailcode import wait_for_signin_code
from top10.models import Run, as_utc, utcnow
from top10.parsers import Top10Row
from top10.ranking import ranked_day
from top10.repository import (
    LIST_TITLE_TYPE,
    ChartValidationError,
    EntryIn,
    finish_run,
    last_success,
    save_chart,
    start_run,
)
from top10.settings import Settings

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl

log = logging.getLogger(__name__)

REQUIRED = ("shows", "movies")
STALE_RUN_AFTER = timedelta(hours=2)

# (settings) -> (rows, did_login); replaced by a fake in tests
RowFetcher = Callable[[Settings], Awaitable[tuple[dict[str, Top10Row], bool]]]


async def fetch_rows_live(settings: Settings) -> tuple[dict[str, Top10Row], bool]:
    async def _work(client: NetflixClient) -> dict[str, Top10Row]:
        await client.ensure_logged_in()
        rows = await client.read_rows()
        await client.save_session()
        return rows

    return await with_client(settings, partial(wait_for_signin_code, settings), _work)


class AlreadyRunningError(RuntimeError):
    pass


@contextmanager
def run_lock(data_dir: Path) -> Iterator[None]:
    """Process lock so two collectors never drive the browser at the same time."""
    data_dir.mkdir(parents=True, exist_ok=True)
    fh = (data_dir / "collector.lock").open("w")
    try:
        try:
            if sys.platform == "win32":
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:  # BlockingIOError (POSIX) / PermissionError (Windows)
            raise AlreadyRunningError("another collection run is in progress") from exc
        yield
    finally:
        fh.close()


def rows_to_entries(row: Top10Row) -> list[EntryIn]:
    t = LIST_TITLE_TYPE[row.list_type]
    return [EntryIn(i.rank, i.name, t, i.netflix_id) for i in row.items]


def _close_stale_runs(session: Session) -> None:
    cutoff = utcnow() - STALE_RUN_AFTER
    for run in session.scalars(select(Run).where(Run.status == "running")):
        if as_utc(run.started_at) < cutoff:
            finish_run(session, run, "failed", "interrupted (process stopped during the run)")


def save_rows(session: Session, day: date, rows: dict[str, Top10Row]) -> list[str]:
    """Save every valid list; return problems. Each list is saved in its own savepoint."""
    problems = []
    for list_type in ("shows", "movies", "combined"):
        row = rows.get(list_type)
        if row is None:
            if list_type in REQUIRED:
                problems.append(f"{list_type}: row not found")
            continue
        try:
            with session.begin_nested():
                save_chart(session, day, list_type, rows_to_entries(row))
            log.info("Saved %s chart for %s", list_type, day)
        except ChartValidationError as exc:
            problems.append(f"{list_type}: {exc}")
    return problems


async def collect(
    settings: Settings,
    sessions: sessionmaker[Session],
    *,
    fetch_rows: RowFetcher = fetch_rows_live,
    smtp_factory: notify.SMTPFactory | None = None,
) -> Run:
    """Run once. Never raises for scraping problems: they end up in the run record + alert."""
    with run_lock(settings.data_dir):
        with sessions() as session:
            _close_stale_runs(session)
            run = start_run(session)
            session.commit()
            run_id = run.id
        log.info("Run %d started", run_id)

        day = settings.today()
        status, error, debug = "success", None, None
        try:
            rows, did_login = await fetch_rows(settings)
            log.info(
                "Read rows: %s (logged in: %s)",
                ", ".join(f"{k}={len(v.items)}" for k, v in rows.items()),
                did_login,
            )
            with sessions() as session:
                problems = save_rows(session, day, rows)
                session.commit()
            required_problems = [p for p in problems if p.split(":")[0] in REQUIRED]
            if required_problems:
                status = "failed"
                error = "; ".join(problems)
            elif problems:
                error = "warning: " + "; ".join(problems)
        except CollectorError as exc:
            status, error = "failed", exc.reason
            debug = str(exc.debug_path) if exc.debug_path else None
        except Exception as exc:  # noqa: BLE001 - any crash becomes a failed run + alert
            log.exception("Run crashed")
            status, error = "failed", f"{type(exc).__name__}: {exc}"

        with sessions() as session:
            run = session.get(Run, run_id)
            finish_run(session, run, status, error, debug)
            session.commit()
            last_ok = last_success(session)
            lists = ranked_day(session, day) if status == "success" else {}

        if status == "success":
            log.info("Run %d succeeded", run_id)
            if settings.daily_summary and lists:
                notify.daily_summary(settings, day, lists, smtp_factory=smtp_factory)
        else:
            log.error("Run %d failed: %s", run_id, error)
            notify.failure_alert(
                settings,
                error or "unknown error",
                debug,
                run.started_at,
                last_ok,
                smtp_factory=smtp_factory,
            )
        return run
