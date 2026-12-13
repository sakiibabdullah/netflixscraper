"""Database access: idempotent chart saving, queries for web/email, run records."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, selectinload

from top10.models import LIST_TYPES, TITLE_TYPES, Chart, ChartEntry, Run, Title, utcnow

LIST_TITLE_TYPE = {"shows": "show", "movies": "movie", "combined": "unknown"}


class ChartValidationError(ValueError):
    """A scraped list is not a valid Top 10."""


@dataclass(frozen=True)
class EntryIn:
    rank: int
    name: str
    type: str = "unknown"  # show / movie / unknown
    netflix_id: str | None = None


def _norm(name: str) -> str:
    return re.sub(r"\s+", " ", name).strip().casefold()


def validate_entries(entries: list[EntryIn]) -> None:
    if len(entries) != 10:
        raise ChartValidationError(f"expected exactly 10 entries, got {len(entries)}")
    ranks = sorted(e.rank for e in entries)
    if ranks != list(range(1, 11)):
        raise ChartValidationError(f"ranks must be 1..10 once each, got {ranks}")
    for e in entries:
        if not e.name or not e.name.strip():
            raise ChartValidationError(f"empty title at rank {e.rank}")
        if e.type not in TITLE_TYPES:
            raise ChartValidationError(f"bad type {e.type!r} at rank {e.rank}")
    keys = [e.netflix_id or _norm(e.name) for e in entries]
    if len(set(keys)) != 10:
        raise ChartValidationError("the same title appears twice in one list")


def resolve_title(session: Session, entry: EntryIn) -> Title:
    """Find the title for a scraped entry, creating or enriching it as needed."""
    title: Title | None = None
    if entry.netflix_id:
        title = session.scalar(select(Title).where(Title.netflix_id == entry.netflix_id))
    if title is None:
        candidates = session.scalars(
            select(Title).where(func.lower(Title.name) == entry.name.strip().lower())
        ).all()
        candidates = [c for c in candidates if _norm(c.name) == _norm(entry.name)]
        if entry.netflix_id:
            # don't merge into a different title that already has another netflix id
            candidates = [c for c in candidates if c.netflix_id in (None, entry.netflix_id)]
        if entry.type != "unknown":
            same = [c for c in candidates if c.type == entry.type]
            unknown = [c for c in candidates if c.type == "unknown"]
            candidates = same or unknown
        else:
            candidates.sort(key=lambda c: c.type == "unknown")  # prefer known types
        title = candidates[0] if candidates else None
    if title is None:
        title = Title(name=entry.name.strip(), type=entry.type, netflix_id=entry.netflix_id)
        session.add(title)
        session.flush()
        return title
    if title.type == "unknown" and entry.type != "unknown":
        title.type = entry.type
    if entry.netflix_id and not title.netflix_id:
        title.netflix_id = entry.netflix_id
    return title


def recompute_seen(session: Session, title_ids: set[int]) -> None:
    if not title_ids:
        return
    rows = session.execute(
        select(ChartEntry.title_id, func.min(Chart.date), func.max(Chart.date))
        .join(Chart, Chart.id == ChartEntry.chart_id)
        .where(ChartEntry.title_id.in_(title_ids))
        .group_by(ChartEntry.title_id)
    ).all()
    for title_id, first, last in rows:
        t = session.get(Title, title_id)
        if t is not None:
            t.first_seen, t.last_seen = first, last


def save_chart(session: Session, day: date, list_type: str, entries: list[EntryIn]) -> Chart:
    """Insert or replace the chart for (day, list_type). Safe to call repeatedly."""
    if list_type not in LIST_TYPES:
        raise ChartValidationError(f"unknown list type {list_type!r}")
    default_type = LIST_TITLE_TYPE[list_type]
    entries = [
        EntryIn(
            e.rank, e.name.strip(), e.type if e.type != "unknown" else default_type, e.netflix_id
        )
        for e in entries
    ]
    validate_entries(entries)

    chart = session.scalar(select(Chart).where(Chart.date == day, Chart.list_type == list_type))
    affected: set[int] = set()
    if chart is None:
        chart = Chart(date=day, list_type=list_type, created_at=utcnow())
        session.add(chart)
        session.flush()
    else:
        affected |= set(
            session.scalars(select(ChartEntry.title_id).where(ChartEntry.chart_id == chart.id))
        )
        session.execute(delete(ChartEntry).where(ChartEntry.chart_id == chart.id))
        session.expire(chart, ["entries"])
        chart.created_at = utcnow()
        session.flush()

    for e in sorted(entries, key=lambda x: x.rank):
        title = resolve_title(session, e)
        session.add(ChartEntry(chart_id=chart.id, rank=e.rank, title_id=title.id))
        affected.add(title.id)
    session.flush()
    recompute_seen(session, affected)
    session.flush()
    return chart


# --------------------------------------------------------------------- queries


def chart_dates(session: Session) -> list[date]:
    return list(session.scalars(select(Chart.date).distinct().order_by(Chart.date)))


def latest_date(session: Session) -> date | None:
    return session.scalar(select(func.max(Chart.date)))


def neighbour_dates(session: Session, day: date) -> tuple[date | None, date | None]:
    prev = session.scalar(select(func.max(Chart.date)).where(Chart.date < day))
    nxt = session.scalar(select(func.min(Chart.date)).where(Chart.date > day))
    return prev, nxt


def get_chart(session: Session, day: date, list_type: str) -> Chart | None:
    return session.scalar(
        select(Chart)
        .where(Chart.date == day, Chart.list_type == list_type)
        .options(selectinload(Chart.entries).selectinload(ChartEntry.title))
    )


def previous_chart(session: Session, day: date, list_type: str) -> Chart | None:
    """Most recent chart of the same list type before `day` (covers missed days)."""
    prev_day = session.scalar(
        select(func.max(Chart.date)).where(Chart.date < day, Chart.list_type == list_type)
    )
    return get_chart(session, prev_day, list_type) if prev_day else None


@dataclass
class TitleStats:
    title: Title
    days_in_top10: int
    best_rank: int | None
    best_rank_list: str | None
    history: list[tuple[date, str, int]]  # (date, list_type, rank), newest first


def title_stats(session: Session, title_id: int) -> TitleStats | None:
    title = session.get(Title, title_id)
    if title is None:
        return None
    history = [
        (d, lt, r)
        for d, lt, r in session.execute(
            select(Chart.date, Chart.list_type, ChartEntry.rank)
            .join(Chart, Chart.id == ChartEntry.chart_id)
            .where(ChartEntry.title_id == title_id)
            .order_by(Chart.date.desc(), Chart.list_type)
        ).all()
    ]
    days = len({d for d, _, _ in history})
    best = min(history, key=lambda h: (h[2], h[1] == "combined"), default=None)
    return TitleStats(
        title=title,
        days_in_top10=days,
        best_rank=best[2] if best else None,
        best_rank_list=best[1] if best else None,
        history=history,
    )


# ------------------------------------------------------------------------ runs


def start_run(session: Session) -> Run:
    run = Run(started_at=utcnow(), status="running")
    session.add(run)
    session.flush()
    return run


def finish_run(
    session: Session,
    run: Run,
    status: str,
    error: str | None = None,
    debug_path: str | None = None,
) -> Run:
    run.status = status
    run.error = error
    run.debug_path = debug_path
    run.finished_at = utcnow()
    session.flush()
    return run


def recent_runs(session: Session, limit: int = 30) -> list[Run]:
    return list(
        session.scalars(select(Run).order_by(Run.started_at.desc(), Run.id.desc()).limit(limit))
    )


def last_success(session: Session) -> datetime | None:
    return session.scalar(select(func.max(Run.finished_at)).where(Run.status == "success"))
