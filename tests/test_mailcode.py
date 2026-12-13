import email
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import pytest

from tests.fakes import FakeIMAP
from tests.helpers import FIXTURES
from top10.mailcode import SignInCodeError, extract_code, find_code_once, wait_for_signin_code
from top10.settings import Settings

NOW = datetime(2026, 12, 8, 15, 5, tzinfo=UTC)
SAMPLE = (FIXTURES / "netflix_code_email.eml").read_bytes()  # sent 15:02:11 UTC


def mail(
    sender="Netflix <info@account.netflix.com>",
    sent=NOW - timedelta(minutes=1),
    body="Enter this code to sign in\n\n1234\n",
):
    return (
        f"From: {sender}\nTo: me@example.com\nSubject: Your sign-in code\n"
        f"Date: {format_datetime(sent)}\nContent-Type: text/plain\n\n{body}"
    ).encode()


def test_extract_code_from_sample_email():
    assert extract_code(email.message_from_bytes(SAMPLE)) == "4817"


def test_extract_code_html_only():
    raw = (
        b"From: info@account.netflix.com\nContent-Type: text/html\n\n"
        b"<table><tr><td>Enter this code to sign in</td></tr><tr><td>9071</td></tr></table>"
    )
    assert extract_code(email.message_from_bytes(raw)) == "9071"


def test_find_newest_unread_netflix_code_and_mark_read():
    imap = FakeIMAP(
        [
            {"raw": SAMPLE, "seen": False},
            {"raw": mail(sender="Promo <deals@shop.com>", body="code 5555"), "seen": False},
            {
                "raw": mail(
                    body="Enter this code to sign in\n\n2222", sent=NOW - timedelta(minutes=20)
                ),
                "seen": False,
            },
            {
                "raw": mail(
                    body="Enter this code to sign in\n\n3333", sent=NOW - timedelta(minutes=4)
                ),
                "seen": True,
            },
        ]
    )
    assert find_code_once(imap, NOW) == "4817"
    assert imap.stored == [(b"1", "+FLAGS", "\\Seen")]
    assert imap.messages[1]["seen"] is False  # other mails untouched


def test_newest_wins():
    imap = FakeIMAP(
        [
            {"raw": mail(body="code:\n1111", sent=NOW - timedelta(minutes=5)), "seen": False},
            {"raw": mail(body="code:\n2222", sent=NOW - timedelta(seconds=30)), "seen": False},
        ]
    )
    assert find_code_once(imap, NOW) == "2222"


def _settings():
    return Settings(
        _env_file=None,
        mail_imap_host="imap.example.com",
        mail_user="me@example.com",
        mail_app_password="app-pw-123",
    )


def test_wait_polls_until_code_arrives():
    messages = []
    imap = FakeIMAP(messages)
    sleeps = []

    def sleep(s):
        sleeps.append(s)
        if len(sleeps) == 3:  # e-mail arrives after 30 s
            messages.append({"raw": mail(), "seen": False})

    code = wait_for_signin_code(
        _settings(), imap_factory=lambda h, p: imap, clock=lambda: NOW, sleep=sleep
    )
    assert code == "1234"
    assert sleeps == [10, 10, 10]


def test_wait_gives_up_after_two_minutes():
    sleeps = []
    with pytest.raises(SignInCodeError, match="120"):
        wait_for_signin_code(
            _settings(),
            imap_factory=lambda h, p: FakeIMAP([]),
            clock=lambda: NOW,
            sleep=sleeps.append,
        )
    assert sum(sleeps) == 120 and len(sleeps) == 12


def test_imap_login_error():
    with pytest.raises(SignInCodeError, match="IMAP error"):
        wait_for_signin_code(
            _settings(),
            imap_factory=lambda h, p: FakeIMAP([], login_ok=False),
            clock=lambda: NOW,
            sleep=lambda s: None,
        )


def test_imap_not_configured():
    with pytest.raises(SignInCodeError, match="not configured"):
        wait_for_signin_code(Settings(_env_file=None))


def test_check_imap_counts_unread_without_changes():
    from top10.mailcode import check_imap

    imap = FakeIMAP([{"raw": SAMPLE, "seen": False}, {"raw": mail(), "seen": True}])
    assert check_imap(_settings(), imap_factory=lambda h, p: imap) == 1
    assert imap.stored == []
