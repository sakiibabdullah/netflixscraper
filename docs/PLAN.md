# Plan: Netflix US Top 10 Tracker

Goal: once a day read the US Top 10 rows (TV shows, movies, combined if shown) from the
logged-in Netflix home page, store them in PostgreSQL and show the history on a small website.

## Components (package `top10/`)
- `settings.py` - pydantic-settings, all credentials from env.
- `models.py`, `db.py`, `repository.py`, `alembic/` - schema + idempotent `save_chart`.
- `selectors.py` - every CSS selector / header regex for Netflix pages (one place to fix).
- `parsers.py` - pure functions: HTML -> Top 10 rows; HTML -> page state (login, code, captcha...).
- `browser.py` - Playwright: session reuse, login, sign-in code, profile pick, read rows, debug dumps.
- `mailcode.py` - IMAP sign-in code reader. `notify.py` - SMTP alerts + daily summary.
- `collector.py` - one run: run record, browse, parse, save, alert. `scheduler.py` - APScheduler.
- `ranking.py` - rank change / NEW logic shared by web and email.
- `web/` - FastAPI + Jinja2 pages and JSON API. `devseed.py` - 30 days of fake data.
- `__main__.py` - CLI: collect, schedule, devseed, login-test, web.

## Steps (commit after each)
1. Plan, skeleton, .gitignore, .env.example, settings.
2. Models, migration, idempotent save.
3. Row parsers + fixtures + tests.
4. Playwright login/profile/session + IMAP code, mocked tests.
5. Collector, scheduler, run records, alerts, summary.
6. Website + JSON API + devseed.
7. Docker Compose + README.

## Testing
No live access: saved HTML fixtures, fake Playwright page, fake IMAP/SMTP, SQLite for unit tests.

## To-do
- [x] 1 skeleton
- [x] 2 database
- [x] 3 parsers
- [x] 4 login
- [x] 5 collector
- [x] 6 website
- [x] 7 docker/readme
