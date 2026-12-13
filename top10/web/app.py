"""Website + JSON API (FastAPI, server-rendered Jinja2, no JavaScript build)."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import text
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException as StarletteHTTPException

from top10 import __version__
from top10.dates import fmt_date
from top10.models import as_utc
from top10.ranking import LIST_LABELS, ranked_day
from top10.repository import last_success, latest_date, neighbour_dates, recent_runs, title_stats
from top10.settings import Settings
from top10.web.api_v1 import router as api_v1_router
from top10.web.deps import DB, Conf, get_db

__all__ = ["app", "get_db"]

HERE = Path(__file__).parent

app = FastAPI(
    title="Netflix US Top 10 Tracker", version=__version__, docs_url="/api/docs", redoc_url=None
)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(directory=HERE / "templates")
templates.env.filters["fmt_date"] = fmt_date
app.include_router(api_v1_router)


def _local(dt: datetime | None, s: Settings) -> str:
    if dt is None:
        return "never"
    return as_utc(dt).astimezone(s.tz).strftime("%Y-%m-%d %H:%M %Z")


def _parse_day(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise HTTPException(404, f"Not a date: {value!r} (use YYYY-MM-DD)") from exc


def _render(request: Request, name: str, db: Session, s: Settings, status: int = 200, **ctx):
    ctx.update(
        last_update=_local(last_success(db), s),
        labels=LIST_LABELS,
        fmt_local=lambda dt: _local(dt, s),
    )
    return templates.TemplateResponse(request, name, ctx, status_code=status)


def _day_page(request: Request, db: Session, s: Settings, day: date | None, is_latest: bool):
    if day is None:
        return _render(request, "empty.html", db, s)
    lists = ranked_day(db, day)
    if not lists:
        prev, nxt = neighbour_dates(db, day)
        return _render(
            request,
            "day.html",
            db,
            s,
            status=404,
            day=day,
            lists={},
            prev=prev,
            next=nxt,
            is_latest=False,
        )
    prev, nxt = neighbour_dates(db, day)
    return _render(
        request, "day.html", db, s, day=day, lists=lists, prev=prev, next=nxt, is_latest=is_latest
    )


@app.get("/", response_class=HTMLResponse)
def home(request: Request, db: DB, s: Conf):
    return _day_page(request, db, s, latest_date(db), True)


@app.get("/date", include_in_schema=False)
def date_form(d: str = ""):
    """Target of the no-JS date picker form."""
    return RedirectResponse(f"/date/{d}" if d else "/", status_code=303)


@app.get("/date/{day}", response_class=HTMLResponse)
def day_page(day: str, request: Request, db: DB, s: Conf):
    d = _parse_day(day)
    return _day_page(request, db, s, d, d == latest_date(db))


@app.get("/title/{title_id}", response_class=HTMLResponse)
def title_page(title_id: int, request: Request, db: DB, s: Conf):
    stats = title_stats(db, title_id)
    if stats is None:
        raise HTTPException(404, "Title not found")
    return _render(request, "title.html", db, s, stats=stats)


@app.get("/runs", response_class=HTMLResponse)
def runs_page(request: Request, db: DB, s: Conf):
    return _render(
        request, "runs.html", db, s, runs=recent_runs(db, 30), show_errors=not s.public_site
    )


# ----------------------------------------------------------------- JSON API


def _day_json(db: Session, day: date) -> dict:
    lists = ranked_day(db, day)
    if not lists:
        raise HTTPException(404, f"No Top 10 saved for {day.isoformat()}")
    prev, nxt = neighbour_dates(db, day)
    return {
        "date": day.isoformat(),
        "previous_date": prev.isoformat() if prev else None,
        "next_date": nxt.isoformat() if nxt else None,
        "last_successful_update": (as_utc(ls).isoformat() if (ls := last_success(db)) else None),
        "lists": {lt: [e.as_dict() for e in entries] for lt, entries in lists.items()},
    }


@app.get("/api/top10/latest")
def api_latest(db: DB):
    day = latest_date(db)
    if day is None:
        raise HTTPException(404, "No data yet")
    return _day_json(db, day)


@app.get("/api/top10/{day}")
def api_day(day: str, db: DB):
    return _day_json(db, _parse_day(day))


@app.get("/health")
def health(db: DB, s: Conf):
    try:
        db.execute(text("SELECT 1"))
    except Exception as exc:  # noqa: BLE001
        detail = "unavailable" if s.public_site else str(exc)[:200]
        return JSONResponse({"status": "error", "database": detail}, status_code=503)
    ls = last_success(db)
    ld = latest_date(db)
    return {
        "status": "ok",
        "database": "ok",
        "latest_date": ld.isoformat() if ld else None,
        "last_successful_update": as_utc(ls).isoformat() if ls else None,
    }


@app.get("/healthz")
def healthz(db: DB, s: Conf):
    """For Railway / EdgeFront: the date of the last successful collector run (in TIMEZONE)."""
    try:
        ls = last_success(db)
    except Exception:  # noqa: BLE001
        return JSONResponse({"status": "error", "last_successful_run": None}, status_code=503)
    return {
        "status": "ok",
        "last_successful_run": as_utc(ls).astimezone(s.tz).date().isoformat() if ls else None,
        "last_successful_run_at": as_utc(ls).isoformat() if ls else None,
    }


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException):
    if request.url.path.startswith("/api/") or request.url.path in ("/health", "/healthz"):
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
    return templates.TemplateResponse(
        request,
        "error.html",
        {"status": exc.status_code, "detail": exc.detail, "last_update": None, "labels": {}},
        status_code=exc.status_code,
    )
