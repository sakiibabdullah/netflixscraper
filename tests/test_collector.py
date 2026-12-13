from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from tests.fakes import FakeSMTP
from tests.helpers import fixture
from top10.browser import UnexpectedPageError
from top10.collector import AlreadyRunningError, collect, run_lock
from top10.models import Chart, Run
from top10.parsers import RowItem, Top10Row, merge_rows, parse_top10_rows
from top10.repository import get_chart
from top10.settings import Settings


@pytest.fixture
def settings(tmp_path):
    return Settings(
        _env_file=None,
        data_dir=tmp_path / "data",
        mail_smtp_host="smtp.x",
        mail_user="me@example.com",
        alert_to="me@example.com",
        mail_app_password="pw-123",
        daily_summary=True,
    )


@pytest.fixture
def sessions(engine):
    return sessionmaker(bind=engine, expire_on_commit=False)


def home_rows():
    rows = parse_top10_rows(fixture("home.html"))
    rows["movies"] = merge_rows(
        rows["movies"], parse_top10_rows(fixture("home_movies_next.html"))["movies"]
    )
    return rows


def fetcher(result):
    async def _fetch(_settings):
        if isinstance(result, Exception):
            raise result
        return result, False

    return _fetch


async def test_successful_run_saves_and_sends_summary(settings, sessions):
    FakeSMTP.sent.clear()
    run = await collect(settings, sessions, fetch_rows=fetcher(home_rows()), smtp_factory=FakeSMTP)
    assert run.status == "success" and run.error is None and run.finished_at
    with sessions() as s:
        assert s.scalar(select(func.count(Chart.id))) == 3
        combined = get_chart(s, settings.today(), "combined")
        assert combined.entries[1].title.name == "Carry-On"
        assert combined.entries[1].title.type == "movie"  # matched to the movies list
    assert len(FakeSMTP.sent) == 1 and "[Top 10]" in FakeSMTP.sent[0]["Subject"]


async def test_rerun_same_day_is_idempotent(settings, sessions):
    settings.daily_summary = False
    await collect(settings, sessions, fetch_rows=fetcher(home_rows()), smtp_factory=FakeSMTP)
    await collect(settings, sessions, fetch_rows=fetcher(home_rows()), smtp_factory=FakeSMTP)
    with sessions() as s:
        assert s.scalar(select(func.count(Chart.id))) == 3
        assert s.scalar(select(func.count(Run.id))) == 2


async def test_incomplete_list_fails_run_and_alerts(settings, sessions):
    FakeSMTP.sent.clear()
    rows = parse_top10_rows(fixture("home.html"))  # movies only has 6 titles
    run = await collect(settings, sessions, fetch_rows=fetcher(rows), smtp_factory=FakeSMTP)
    assert run.status == "failed"
    assert "movies: expected exactly 10 entries, got 6" in run.error
    with sessions() as s:  # the valid lists are still saved
        assert get_chart(s, settings.today(), "shows") is not None
        assert get_chart(s, settings.today(), "movies") is None
    assert "Collection failed" in FakeSMTP.sent[-1]["Subject"]


async def test_bad_combined_is_only_a_warning(settings, sessions):
    rows = home_rows()
    rows["combined"] = Top10Row("combined", "Top 10", items=[RowItem(1, "Only one")])
    run = await collect(settings, sessions, fetch_rows=fetcher(rows), smtp_factory=FakeSMTP)
    assert run.status == "success"
    assert run.error.startswith("warning: combined")


async def test_browser_error_recorded_with_debug_path(settings, sessions, tmp_path):
    FakeSMTP.sent.clear()
    err = UnexpectedPageError("Netflix showed a captcha", tmp_path / "debug" / "x")
    run = await collect(settings, sessions, fetch_rows=fetcher(err), smtp_factory=FakeSMTP)
    assert run.status == "failed" and run.error == "Netflix showed a captcha"
    assert Path(run.debug_path).parts[-2:] == ("debug", "x")
    text = FakeSMTP.sent[-1].get_body(("plain",)).get_content()
    assert "captcha" in text and str(Path("debug", "x")) in text


async def test_crash_becomes_failed_run(settings, sessions):
    run = await collect(
        settings, sessions, fetch_rows=fetcher(ValueError("boom")), smtp_factory=FakeSMTP
    )
    assert run.status == "failed" and run.error == "ValueError: boom"


async def test_stale_running_run_closed(settings, sessions):
    with sessions() as s:
        s.add(Run(started_at=datetime.now(UTC) - timedelta(hours=5), status="running"))
        s.commit()
    await collect(settings, sessions, fetch_rows=fetcher(home_rows()), smtp_factory=FakeSMTP)
    with sessions() as s:
        statuses = [r.status for r in s.scalars(select(Run).order_by(Run.id))]
    assert statuses == ["failed", "success"]


def test_run_lock(tmp_path):
    with run_lock(tmp_path):
        with pytest.raises(AlreadyRunningError):
            with run_lock(tmp_path):
                pass
    with run_lock(tmp_path):
        pass


def test_scheduler_job_at_configured_time(settings):
    from top10.scheduler import build_scheduler

    settings.collect_time = "10:00"
    sched = build_scheduler(settings)
    job = sched.get_job("daily_collect")
    trigger = str(job.trigger)
    assert "hour='10'" in trigger and "minute='0'" in trigger
    assert str(job.trigger.timezone) == "America/New_York"
    assert job.max_instances == 1 and job.coalesce
