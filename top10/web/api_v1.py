"""Internal JSON API for EdgeFront (/api/v1/*), reached over Railway private networking.

Every route needs the header X-Internal-Token matching EDGEFRONT_INTERNAL_TOKEN; if that variable
is not set, every request is refused. Titles and ranks only: no images, logos or artwork.
"""

from __future__ import annotations

import hmac
import re
from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from top10.models import Chart, ChartEntry, Run, Title, as_utc
from top10.repository import get_chart, previous_chart
from top10.settings import Settings
from top10.web.deps import DB, Conf

# our list_type -> API "type"
API_LISTS = {"shows": "tv", "movies": "movie"}
API_TYPE = {"show": "tv", "movie": "movie"}

_SEASON = re.compile(r"^(?P<base>.+?)\s*:\s*(?:Season|Series)\s+(?P<n>\d+)\s*$", re.IGNORECASE)


def require_token(s: Conf, x_internal_token: Annotated[str | None, Header()] = None) -> None:
    expected = s.edgefront_internal_token.get_secret_value()
    given = x_internal_token or ""
    if not expected or not hmac.compare_digest(given.encode(), expected.encode()):
        raise HTTPException(401, "Missing or invalid X-Internal-Token")


router = APIRouter(prefix="/api/v1", tags=["edgefront"], dependencies=[Depends(require_token)])


def split_season(name: str) -> tuple[str, int | None]:
    """ "Show: Season 2" -> ("Show", 2); anything else is returned unchanged with no season."""
    m = _SEASON.match(name.strip())
    if m:
        return m["base"], int(m["n"])
    return name.strip(), None


def _utc(dt: datetime | None) -> str | None:
    return as_utc(dt).isoformat() if dt else None


def _failed_run_days(db: Session, s: Settings) -> dict[date, datetime]:
    """Dates (in TIMEZONE, the same date the collector saves charts under) with a failed run,
    mapped to the time of the latest failed attempt that day."""
    out: dict[date, datetime] = {}
    for run in db.scalars(select(Run).where(Run.status == "failed")):
        when = as_utc(run.finished_at or run.started_at)
        d = when.astimezone(s.tz).date()
        if d not in out or when > out[d]:
            out[d] = when
    return out


def _counts_as_of(db: Session, day: date, list_type: str, title_ids: list[int]):
    """{title_id: (days in this list up to and including `day`, days at #1 in it)}."""
    rows = db.execute(
        select(
            ChartEntry.title_id,
            func.count(),
            func.sum(case((ChartEntry.rank == 1, 1), else_=0)),
        )
        .join(Chart, Chart.id == ChartEntry.chart_id)
        .where(
            Chart.list_type == list_type,
            Chart.date <= day,
            ChartEntry.title_id.in_(title_ids),
        )
        .group_by(ChartEntry.title_id)
    ).all()
    return {tid: (int(n), int(n1 or 0)) for tid, n, n1 in rows}


def _rows(db: Session, chart: Chart) -> list[dict]:
    prev = previous_chart(db, chart.date, chart.list_type)
    prev_rank = {e.title_id: e.rank for e in prev.entries} if prev else None
    counts = _counts_as_of(db, chart.date, chart.list_type, [e.title_id for e in chart.entries])
    rows = []
    for e in chart.entries:
        name, season = split_season(e.title.name)
        days, days1 = counts.get(e.title_id, (1, int(e.rank == 1)))
        rows.append(
            {
                "rank": e.rank,
                "title_id": e.title_id,
                "title": name,
                "type": API_LISTS[chart.list_type],
                "season": season,
                "rank_yesterday": prev_rank.get(e.title_id) if prev_rank is not None else None,
                "is_new": prev_rank is not None and e.title_id not in prev_rank,
                "days_in_top10": days,
                "days_at_1": days1,
            }
        )
    return rows


def day_payload(db: Session, s: Settings, day: date) -> dict | None:
    charts = {lt: get_chart(db, day, lt) for lt in API_LISTS}
    charts = {lt: c for lt, c in charts.items() if c is not None}
    if not charts:
        failed_at = _failed_run_days(db, s).get(day)
        if failed_at is None:
            return None
        return {
            "date": day.isoformat(),
            "captured_at": failed_at.isoformat(),
            "status": "failed",
            "tv": [],
            "movie": [],
        }
    captured = max(as_utc(c.created_at) for c in charts.values())
    return {
        "date": day.isoformat(),
        "captured_at": captured.isoformat(),
        "status": "ok" if len(charts) == len(API_LISTS) else "partial",
        **{API_LISTS[lt]: _rows(db, charts[lt]) if lt in charts else [] for lt in API_LISTS},
    }


@router.get("/latest")
def latest(db: DB, s: Conf):
    """The most recent day that has a saved TV or movie Top 10."""
    day = db.scalar(select(func.max(Chart.date)).where(Chart.list_type.in_(API_LISTS)))
    payload = day_payload(db, s, day) if day else None
    if payload is None:
        raise HTTPException(404, "No data yet")
    return payload


@router.get("/day/{day}")
def one_day(day: str, db: DB, s: Conf):
    try:
        d = date.fromisoformat(day)
    except ValueError as exc:
        raise HTTPException(400, f"Not a date: {day!r} (use YYYY-MM-DD)") from exc
    payload = day_payload(db, s, d)
    if payload is None:
        raise HTTPException(404, f"No Top 10 saved for {d.isoformat()}")
    return payload


@router.get("/days")
def days(db: DB, s: Conf):
    """Every date with data or a failed run, oldest first, with its status."""
    have: dict[date, set[str]] = {}
    for d, lt in db.execute(
        select(Chart.date, Chart.list_type).where(Chart.list_type.in_(API_LISTS))
    ).all():
        have.setdefault(d, set()).add(lt)
    failed = _failed_run_days(db, s)
    out = []
    for d in sorted(set(have) | set(failed)):
        lists = have.get(d, set())
        status = "ok" if len(lists) == len(API_LISTS) else "partial" if lists else "failed"
        out.append({"date": d.isoformat(), "status": status})
    latest_day = max(have, default=None)
    return {"days": out, "latest": latest_day.isoformat() if latest_day else None}


@router.get("/title/{title_id}")
def title(title_id: int, db: DB):
    t = db.get(Title, title_id)
    if t is None:
        raise HTTPException(404, "Title not found")
    history = [
        {"date": d.isoformat(), "type": API_LISTS[lt], "rank": r}
        for d, lt, r in db.execute(
            select(Chart.date, Chart.list_type, ChartEntry.rank)
            .join(Chart, Chart.id == ChartEntry.chart_id)
            .where(ChartEntry.title_id == title_id, Chart.list_type.in_(API_LISTS))
            .order_by(Chart.date, Chart.list_type)
        ).all()
    ]
    name, season = split_season(t.name)
    return {
        "title_id": t.id,
        "title": name,
        "type": API_TYPE.get(t.type),
        "season": season,
        "first_seen": history[0]["date"] if history else None,
        "last_seen": history[-1]["date"] if history else None,
        "days_in_top10": len({h["date"] for h in history}),
        "days_at_1": len({h["date"] for h in history if h["rank"] == 1}),
        "best_rank": min((h["rank"] for h in history), default=None),
        "history": history,
    }


@router.api_route(
    "/{rest:path}",
    methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    include_in_schema=False,
)
def not_found(rest: str):
    """Catch-all so unknown /api/v1/* paths are also behind the token (401 before 404)."""
    raise HTTPException(404, "Not found")
