"""Command line: python -m top10 {collect,schedule,devseed,login-test,mail-test,web,migrate}."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from functools import partial

from top10.logging_utils import setup_logging
from top10.settings import Settings, get_settings

log = logging.getLogger("top10")


def cmd_collect(s: Settings, _args: argparse.Namespace) -> int:
    from top10.collector import AlreadyRunningError, collect
    from top10.db import get_sessionmaker

    try:
        run = asyncio.run(collect(s, get_sessionmaker(s.database_url)))
    except AlreadyRunningError as exc:
        log.error("%s", exc)
        return 2
    print(f"Run {run.id}: {run.status}" + (f" - {run.error}" if run.error else ""))
    return 0 if run.status == "success" else 1


def cmd_schedule(s: Settings, _args: argparse.Namespace) -> int:
    from top10.scheduler import start

    start(s)
    return 0


def cmd_devseed(s: Settings, args: argparse.Namespace) -> int:
    from top10.db import session_scope
    from top10.devseed import seed

    with session_scope(s.database_url) as session:
        n = seed(session, days=args.days, end=s.today())
    print(f"Seeded {n} charts ({args.days} days of fake data).")
    return 0


def cmd_login_test(s: Settings, _args: argparse.Namespace) -> int:
    """Log in (or reuse the session), pick the profile, save the session. Reads nothing else."""
    from top10.browser import CollectorError, NetflixClient, with_client
    from top10.mailcode import wait_for_signin_code

    async def _work(client: NetflixClient) -> None:
        await client.ensure_logged_in()

    try:
        _, did_login = asyncio.run(with_client(s, partial(wait_for_signin_code, s), _work))
    except CollectorError as exc:
        print(f"Login test FAILED: {exc.reason}")
        if exc.debug_path:
            print(f"Debug files: {exc.debug_path}")
        return 1
    how = "logged in" if did_login else "reused the saved session"
    print(f"Login test OK ({how}). Session saved to {s.session_path}")
    return 0


def cmd_manual_login(s: Settings, args: argparse.Namespace) -> int:
    """Open a visible browser; YOU sign in; the session is saved to DATA_DIR/session.json."""
    from top10.browser import CollectorError, NetflixClient, with_client

    def _no_code() -> str:
        raise RuntimeError("manual login: you type the code yourself")

    async def _work(client: NetflixClient) -> bool:
        return await client.wait_for_manual_login(timeout_s=args.minutes * 60)

    visible = s.model_copy(update={"headless": False})
    try:
        (logged_in, _) = asyncio.run(with_client(visible, _no_code, _work))
    except CollectorError as exc:
        print(f"Manual login FAILED: {exc.reason}")
        return 1
    how = "signed in" if logged_in else "the saved session was still valid"
    print(f"Manual login OK ({how}). Session saved to {s.session_path.resolve()}")
    print(
        "Upload that file to the server's /data folder (Railway: collector -> Console -> Upload)."
    )
    return 0


def cmd_mail_test(s: Settings, _args: argparse.Namespace) -> int:
    """Send a test e-mail and check the IMAP login. Does not touch Netflix or change any mail."""
    from top10.mailcode import check_imap
    from top10.notify import send_email

    ok = True
    if send_email(
        s,
        "[Top 10] Test e-mail",
        "SMTP settings work. This is a test from the "
        "Netflix Top 10 Tracker (python -m top10 mail-test).",
    ):
        print("SMTP: test e-mail sent")
    else:
        print("SMTP: FAILED (see log above)")
        ok = False
    try:
        print(f"IMAP: login OK, {check_imap(s)} unread message(s) in INBOX")
    except Exception as exc:  # noqa: BLE001
        print(f"IMAP: FAILED - {exc}")
        ok = False
    return 0 if ok else 1


def cmd_web(s: Settings, args: argparse.Namespace) -> int:
    import uvicorn

    uvicorn.run("top10.web.app:app", host=args.host, port=args.port, proxy_headers=True)
    return 0


def cmd_migrate(s: Settings, _args: argparse.Namespace) -> int:
    from pathlib import Path

    from alembic import command
    from alembic.config import Config

    ini = Path(__file__).resolve().parent.parent / "alembic.ini"
    cfg = Config(str(ini))
    cfg.set_main_option("sqlalchemy.url", s.database_url.replace("%", "%%"))
    command.upgrade(cfg, "head")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m top10", description="Netflix US Top 10 tracker")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("collect", help="run the collector once now")
    sub.add_parser("schedule", help="start the daily scheduler")
    d = sub.add_parser("devseed", help="fill the database with fake sample data")
    d.add_argument("--days", type=int, default=30)
    sub.add_parser("login-test", help="log in only and save the browser session")
    ml = sub.add_parser(
        "manual-login", help="open a browser, sign in yourself, save the session (no automation)"
    )
    ml.add_argument("--minutes", type=int, default=10, help="how long to wait (default 10)")
    sub.add_parser("mail-test", help="send a test e-mail and check the IMAP login")
    w = sub.add_parser("web", help="run the website (uvicorn)")
    w.add_argument("--host", default="127.0.0.1")
    w.add_argument("--port", type=int, default=8000)
    sub.add_parser("migrate", help="create/upgrade the database schema (alembic upgrade head)")
    args = p.parse_args(argv)

    s = get_settings()
    setup_logging(s.log_level, s.secret_values())
    handler = {
        "collect": cmd_collect,
        "schedule": cmd_schedule,
        "devseed": cmd_devseed,
        "login-test": cmd_login_test,
        "manual-login": cmd_manual_login,
        "mail-test": cmd_mail_test,
        "web": cmd_web,
        "migrate": cmd_migrate,
    }[args.cmd]
    return handler(s, args)


if __name__ == "__main__":
    sys.exit(main())
