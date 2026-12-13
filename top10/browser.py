"""Playwright side: session reuse, login (with e-mailed sign-in code), profile pick, reading rows.

Safety rules enforced here:
- read only: we only open /login, /browse and the two genre pages and click the login form,
  the profile tile and row "next" arrows. Video/audio requests are blocked at network level.
- at most one login attempt per calendar day (LoginGuard), never retried.
- captcha / unknown / account pages -> stop, save screenshot + HTML, raise.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import random
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Any, Protocol

from top10 import selectors as S
from top10.logging_utils import redact
from top10.parsers import (
    PageState,
    Top10Row,
    classify_page,
    login_error_text,
    merge_rows,
    parse_top10_rows,
    profile_targets,
)
from top10.settings import Settings

log = logging.getLogger(__name__)

REQUIRED_LISTS = ("shows", "movies")
MAX_SCROLLS = 10
MAX_NEXT_CLICKS = 3


# ------------------------------------------------------------------ errors


class CollectorError(RuntimeError):
    """A run failure with a human readable reason (goes into the alert e-mail)."""

    def __init__(self, reason: str, debug_path: Path | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.debug_path = debug_path


class UnexpectedPageError(CollectorError):
    """Captcha, unknown page, account page... we stop and save debug files."""


class LoginFailedError(CollectorError):
    pass


class LoginLimitError(CollectorError):
    """A login was already attempted today; refusing to try again."""


class RowsNotFoundError(CollectorError):
    pass


# --------------------------------------------------------------- page API


class PageLike(Protocol):  # the subset of playwright.async_api.Page we use
    @property
    def url(self) -> str: ...
    async def goto(self, url: str, **kw: Any) -> Any: ...
    async def content(self) -> str: ...
    async def fill(self, selector: str, value: str, **kw: Any) -> None: ...
    async def click(self, selector: str, **kw: Any) -> None: ...
    async def evaluate(self, expression: str, arg: Any = None) -> Any: ...
    async def screenshot(self, **kw: Any) -> bytes: ...


class ContextLike(Protocol):
    async def storage_state(self, **kw: Any) -> Any: ...


# ------------------------------------------------------------ login guard


class LoginGuard:
    """Remembers the date of the last login attempt in DATA_DIR/login_state.json."""

    def __init__(self, path: Path, today: Callable[[], date]) -> None:
        self.path = path
        self.today = today

    def last_attempt(self) -> date | None:
        try:
            return date.fromisoformat(json.loads(self.path.read_text())["last_login_attempt"])
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def allowed(self) -> bool:
        return self.last_attempt() != self.today()

    def record(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({"last_login_attempt": self.today().isoformat()}))


# -------------------------------------------------------------- the client

CodeFetcher = Callable[[], str]  # blocking; run in a thread


class NetflixClient:
    def __init__(
        self,
        settings: Settings,
        page: PageLike,
        context: ContextLike,
        *,
        code_fetcher: CodeFetcher,
        guard: LoginGuard | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.s = settings
        self.page = page
        self.context = context
        self.code_fetcher = code_fetcher
        self.guard = guard or LoginGuard(settings.login_state_path, settings.today)
        self._sleep = sleep
        self.did_login = False

    # -- small helpers ---------------------------------------------------
    async def pause(self, factor: float = 1.0) -> None:
        lo, hi = self.s.action_delay_min, max(self.s.action_delay_min, self.s.action_delay_max)
        await self._sleep(random.uniform(lo, hi) * factor)

    async def goto(self, url: str) -> None:
        log.info("Opening %s", url)
        await self.page.goto(url, wait_until="domcontentloaded")
        await self.pause()

    async def state(self) -> tuple[PageState, str]:
        """Classify the current page; give a slow page up to two more chances."""
        html = ""
        st = PageState.UNKNOWN
        for attempt in range(3):
            html = await self.page.content()
            st = classify_page(html, self.page.url)
            if st != PageState.UNKNOWN:
                break
            if attempt < 2:
                await self.pause()
        return st, html

    async def save_debug(self, reason: str) -> Path:
        """Screenshot + HTML + reason into DATA_DIR/debug/<timestamp>/."""
        ts = datetime.now(self.s.tz).strftime("%Y%m%d-%H%M%S")
        path = self.s.debug_dir / ts
        n = 1
        while path.exists():
            n += 1
            path = self.s.debug_dir / f"{ts}-{n}"
        path.mkdir(parents=True, exist_ok=True)
        try:
            await self.page.screenshot(path=str(path / "screenshot.png"), full_page=True)
        except Exception as exc:  # noqa: BLE001
            log.warning("Could not take screenshot: %s", exc)
        try:
            (path / "page.html").write_text(await self.page.content(), encoding="utf-8")
        except Exception as exc:  # noqa: BLE001
            log.warning("Could not save page HTML: %s", exc)
        (path / "reason.txt").write_text(
            f"url: {self.page.url}\nreason: {redact(reason, self.s.secret_values())}\n",
            encoding="utf-8",
        )
        log.warning("Saved debug files to %s", path)
        return path

    async def stop(self, reason: str, cls: type[CollectorError] = UnexpectedPageError) -> None:
        debug = await self.save_debug(reason)
        raise cls(reason, debug)

    async def save_session(self) -> None:
        path = self.s.session_path
        path.parent.mkdir(parents=True, exist_ok=True)
        await self.context.storage_state(path=str(path))
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        log.info("Browser session saved")

    async def wait_for_manual_login(self, timeout_s: float = 600, poll_s: float = 3) -> bool:
        """Open the login page and wait while a HUMAN signs in; then save the session.

        Clicks and types nothing. Returns False if a saved session was already valid.
        """
        await self.goto(S.BROWSE_URL)
        if classify_page(await self.page.content(), self.page.url) == PageState.BROWSE:
            await self.save_session()
            return False
        if "/login" not in self.page.url.lower():
            await self.goto(S.LOGIN_URL)
        print(
            "Sign in to Netflix in the browser window (e-mail, then the code Netflix sends you).\n"
            "If Netflix asks 'Who's watching?', click your profile. Waiting until the home page "
            f"appears (up to {int(timeout_s // 60)} min)..."
        )
        waited = 0.0
        while waited < timeout_s:
            await self._sleep(poll_s)
            waited += poll_s
            try:
                html = await self.page.content()
            except Exception as exc:  # noqa: BLE001 - page navigating, or window closed
                if "closed" in str(exc).lower():
                    raise LoginFailedError(
                        "The browser window was closed before the login finished"
                    ) from exc
                continue
            if classify_page(html, self.page.url) == PageState.BROWSE:
                await self.save_session()
                log.info("Manual login finished")
                return True
        raise LoginFailedError(
            f"Nobody reached the Netflix home page within {int(timeout_s // 60)} minutes"
        )

    async def _stop_on_bad_state(self, st: PageState, where: str) -> None:
        if st == PageState.CAPTCHA:
            await self.stop(f"Netflix showed a captcha ({where}); stopped without retrying")
        if st == PageState.FORBIDDEN:
            await self.stop(f"Landed on an account/plan page ({where}); stopped")
        if st == PageState.UNKNOWN:
            await self.stop(f"Unexpected page ({where}): {self.page.url}")

    # -- session / login -------------------------------------------------
    async def ensure_logged_in(self) -> None:
        """Open /browse with the saved session; log in only if the session expired."""
        await self.goto(S.BROWSE_URL)
        st, _ = await self.state()
        if st in (PageState.LOGIN, PageState.CODE):
            log.info("No valid saved session - logging in")
            await self.login()
            return
        await self._stop_on_bad_state(st, "opening home page")
        if st == PageState.PROFILE_GATE:
            await self.choose_profile()
        log.info("Reused saved session")
        await self.save_session()  # refresh cookies

    async def login(self) -> None:
        if not self.s.netflix_email:
            raise LoginFailedError("NETFLIX_EMAIL is not set")
        # No password -> sign in with the code Netflix e-mails (read from the inbox via IMAP).
        use_password = bool(self.s.netflix_password.get_secret_value())
        if not use_password and not (self.s.mail_imap_host and self.s.mail_user):
            raise LoginFailedError(
                "NETFLIX_PASSWORD is empty, so the login needs the e-mailed sign-in code, "
                "but MAIL_IMAP_HOST / MAIL_USER are not set"
            )
        if not self.guard.allowed():
            raise LoginLimitError(
                "A Netflix login was already attempted today; not trying again until tomorrow "
                "to avoid locking the account (delete DATA_DIR/login_state.json to override)."
            )
        self.guard.record()
        self.did_login = True

        st, html = await self.state()
        if st != PageState.LOGIN or "/login" not in self.page.url.lower():
            await self.goto(S.LOGIN_URL)
            st, html = await self.state()
        await self._stop_on_bad_state(st, "login page")

        # Without a password we never type one; treat that step as done.
        password_done = not use_password
        code_done = False
        if st == PageState.LOGIN:
            await self.page.fill(S.LOGIN_EMAIL_INPUT, self.s.netflix_email)
            await self.pause(0.5)
            if not password_done:
                password_done = await self._fill_password_if_present(html)
            if not password_done and _has(html, S.LOGIN_USE_PASSWORD):
                await self.page.click(S.LOGIN_USE_PASSWORD)
                await self.pause()
                password_done = await self._fill_password_if_present(await self.page.content())
            await self.page.click(S.LOGIN_SUBMIT)
            await self.pause(1.5)

        for _step in range(6):
            st, html = await self.state()
            if st in (PageState.BROWSE, PageState.PROFILE_GATE):
                break
            await self._stop_on_bad_state(st, "during login")
            if st == PageState.CODE:
                if code_done:
                    await self.stop("Netflix did not accept the sign-in code", LoginFailedError)
                await self._enter_code()
                code_done = True
                continue
            # still on the login form
            error = login_error_text(html)
            if error:
                await self.stop(f"Netflix rejected the login: {error}", LoginFailedError)
            if not password_done and _has(html, S.LOGIN_PASSWORD_INPUT):
                password_done = await self._fill_password_if_present(html)
                await self.page.click(S.LOGIN_SUBMIT)
                await self.pause(1.5)
                continue
            await self.pause()
        else:
            await self.stop("Login did not reach the home page", LoginFailedError)

        if st == PageState.PROFILE_GATE:
            await self.choose_profile()
        await self.save_session()
        log.info("Logged in as %s", self.s.netflix_email)

    async def _fill_password_if_present(self, html: str) -> bool:
        if not _has(html, S.LOGIN_PASSWORD_INPUT):
            return False
        await self.page.fill(S.LOGIN_PASSWORD_INPUT, self.s.netflix_password.get_secret_value())
        await self.pause(0.5)
        return True

    async def _enter_code(self) -> None:
        log.info("Netflix asked for a sign-in code; waiting for the e-mail")
        try:
            code = await asyncio.to_thread(self.code_fetcher)
        except Exception as exc:  # noqa: BLE001
            await self.stop(f"Could not get the sign-in code: {exc}", LoginFailedError)
        await self.page.fill(S.CODE_INPUT, code)
        await self.pause(0.5)
        await self.page.click(S.CODE_SUBMIT)
        await self.pause(1.5)

    async def choose_profile(self) -> None:
        html = await self.page.content()
        wanted = self.s.netflix_profile.strip()
        targets = profile_targets(html)
        names = [n for n, _ in targets]
        match = next(((n, sel) for n, sel in targets if n.casefold() == wanted.casefold()), None)
        if not wanted or match is None:
            await self.stop(
                f"Profile {wanted!r} not found on the profile page (found: {', '.join(names)})"
            )
        name, selector = match
        log.info("Choosing profile %r", name)
        await self.page.click(selector or S.PROFILE_LINK_BY_NAME.format(name=json.dumps(name)))
        await self.pause(1.5)
        st, _ = await self.state()
        if st != PageState.BROWSE:
            await self._stop_on_bad_state(st, "after choosing profile")
            await self.stop(f"Profile page did not open the home page (state: {st})")

    # -- reading rows ----------------------------------------------------
    async def _parse_now(self, rows: dict[str, Top10Row], wanted: set[str]) -> None:
        found = parse_top10_rows(await self.page.content())
        for list_type, row in found.items():
            if list_type in wanted:
                rows[list_type] = merge_rows(rows.get(list_type), row)

    async def _collect_here(self, rows: dict[str, Top10Row], wanted: set[str]) -> None:
        """Scroll the current page (rows load lazily) and complete partial rows."""
        await self._parse_now(rows, wanted)
        for _ in range(MAX_SCROLLS):
            if all(rows.get(w) is not None and rows[w].complete for w in wanted):
                break
            at_bottom = await self.page.evaluate(
                "() => { window.scrollBy(0, Math.round(window.innerHeight * 0.8));"
                " return window.innerHeight + window.scrollY >= document.body.scrollHeight - 5; }"
            )
            await self.pause()
            await self._parse_now(rows, wanted)
            if at_bottom:
                break
        for list_type in wanted:
            row = rows.get(list_type)
            clicks = 0
            while row is not None and not row.complete and clicks < MAX_NEXT_CLICKS:
                if not row.container_id:
                    break
                clicks += 1
                log.info("Row %s has %d/10 titles, showing more", list_type, len(row.items))
                try:
                    await self.page.click(f"#{row.container_id} {S.ROW_NEXT_HANDLE}")
                except Exception as exc:  # noqa: BLE001
                    log.warning("Could not click 'next' on %s row: %s", list_type, exc)
                    break
                await self.pause()
                await self._parse_now(rows, {list_type})
                row = rows.get(list_type)

    async def read_rows(self) -> dict[str, Top10Row]:
        """Read the Top 10 rows: home page first, then TV Shows / Movies pages if needed."""
        rows: dict[str, Top10Row] = {}
        st, _ = await self.state()
        if st != PageState.BROWSE or "/browse/genre" in self.page.url:
            await self.goto(S.BROWSE_URL)
            st, _ = await self.state()
        await self._stop_on_bad_state(st, "home page")
        if st != PageState.BROWSE:
            await self.stop(f"Expected the home page, got {st}")
        await self._collect_here(rows, {"shows", "movies", "combined"})

        for list_type, url in (("shows", S.TV_SHOWS_URL), ("movies", S.MOVIES_URL)):
            if rows.get(list_type) is not None and rows[list_type].complete:
                continue
            log.info("%s row not complete on home page; opening %s", list_type, url)
            await self.goto(url)
            st, _ = await self.state()
            await self._stop_on_bad_state(st, f"{list_type} page")
            # a fresh read on the dedicated page replaces the partial home row
            fresh: dict[str, Top10Row] = {}
            await self._collect_here(fresh, {list_type})
            if fresh.get(list_type) is not None:
                rows[list_type] = merge_rows(
                    fresh[list_type], rows.get(list_type) or fresh[list_type]
                )

        missing = [lt for lt in REQUIRED_LISTS if rows.get(lt) is None]
        if missing:
            await self.stop(f"Top 10 row(s) not found: {', '.join(missing)}", RowsNotFoundError)
        return rows


def _has(html: str, selector: str) -> bool:
    from bs4 import BeautifulSoup

    return BeautifulSoup(html, "html.parser").select_one(selector) is not None


# ---------------------------------------------------------- real browser


@asynccontextmanager
async def open_browser(settings: Settings) -> AsyncIterator[tuple[Any, Any]]:
    """Launch headless Chromium with the saved session (if any). Yields (context, page)."""
    from playwright.async_api import async_playwright

    settings.data_dir.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(settings.data_dir, 0o700)
    except OSError:
        pass
    async with async_playwright() as pw:
        # Small /dev/shm on hosted containers (e.g. Railway) crashes Chromium without this flag.
        browser = await pw.chromium.launch(
            headless=settings.headless, args=["--disable-dev-shm-usage"]
        )
        try:
            version = browser.version
            kwargs: dict[str, Any] = {
                "locale": "en-US",
                "timezone_id": settings.timezone,
                "viewport": {"width": 1440, "height": 900},
                "user_agent": (
                    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
                    f"Chrome/{version} Safari/537.36"
                ),
            }
            if settings.session_path.exists():
                kwargs["storage_state"] = str(settings.session_path)
            context = await browser.new_context(**kwargs)
            context.set_default_timeout(30_000)

            async def _route(route: Any) -> None:
                # never download/play video or audio
                if (
                    route.request.resource_type == "media"
                    or "/watch/" in route.request.url
                    and (route.request.resource_type == "document")
                ):
                    await route.abort()
                else:
                    await route.continue_()

            await context.route("**/*", _route)
            page = await context.new_page()
            yield context, page
            await context.close()
        finally:
            await browser.close()


Runner = Callable[[NetflixClient], Awaitable[Any]]


async def with_client(
    settings: Settings, code_fetcher: CodeFetcher, fn: Runner
) -> tuple[Any, bool]:
    """Open the real browser, build a client, run fn(client). Returns (result, did_login)."""
    async with open_browser(settings) as (context, page):
        client = NetflixClient(settings, page, context, code_fetcher=code_fetcher)
        try:
            result = await fn(client)
        except CollectorError:
            raise
        except Exception as exc:
            debug = await client.save_debug(f"{type(exc).__name__}: {exc}")
            raise CollectorError(f"{type(exc).__name__}: {exc}", debug) from exc
        return result, client.did_login
