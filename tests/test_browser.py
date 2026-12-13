from datetime import date

import pytest
from pydantic import SecretStr

from tests.fakes import FakeContext, FakePage, no_sleep
from top10 import selectors as S
from top10.browser import (
    LoginFailedError,
    LoginGuard,
    LoginLimitError,
    NetflixClient,
    RowsNotFoundError,
    UnexpectedPageError,
)
from top10.settings import Settings

TODAY = date(2026, 12, 8)
PASSWORD = "Sup3r-Secret-Pw"
HOME = "https://www.netflix.com/browse"
LOGIN = "https://www.netflix.com/login"


@pytest.fixture
def settings(tmp_path):
    return Settings(
        _env_file=None,
        netflix_email="viewer@example.com",
        netflix_password=PASSWORD,
        netflix_profile="Shahid",
        data_dir=tmp_path / "data",
        action_delay_min=0,
        action_delay_max=0,
    )


def make_client(settings, page, code="4817", guard_today=TODAY):
    calls = []

    def fetch_code():
        calls.append(1)
        if isinstance(code, Exception):
            raise code
        return code

    client = NetflixClient(
        settings,
        page,
        FakeContext(),
        code_fetcher=fetch_code,
        guard=LoginGuard(settings.login_state_path, lambda: guard_today),
        sleep=no_sleep,
    )
    client.code_calls = calls
    return client


def to_profile_gate(page):
    page.show(HOME, "profile_gate.html")


def to_home(page):
    page.show(HOME, "home.html")


# ------------------------------------------------------------- session reuse


async def test_session_reuse_with_profile_gate(settings):
    page = FakePage(routes={HOME: (HOME, "profile_gate.html")}, on_click={"profile-link": to_home})
    client = make_client(settings, page)
    await client.ensure_logged_in()
    assert not client.did_login
    assert page.fills == []
    assert any('"Shahid"' in c for c in page.clicks)
    assert settings.session_path.exists()
    assert not settings.login_state_path.exists()  # no login attempt recorded


async def test_session_reuse_direct_home(settings):
    page = FakePage(routes={HOME: (HOME, "home.html")})
    client = make_client(settings, page)
    await client.ensure_logged_in()
    assert not client.did_login and page.clicks == []


# -------------------------------------------------------------- full login


async def test_expired_session_logs_in(settings):
    page = FakePage(
        routes={HOME: (LOGIN + "?nextpage=%2Fbrowse", "login.html")},
        on_click={"login-submit-button": to_profile_gate, "profile-link": to_home},
    )
    client = make_client(settings, page)
    await client.ensure_logged_in()
    assert client.did_login
    assert (S.LOGIN_EMAIL_INPUT, "viewer@example.com") in page.fills
    assert (S.LOGIN_PASSWORD_INPUT, PASSWORD) in page.fills
    assert client.code_calls == []
    assert settings.session_path.exists()
    assert LoginGuard(settings.login_state_path, lambda: TODAY).last_attempt() == TODAY


async def test_login_with_emailed_code(settings):
    def to_code(p):
        p.show(LOGIN, "code.html")

    page = FakePage(
        routes={HOME: (LOGIN, "login.html")},
        on_click={
            "login-submit-button": to_code,
            "otp-submit-button": to_profile_gate,
            "profile-link": to_home,
        },
    )
    client = make_client(settings, page, code="4817")
    await client.ensure_logged_in()
    assert client.code_calls == [1]
    assert (S.CODE_INPUT, "4817") in page.fills
    assert settings.session_path.exists()


async def test_email_first_flow_uses_password_toggle(settings):
    def to_password(p):
        p.show(LOGIN, "login.html")

    page = FakePage(
        routes={HOME: (LOGIN, "login_email_first.html")},
        on_click={"login-toggle-button": to_password, "login-submit-button": to_home},
    )
    client = make_client(settings, page)
    await client.ensure_logged_in()
    assert page.clicks[0] == S.LOGIN_USE_PASSWORD
    assert (S.LOGIN_PASSWORD_INPUT, PASSWORD) in page.fills


