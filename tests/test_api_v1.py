from datetime import UTC, date, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from top10.devseed import seed
from top10.models import Run
from top10.repository import EntryIn, save_chart
from top10.settings import Settings, get_settings
from top10.web.api_v1 import split_season
from top10.web.app import app, get_db

TOKEN = "s3cret-token-for-tests"
AUTH = {"X-Internal-Token": TOKEN}
END = date(2026, 12, 8)
ROW_KEYS = {
    "rank",
    "title_id",
    "title",
    "type",
    "season",
    "rank_yesterday",
    "is_new",
    "days_in_top10",
    "days_at_1",
}


def _entries(names, type_):
    return [EntryIn(i + 1, n, type_) for i, n in enumerate(names)]


def _make_client(engine, token=TOKEN, fill=None):
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    if fill:
        with factory() as s:
            fill(s)
            s.commit()

    def _db():
        s = factory()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_settings] = lambda: Settings(
        _env_file=None, edgefront_internal_token=token
    )
    return TestClient(app)


@pytest.fixture
def client(engine):
    yield _make_client(engine, fill=lambda s: seed(s, days=30, end=END))
    app.dependency_overrides.clear()


@pytest.fixture
def small(engine):
    """3 hand-made days: 12-01 ok, 12-02 ok, 12-03 partial (TV only), 12-04 failed (no data)."""
    shows = [f"Show {i}" for i in range(1, 11)]
    movies = [f"Movie {i}" for i in range(1, 11)]

    def fill(s):
        save_chart(
            s, date(2026, 12, 1), "shows", _entries(["Big Show: Season 2", *shows[1:]], "show")
        )
        save_chart(s, date(2026, 12, 1), "movies", _entries(movies, "movie"))
        # day 2: Show 2 takes #1, "Brand New" enters at #10 (Show 10 drops out)
        day2 = ["Show 2", "Big Show: Season 2", *shows[2:9], "Brand New"]
        save_chart(s, date(2026, 12, 2), "shows", _entries(day2, "show"))
        save_chart(s, date(2026, 12, 2), "movies", _entries(movies, "movie"))
        save_chart(s, date(2026, 12, 3), "shows", _entries(day2, "show"))
        # 12-04 15:00 UTC = 10:00 New York
        s.add(
            Run(
                started_at=datetime(2026, 12, 4, 15, 0, tzinfo=UTC),
                finished_at=datetime(2026, 12, 4, 15, 2, tzinfo=UTC),
                status="failed",
                error="boom",
            )
        )
        s.add(
            Run(
                started_at=datetime(2026, 12, 3, 15, 0, tzinfo=UTC),
                finished_at=datetime(2026, 12, 3, 15, 1, tzinfo=UTC),
                status="success",
            )
        )

    yield _make_client(engine, fill=fill)
    app.dependency_overrides.clear()


# ------------------------------------------------------------------ token check

V1_PATHS = ["/api/v1/latest", "/api/v1/days", "/api/v1/day/2026-12-01", "/api/v1/title/1"]


@pytest.mark.parametrize("path", [*V1_PATHS, "/api/v1/no-such-route", "/api/v1/day/garbage"])
@pytest.mark.parametrize("headers", [{}, {"X-Internal-Token": "wrong"}, {"X-Internal-Token": ""}])
def test_v1_requires_token(client, path, headers):
    r = client.get(path, headers=headers)
    assert r.status_code == 401
    assert r.json() == {"detail": "Missing or invalid X-Internal-Token"}


def test_v1_wrong_method_without_token_is_401(client):
    assert client.post("/api/v1/latest").status_code == 401


def test_v1_refuses_everyone_when_token_not_configured(engine):
    c = _make_client(engine, token="")
    try:
        assert c.get("/api/v1/latest", headers={"X-Internal-Token": ""}).status_code == 401
        assert c.get("/api/v1/latest", headers=AUTH).status_code == 401
    finally:
        app.dependency_overrides.clear()


def test_token_is_case_sensitive_and_exact(client):
    assert (
        client.get("/api/v1/days", headers={"X-Internal-Token": TOKEN.upper()}).status_code == 401
    )
    assert client.get("/api/v1/days", headers={"X-Internal-Token": TOKEN + " "}).status_code == 401
    assert client.get("/api/v1/days", headers=AUTH).status_code == 200


def test_other_routes_need_no_token(client):
    assert client.get("/healthz").status_code == 200
    assert client.get("/").status_code == 200


# ------------------------------------------------------------------------- API


def test_latest(client):
    r = client.get("/api/v1/latest", headers=AUTH)
    assert r.status_code == 200
    d = r.json()
    assert set(d) == {"date", "captured_at", "status", "tv", "movie"}
    assert d["date"] == "2026-12-08" and d["status"] == "ok"
    assert datetime.fromisoformat(d["captured_at"]).utcoffset().total_seconds() == 0
    for key, type_ in (("tv", "tv"), ("movie", "movie")):
        rows = d[key]
        assert [x["rank"] for x in rows] == list(range(1, 11))
        for row in rows:
            assert set(row) == ROW_KEYS
            assert row["type"] == type_
            assert row["days_in_top10"] >= 1 and 0 <= row["days_at_1"] <= row["days_in_top10"]


