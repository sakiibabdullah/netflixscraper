# Netflix US Top 10 Tracker

A small personal app that reads the **daily** Netflix United States Top 10 (TV shows, movies and the
combined "Top 10 on Netflix" row when the home page shows it) from your logged-in Netflix account
once a day, stores it in PostgreSQL and shows the history on a simple website.

- Collector: Playwright (headless Chromium) + APScheduler, runs daily at 10:00 America/New_York.
- Website: FastAPI + Jinja2, server-rendered, mobile-friendly, no JavaScript.
- E-mail: failure alerts and an optional daily summary.

Design notes: [docs/PLAN.md](docs/PLAN.md). Every judgement call: [docs/DECISIONS.md](docs/DECISIONS.md).

## Pages

| URL | What |
| --- | --- |
| `/` | latest date: both lists (plus combined), rank-change arrows, NEW badges, previous/next links |
| `/date/YYYY-MM-DD` | any past date |
| `/title/{id}` | days in Top 10, best rank, first/last seen, full history |
| `/runs` | last 30 collector runs with status and errors |
| `/api/top10/latest`, `/api/top10/YYYY-MM-DD` | JSON |
| `/health` | JSON health check (503 if the database is down) |
| `/healthz` | `{"status": "ok", "last_successful_run": "YYYY-MM-DD", ...}` |
| `/api/v1/latest`, `/api/v1/day/YYYY-MM-DD`, `/api/v1/days`, `/api/v1/title/{id}` | internal JSON API for EdgeFront; needs header `X-Internal-Token` = `EDGEFRONT_INTERNAL_TOKEN` (401 otherwise). Titles and ranks only. |

Every page shows **"Last successful update: …"**.

## Commands

```
python -m top10 collect       # run once now
python -m top10 schedule      # start the daily scheduler (what the collector container runs)
python -m top10 devseed       # 30 days of fake sample data (--days N); never overwrites real days
python -m top10 login-test    # log in only (or reuse the session), pick the profile, save the session
python -m top10 mail-test     # send a test e-mail and check the IMAP login (no Netflix)
python -m top10 web           # website on http://127.0.0.1:8000
python -m top10 migrate       # create/upgrade the database schema
```

## 1. Try it locally with fake data (no Netflix needed)

```bash
python3.12 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
export DATABASE_URL=sqlite:///./data/dev.db      # or a PostgreSQL URL, see below
mkdir -p data
python -m top10 migrate
python -m top10 devseed
python -m top10 web                               # open http://127.0.0.1:8000
```

With PostgreSQL instead of SQLite:

```bash
docker compose up -d db                           # needs .env with POSTGRES_PASSWORD / DB_RO_PASSWORD
export DATABASE_URL=postgresql+psycopg://top10:<POSTGRES_PASSWORD>@localhost:5432/top10
```
(the db service does not publish its port by default; add `ports: ["127.0.0.1:5432:5432"]` to it
for local work, or run the commands inside the containers as shown below.)

Tests and lint:

```bash
pytest
ruff check . && ruff format --check .
```

The tests never touch Netflix, your mailbox or the network: they use the saved HTML pages in
`tests/fixtures/`, a fake Playwright page, fake IMAP/SMTP servers and SQLite.

## 2. Fill in `.env`

```bash
cp .env.example .env
chmod 600 .env
```

Every variable has a comment in `.env.example`. The important ones:

| Variable | Notes |
| --- | --- |
| `NETFLIX_EMAIL`, `NETFLIX_PASSWORD` | your Netflix login. Leave `NETFLIX_PASSWORD` empty to sign in with the e-mailed code only (needs the mail settings below). |
| `NETFLIX_PROFILE` | exact profile name to open (case-insensitive) |
| `MAIL_IMAP_HOST`, `MAIL_SMTP_HOST`, `MAIL_SMTP_PORT` | e.g. Gmail: `imap.gmail.com`, `smtp.gmail.com`, `587` |
| `MAIL_USER`, `MAIL_APP_PASSWORD` | mailbox login; use an **app password** (Gmail: Google Account → Security → 2-Step Verification → App passwords). IMAP must be enabled. |
| `ALERT_TO` | where alerts/summaries go |
| `DAILY_SUMMARY` | `true` to get the lists every day |
| `POSTGRES_PASSWORD`, `DB_RO_PASSWORD` | database owner / website read-only user. Use letters and digits only (they go into a URL). |
| `SITE_URL` | optional, for links in e-mails |

`.env`, `data/` (session, login state, debug dumps) are in `.gitignore`. Never commit them.

## 3. Run with Docker Compose

```bash
docker compose up -d --build
docker compose logs -f collector
```