def code_only(settings, **extra):
    return settings.model_copy(
        update={
            "netflix_password": SecretStr(""),
            "mail_imap_host": "imap.example.com",
            "mail_user": "viewer@example.com",
            **extra,
        }
    )


@pytest.mark.parametrize("fixture", ["login_email_first.html", "login.html"])
async def test_code_only_login_without_password(settings, fixture):
    s = code_only(settings)

    def to_code(p):
        p.show(LOGIN, "code.html")

    page = FakePage(
        routes={HOME: (LOGIN, fixture)},
        on_click={
            "login-submit-button": to_code,
            "otp-submit-button": to_profile_gate,
            "profile-link": to_home,
        },
    )
    client = make_client(s, page, code="4817")
    await client.ensure_logged_in()
    assert S.LOGIN_USE_PASSWORD not in page.clicks
    assert not any(sel == S.LOGIN_PASSWORD_INPUT for sel, _ in page.fills)
    assert (S.LOGIN_EMAIL_INPUT, "viewer@example.com") in page.fills
    assert client.code_calls == [1]
    assert (S.CODE_INPUT, "4817") in page.fills
    assert s.session_path.exists()


async def test_code_only_login_needs_mailbox(settings):
    s = code_only(settings, mail_imap_host="")
    page = FakePage(routes={HOME: (LOGIN, "login_email_first.html")})
    client = make_client(s, page)
    with pytest.raises(LoginFailedError, match="MAIL_IMAP_HOST"):
        await client.ensure_logged_in()
    assert page.fills == []
    assert not s.login_state_path.exists()  # no login attempt used up


async def test_captcha_stops_and_saves_debug(settings):
    def to_captcha(p):
        p.show(LOGIN, "captcha.html")

    page = FakePage(
        routes={HOME: (LOGIN, "login.html")}, on_click={"login-submit-button": to_captcha}
    )
    client = make_client(settings, page)
    with pytest.raises(UnexpectedPageError) as exc:
        await client.ensure_logged_in()
    assert "captcha" in exc.value.reason
    debug = exc.value.debug_path
    assert debug.parent == settings.debug_dir
    assert (debug / "screenshot.png").exists()
    assert "recaptcha" in (debug / "page.html").read_text()
    reason = (debug / "reason.txt").read_text()
    assert PASSWORD not in reason
    assert not settings.session_path.exists()
    # only one submit: no retry
    assert page.clicks.count(S.LOGIN_SUBMIT) == 1


async def test_captcha_on_home_page_with_saved_session(settings):
    page = FakePage(routes={HOME: (HOME, "captcha.html")})
    client = make_client(settings, page)
    with pytest.raises(UnexpectedPageError):
        await client.ensure_logged_in()
    assert page.fills == []


async def test_only_one_login_attempt_per_day(settings):
    LoginGuard(settings.login_state_path, lambda: TODAY).record()
    page = FakePage(routes={HOME: (LOGIN, "login.html")})
    client = make_client(settings, page)
    with pytest.raises(LoginLimitError):
        await client.ensure_logged_in()
    assert page.fills == [] and page.clicks == []


async def test_login_allowed_again_next_day(settings):
    LoginGuard(settings.login_state_path, lambda: date(2026, 12, 7)).record()
    page = FakePage(routes={HOME: (LOGIN, "login.html")}, on_click={"login-submit-button": to_home})
    client = make_client(settings, page)
    await client.ensure_logged_in()
    assert client.did_login


async def test_wrong_password_fails_without_retry(settings):
    def to_error(p):
        p.show(LOGIN, "login_error.html")

    page = FakePage(
        routes={HOME: (LOGIN, "login.html")}, on_click={"login-submit-button": to_error}
    )
    client = make_client(settings, page)
    with pytest.raises(LoginFailedError) as exc:
        await client.ensure_logged_in()
    assert "Incorrect password" in exc.value.reason
    assert page.clicks.count(S.LOGIN_SUBMIT) == 1


