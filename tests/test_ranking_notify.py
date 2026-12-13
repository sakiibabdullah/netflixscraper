from datetime import UTC, date, datetime

from tests.fakes import FakeSMTP
from top10 import notify
from top10.ranking import compare, ranked_chart, ranked_day
from top10.repository import EntryIn, save_chart
from top10.settings import Settings

D1, D2, D4 = date(2026, 12, 1), date(2026, 12, 2), date(2026, 12, 4)


def entries(names):
    return [EntryIn(i + 1, n) for i, n in enumerate(names)]


BASE = [f"T{i}" for i in range(10)]


def test_compare_logic():
    out = compare([(1, 10), (2, 11), (3, 12), (4, 99)], [(1, 11), (2, 10), (3, 12), (9, 13)])
    assert out[10] == (2, "up", 1)
    assert out[11] == (1, "down", -1)
    assert out[12] == (3, "same", 0)
    assert out[99] == (None, "new", 0)
    assert compare([(1, 10)], None)[10] == (None, None, 0)


def test_ranked_chart_vs_previous_and_gap(session):
    save_chart(session, D1, "shows", entries(BASE))
    day2 = ["T3", "T0", "T1", "T2", "NEWBIE", "T5", "T6", "T7", "T8", "T4"]
    save_chart(session, D2, "shows", entries(day2))
    # D3 missing; D4 compared with D2
    save_chart(session, D4, "shows", entries(day2))
    session.commit()
    first = ranked_chart(session, D1, "shows")
    assert all(e.change is None and e.arrow == "" for e in first)
    r = {e.name: e for e in ranked_chart(session, D2, "shows")}
    assert r["T3"].change == "up" and r["T3"].delta == 3 and r["T3"].arrow == "▲3"
    assert r["T0"].arrow == "▼1"
    assert r["NEWBIE"].change == "new" and r["NEWBIE"].arrow == "NEW"
    assert r["T5"].arrow == "="
    assert r["T4"].prev_rank == 5 and r["T4"].arrow == "▼5"
    assert all(e.change == "same" for e in ranked_chart(session, D4, "shows"))
    assert ranked_chart(session, D4, "movies") is None
    assert list(ranked_day(session, D2)) == ["shows"]


def settings(**kw):
    base = dict(
        _env_file=None,
        mail_smtp_host="smtp.example.com",
        mail_user="me@example.com",
        mail_app_password="app-pw-xyz",
        alert_to="me@example.com",
        netflix_password="Sup3r-Secret-Pw",
        site_url="http://top10.local",
    )
    base.update(kw)
    return Settings(**base)


def body(msg):
    part = msg.get_body(("plain",))
    return part.get_content()


def test_failure_alert_email():
    FakeSMTP.sent.clear()
    ok = notify.failure_alert(
        settings(),
        "Netflix showed a captcha (password Sup3r-Secret-Pw)",
        "/data/debug/x",
        datetime(2026, 12, 8, 15, 0, tzinfo=UTC),
        None,
        smtp_factory=FakeSMTP,
    )
    assert ok
    msg = FakeSMTP.sent[-1]
    assert msg["To"] == "me@example.com"
    assert "Collection failed" in msg["Subject"]
    text = body(msg)
    assert "captcha" in text and "/data/debug/x" in text and "never" in text
    assert "2026-12-08 10:00 EST" in text
    assert "Sup3r-Secret-Pw" not in text and "Sup3r-Secret-Pw" not in msg["Subject"]
    assert "http://top10.local/runs" in text


def test_daily_summary_email(session):
    save_chart(session, D1, "shows", entries(BASE))
    save_chart(session, D2, "shows", entries(["NEWBIE"] + BASE[:9]))
    save_chart(session, D2, "movies", entries([f"M{i}" for i in range(10)]))
    session.commit()
    FakeSMTP.sent.clear()
    assert notify.daily_summary(settings(), D2, ranked_day(session, D2), smtp_factory=FakeSMTP)
    msg = FakeSMTP.sent[-1]
    assert "#1 TV Shows: NEWBIE" in msg["Subject"] and "#1 Movies: M0" in msg["Subject"]
    text = body(msg)
    assert " 1. NEWBIE  NEW" in text
    assert " 2. T0  ▼1" in text
    html = msg.get_body(("html",)).get_content()
    assert "NEWBIE" in html and "/date/2026-12-02" in html


def test_email_not_configured_returns_false():
    assert notify.send_email(Settings(_env_file=None), "x", "y") is False


def test_smtp_error_is_swallowed():
    class Boom(FakeSMTP):
        def login(self, user, password):
            raise OSError("connection refused")

    assert notify.send_email(settings(), "x", "y", smtp_factory=Boom) is False