def test_day_values(small):
    d1 = small.get("/api/v1/day/2026-12-01", headers=AUTH).json()
    assert d1["status"] == "ok"
    first = d1["tv"][0]
    assert first == {
        "rank": 1,
        "title_id": first["title_id"],
        "title": "Big Show",
        "type": "tv",
        "season": 2,
        "rank_yesterday": None,  # nothing before the first day
        "is_new": False,
        "days_in_top10": 1,
        "days_at_1": 1,
    }

    d2 = small.get("/api/v1/day/2026-12-02", headers=AUTH).json()
    by_title = {r["title"]: r for r in d2["tv"]}
    assert by_title["Show 2"]["rank"] == 1 and by_title["Show 2"]["rank_yesterday"] == 2
    assert by_title["Show 2"]["days_at_1"] == 1 and by_title["Show 2"]["days_in_top10"] == 2
    assert by_title["Big Show"]["rank_yesterday"] == 1 and by_title["Big Show"]["days_at_1"] == 1
    assert by_title["Brand New"]["is_new"] is True
    assert by_title["Brand New"]["rank_yesterday"] is None
    assert not any(r["is_new"] for t, r in by_title.items() if t != "Brand New")
    assert d2["movie"][0]["days_in_top10"] == 2 and d2["movie"][0]["days_at_1"] == 2


def test_partial_and_failed_days(small):
    d3 = small.get("/api/v1/day/2026-12-03", headers=AUTH).json()
    assert d3["status"] == "partial" and len(d3["tv"]) == 10 and d3["movie"] == []
    d4 = small.get("/api/v1/day/2026-12-04", headers=AUTH)
    assert d4.status_code == 200
    assert d4.json() == {
        "date": "2026-12-04",
        "captured_at": "2026-12-04T15:02:00+00:00",
        "status": "failed",
        "tv": [],
        "movie": [],
    }
    # latest = latest day with data, not the failed one
    assert small.get("/api/v1/latest", headers=AUTH).json()["date"] == "2026-12-03"


def test_days(small):
    d = small.get("/api/v1/days", headers=AUTH).json()
    assert d == {
        "days": [
            {"date": "2026-12-01", "status": "ok"},
            {"date": "2026-12-02", "status": "ok"},
            {"date": "2026-12-03", "status": "partial"},
            {"date": "2026-12-04", "status": "failed"},
        ],
        "latest": "2026-12-03",
    }


def test_bad_and_missing_days(small):
    r = small.get("/api/v1/day/2026-13-45", headers=AUTH)
    assert r.status_code == 400 and "YYYY-MM-DD" in r.json()["detail"]
    r = small.get("/api/v1/day/1999-01-01", headers=AUTH)
    assert r.status_code == 404 and r.json()["detail"]
    assert small.get("/api/v1/nope", headers=AUTH).status_code == 404


def test_title_history(small):
    tv = small.get("/api/v1/day/2026-12-02", headers=AUTH).json()["tv"]
    show2 = next(r for r in tv if r["title"] == "Show 2")
    t = small.get(f"/api/v1/title/{show2['title_id']}", headers=AUTH).json()
    assert t == {
        "title_id": show2["title_id"],
        "title": "Show 2",
        "type": "tv",
        "season": None,
        "first_seen": "2026-12-01",
        "last_seen": "2026-12-03",
        "days_in_top10": 3,
        "days_at_1": 2,
        "best_rank": 1,
        "history": [
            {"date": "2026-12-01", "type": "tv", "rank": 2},
            {"date": "2026-12-02", "type": "tv", "rank": 1},
            {"date": "2026-12-03", "type": "tv", "rank": 1},
        ],
    }
    assert small.get("/api/v1/title/999999", headers=AUTH).status_code == 404
    assert small.get("/api/v1/title/abc", headers=AUTH).status_code == 422


def test_empty_database(engine):
    c = _make_client(engine)
    try:
        assert c.get("/api/v1/latest", headers=AUTH).status_code == 404
        assert c.get("/api/v1/days", headers=AUTH).json() == {"days": [], "latest": None}
        assert c.get("/healthz").json()["last_successful_run"] is None
    finally:
        app.dependency_overrides.clear()


def test_no_images_or_urls_anywhere(client):
    """Titles and ranks only: nothing that looks like artwork, an image or a link."""
    bodies = [client.get(p, headers=AUTH).text for p in V1_PATHS]
    for body in bodies:
        low = body.lower()
        for bad in (
            "http",
            "://",
            ".jpg",
            ".png",
            ".webp",
            "image",
            "img",
            "logo",
            "artwork",
            "boxart",
        ):
            assert bad not in low, bad


def test_healthz(small):
    r = small.get("/healthz")
    assert r.status_code == 200
    assert r.json() == {
        "status": "ok",
        "last_successful_run": "2026-12-03",
        "last_successful_run_at": "2026-12-03T15:01:00+00:00",
    }


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Big Show: Season 2", ("Big Show", 2)),
        ("Big Show: series 10", ("Big Show", 10)),
        ("Big Show: Limited Series", ("Big Show: Limited Series", None)),
        ("Mission: Impossible", ("Mission: Impossible", None)),
        ("Plain Movie", ("Plain Movie", None)),
    ],
)
def test_split_season(name, expected):
    assert split_season(name) == expected


def test_web_binds_all_addresses():
    from pathlib import Path

    dockerfile = (Path(__file__).parent.parent / "Dockerfile.web").read_text(encoding="utf-8")
    assert "--host ::" in dockerfile
