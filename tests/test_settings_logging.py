import logging

import pytest

from top10.logging_utils import RedactingFilter, mask_email, redact
from top10.settings import Settings


def test_settings_defaults_and_empty_env(monkeypatch):
    monkeypatch.setenv("MAIL_SMTP_PORT", "")  # empty values from .env.example are ignored
    s = Settings(_env_file=None)
    assert s.collect_time == "10:00"
    assert s.timezone == "America/New_York"
    assert s.mail_smtp_port == 587
    assert s.daily_summary is False
    assert s.run_time.hour == 10


def test_settings_secrets_hidden(monkeypatch):
    monkeypatch.setenv("NETFLIX_PASSWORD", "hunter22")
    s = Settings(_env_file=None)
    assert "hunter22" not in repr(s)
    assert s.secret_values() == ["hunter22"]


def test_bad_time_rejected(monkeypatch):
    monkeypatch.setenv("COLLECT_TIME", "25:00")
    with pytest.raises(ValueError):
        Settings(_env_file=None)


def test_mask_email():
    assert mask_email("login as john.doe@example.com now") == "login as j***@example.com now"


def test_redact_secret():
    assert redact("pw=hunter22 user a@b.io", ["hunter22"]) == "pw=*** user a***@b.io"


def test_filter_redacts_args():
    f = RedactingFilter(["s3cret"])
    rec = logging.LogRecord(
        "x", logging.INFO, "f", 1, "user %s pw %s", ("me@x.com", "s3cret"), None
    )
    f.filter(rec)
    assert rec.getMessage() == "user m***@x.com pw ***"


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        (
            "postgresql://u:p@db.railway.internal:5432/railway",
            "postgresql+psycopg://u:p@db.railway.internal:5432/railway",
        ),
        ("postgres://u:p@host:5432/db", "postgresql+psycopg://u:p@host:5432/db"),
        ("postgresql+psycopg://u:p@host/db", "postgresql+psycopg://u:p@host/db"),
        ("sqlite:///./data/top10.db", "sqlite:///./data/top10.db"),
    ],
)
def test_database_url_uses_psycopg3(given, expected):
    assert Settings(_env_file=None, database_url=given).database_url == expected