Services:
- `db` – PostgreSQL 16. On first start `docker/db-init/01-readonly-user.sh` creates the read-only
  user `top10_ro` (only runs when the volume is created; to change `DB_RO_PASSWORD` later run
  `ALTER ROLE top10_ro PASSWORD '…'` in psql).
- `collector` – runs `migrate`, then the daily scheduler. Gets `.env`, stores the session in `./data`.
- `web` – the website on http://127.0.0.1:8000, connected as `top10_ro`. It does **not** receive
  `.env`, so it never sees Netflix or mail credentials.

Sample data inside Docker: `docker compose run --rm collector python -m top10 devseed`.

## 4. Test the real login and e-mail (do this once, yourself)

1. Fill `.env` (step 2). Make sure the Netflix account's country is the United States.
2. Check e-mail first (does not touch Netflix, changes no mail):
   ```bash
   docker compose run --rm collector python -m top10 mail-test
   ```
   You should receive "[Top 10] Test e-mail" and see `IMAP: login OK`.
3. Log in once and save the session:
   ```bash
   docker compose run --rm collector python -m top10 login-test
   ```
   - If Netflix e-mails a sign-in code, the tool reads it from your inbox (newest unread message
     from netflix.com in the last 10 minutes, polled every 10 s for up to 2 minutes) and marks it
     read. Leave that e-mail unread if you watch the inbox at the same time.
   - On success you see `Login test OK (logged in)` and `data/session.json` exists.
   - Running `login-test` again should say `reused the saved session`.
4. Run one real collection and check the website:
   ```bash
   docker compose run --rm collector python -m top10 collect
   ```
5. Optional: to watch the browser, run locally (not in Docker) with `HEADLESS=false`:
   ```bash
   pip install -r requirements.txt && playwright install chromium
   HEADLESS=false DATA_DIR=./data python -m top10 login-test
   ```

### One login per day

To avoid locking the account the collector makes **at most one login attempt per day** (date in
`TIMEZONE`, stored in `data/login_state.json`) and never retries a failed login. If a login failed
and you fixed the cause (wrong password, captcha solved in a normal browser…), delete
`data/login_state.json` to allow another attempt today. The saved session is reused every day; a
new login only happens when Netflix has expired it.

### When something unexpected happens

Captcha, an unknown page, an account/plan page, a missing profile, or Top 10 rows that cannot be
found: the run stops immediately, saves `screenshot.png`, `page.html` and `reason.txt` to
`data/debug/<timestamp>/`, records the failure on `/runs` and e-mails you.

## 5. Updating selectors when Netflix changes its pages

All Netflix-specific selectors, URLs and row-header patterns are in **`top10/selectors.py`**.
The parser code in `top10/parsers.py` uses only those names.

1. Open the newest `data/debug/<timestamp>/page.html` (or save the page from your own browser:
   right-click → Save as → "Webpage, HTML only", while logged in).
2. Find the Top 10 row and compare its markup with the selectors:
   - `ROW` – one row of title cards (`div.lolomoRow` today)
   - `ROW_HEADER` – where the row title text is ("Top 10 TV Shows in the U.S. Today")
   - `ROW_PATTERNS` – regexes that map header text to shows / movies / combined
   - `ROW_ITEM`, `ITEM_INDEX_RE`, `ITEM_LINK`, `ITEM_FALLBACK_TEXT` – the cards, their position and name
   - login / code / profile / captcha selectors further down
3. Replace the matching file in `tests/fixtures/` with the real page (remove anything personal),
   adjust the expected titles in `tests/test_parsers.py`, and run `pytest tests/test_parsers.py`
   until it passes.
4. `python -m top10 collect` again.

The fixtures in this repo were written by hand to match the Netflix markup as last known; expect
small selector fixes the first time you run against the real site.

## Safety

- Credentials only come from environment variables / `.env`; settings hold them as `SecretStr`.
- Logs never contain passwords, sign-in codes or cookies; e-mail addresses are masked (`j***@example.com`).
- The collector only reads: it opens the login page, the home page, the TV Shows and Movies pages,
  clicks the login form, the profile tile and row "next" arrows. It never opens account, plan or
  payment pages (it stops if it lands on one), never edits profiles, and blocks all video/audio
  requests and `/watch/` pages at the network level so nothing can play.
- At most one run at a time (file lock), a few seconds between actions, no parallel requests.

## Project layout

```
top10/            settings, models, repository, parsers, selectors, browser, mailcode,
                  notify, ranking, collector, scheduler, devseed, web/
alembic/          migrations
docker/db-init/   read-only database user
tests/            pytest suite + HTML/e-mail fixtures
```