async def test_code_not_received(settings):
    def to_code(p):
        p.show(LOGIN, "code.html")

    page = FakePage(routes={HOME: (LOGIN, "login.html")}, on_click={"login-submit-button": to_code})
    client = make_client(settings, page, code=RuntimeError("no code within 120 s"))
    with pytest.raises(LoginFailedError) as exc:
        await client.ensure_logged_in()
    assert "sign-in code" in exc.value.reason
    assert exc.value.debug_path is not None


async def test_profile_missing(settings):
    settings.netflix_profile = "Nobody"
    page = FakePage(routes={HOME: (HOME, "profile_gate.html")})
    client = make_client(settings, page)
    with pytest.raises(UnexpectedPageError) as exc:
        await client.ensure_logged_in()
    assert "Shahid, Guest, Kids" in exc.value.reason


# ------------------------------------------------------------------- rows


async def test_read_rows_home_with_next_click(settings):
    def movies_next(p):
        p.show(HOME, "home_movies_next.html")

    page = FakePage(
        routes={HOME: (HOME, "home.html")}, on_click={"#row-3 span.handleNext": movies_next}
    )
    page.show(HOME, "home.html")
    client = make_client(settings, page)
    rows = await client.read_rows()
    assert rows["shows"].complete and rows["movies"].complete and rows["combined"].complete
    assert page.clicks == ["#row-3 span.handleNext"]
    assert page.visited == []  # never left the home page


async def test_read_rows_falls_back_to_genre_pages(settings):
    page = FakePage(
        routes={
            HOME: (HOME, "home_no_top10.html"),
            S.TV_SHOWS_URL: (S.TV_SHOWS_URL, "tv_shows.html"),
            S.MOVIES_URL: (S.MOVIES_URL, "movies.html"),
        }
    )
    page.show(HOME, "home_no_top10.html")
    client = make_client(settings, page)
    rows = await client.read_rows()
    assert set(rows) == {"shows", "movies"}
    assert rows["shows"].items[0].name == "Squid Game"
    assert rows["movies"].items[9].name == "Rebel Ridge"
    assert page.visited == [S.TV_SHOWS_URL, S.MOVIES_URL]


async def test_read_rows_not_found(settings):
    page = FakePage(
        routes={
            HOME: (HOME, "home_no_top10.html"),
            S.TV_SHOWS_URL: (S.TV_SHOWS_URL, "home_no_top10.html"),
            S.MOVIES_URL: (S.MOVIES_URL, "movies.html"),
        }
    )
    page.show(HOME, "home_no_top10.html")
    client = make_client(settings, page)
    with pytest.raises(RowsNotFoundError) as exc:
        await client.read_rows()
    assert "shows" in exc.value.reason
    assert (exc.value.debug_path / "page.html").exists()


async def test_no_secrets_in_logs(settings, caplog):
    import logging

    def to_code(p):
        p.show(LOGIN, "code.html")

    caplog.set_level(logging.DEBUG)
    page = FakePage(
        routes={HOME: (LOGIN, "login.html")},
        on_click={"login-submit-button": to_code, "otp-submit-button": to_home},
    )
    client = make_client(settings, page, code="4817")
    await client.ensure_logged_in()
    assert caplog.text  # something was logged
    assert PASSWORD not in caplog.text and "4817" not in caplog.text
    assert "cookies" not in caplog.text


# ------------------------------------------------------------ manual login


def manual_client(settings, page, on_poll=None):
    polls = []

    async def sleep(seconds):
        if not seconds:  # the 0-second pause after opening a page (delays are 0 in tests)
            return
        polls.append(1)
        if on_poll:
            on_poll(page, len(polls))

    client = NetflixClient(
        settings,
        page,
        FakeContext(),
        code_fetcher=lambda: (_ for _ in ()).throw(AssertionError("no code fetching")),
        guard=LoginGuard(settings.login_state_path, lambda: TODAY),
        sleep=sleep,
    )
    return client, polls


async def test_manual_login_waits_for_human_then_saves(settings):
    page = FakePage(routes={HOME: (LOGIN, "login_email_first.html")})

    def human(p, n):  # the person signs in; home page appears on the 6th check
        if n == 6:
            p.show(HOME, "home.html")

    client, polls = manual_client(settings, page, human)
    assert await client.wait_for_manual_login(timeout_s=60, poll_s=3) is True
    assert page.fills == [] and page.clicks == []  # the app typed and clicked nothing
    assert settings.session_path.exists()
    assert not settings.login_state_path.exists()  # not counted as an automated attempt


async def test_manual_login_already_logged_in(settings):
    page = FakePage(routes={HOME: (HOME, "home.html")})
    client, _ = manual_client(settings, page)
    assert await client.wait_for_manual_login(timeout_s=60) is False
    assert settings.session_path.exists()


async def test_manual_login_ignores_captcha_and_profile_gate_until_home(settings):
    page = FakePage(routes={HOME: (LOGIN, "login.html")})

    def human(p, n):
        if n == 2:
            p.show(LOGIN, "captcha.html")  # a person can solve this themselves
        elif n == 4:
            p.show(HOME, "profile_gate.html")
        elif n == 6:
            p.show(HOME, "home.html")

    client, polls = manual_client(settings, page, human)
    assert await client.wait_for_manual_login(timeout_s=60, poll_s=3) is True
    assert len(polls) == 6 and page.clicks == []


async def test_manual_login_times_out(settings):
    page = FakePage(routes={HOME: (LOGIN, "login.html")})
    client, polls = manual_client(settings, page)
    with pytest.raises(LoginFailedError, match="within 1 minutes"):
        await client.wait_for_manual_login(timeout_s=60, poll_s=3)
    assert len(polls) == 20 and not settings.session_path.exists()


async def test_manual_login_window_closed(settings):
    page = FakePage(routes={HOME: (LOGIN, "login.html")})

    async def closed():
        raise RuntimeError("Target page, context or browser has been closed")

    client, _ = manual_client(settings, page, lambda p, n: setattr(p, "content", closed))
    with pytest.raises(LoginFailedError, match="closed"):
        await client.wait_for_manual_login(timeout_s=60, poll_s=3)


# ---------------------------------------- current "Who's watching?" layout (Dec 2026)

TILE = "button[data-uia='profile-selector+tile-AAA111TESTPROFILE']"


async def test_session_reuse_with_new_profile_gate(settings):
    page = FakePage(
        routes={HOME: (HOME, "profile_gate_v2.html")},
        on_click={"profile-selector+tile-AAA111TESTPROFILE": to_home},
    )
    client = make_client(settings, page)
    await client.ensure_logged_in()
    assert not client.did_login
    assert page.clicks == [TILE]  # exactly our profile's tile, nothing else
    assert page.fills == []


async def test_new_profile_gate_matches_name_case_insensitively(settings):
    s = settings.model_copy(update={"netflix_profile": "  SHAHID "})
    page = FakePage(
        routes={HOME: (HOME, "profile_gate_v2.html")},
        on_click={"profile-selector+tile-AAA111TESTPROFILE": to_home},
    )
    await make_client(s, page).ensure_logged_in()
    assert page.clicks == [TILE]


async def test_new_profile_gate_unknown_profile_stops(settings):
    s = settings.model_copy(update={"netflix_profile": "Somebody Else"})
    page = FakePage(routes={HOME: (HOME, "profile_gate_v2.html")})
    with pytest.raises(UnexpectedPageError, match="found: Shahid, Kids"):
        await make_client(s, page).ensure_logged_in()
    assert page.clicks == []
