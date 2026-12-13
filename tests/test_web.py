from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from top10.devseed import seed
from top10.models import Title
from top10.settings import Settings, get_settings
from top10.web.app import app, get_db

END = date(2026, 12, 8)


@pytest.fixture
def client(engine):
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as s:
        seed(s, days=30, end=END)
        s.commit()

    def _db():
        s = factory()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_settings] = lambda: Settings(_env_file=None)
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture
def empty_client(engine):
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    app.dependency_overrides[get_db] = lambda: factory()
    app.dependency_overrides[get_settings] = lambda: Settings(_env_file=None)
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_home_shows_latest(client):
    r = client.get("/")
    assert r.status_code == 200
    html = r.text
    assert "Tuesday, December 8, 2026" in html
    assert "TV Shows" in html and "Movies" in html and "Top 10 on Netflix" in html
    assert 'href="/date/2026-12-07"' in html  # previous-day link
    assert "Last successful update:" in html and "EST" in html
    assert html.count('class="rank"') == 30
    assert "/static/style.css" in html


def test_date_page_and_nav(client):
    r = client.get("/date/2026-11-20")
    assert r.status_code == 200
    assert 'href="/date/2026-11-19"' in r.text and 'href="/date/2026-11-21"' in r.text


def test_first_day_has_no_arrows_and_later_has_badges(client):
    first = client.get("/date/2026-11-09").text
    assert 'class="chg up"' not in first and first.count('class="chg new"') == 1  # legend only
    assert 'rel="prev"' not in first
    later = "".join(client.get(f"/date/2026-11-{d}").text for d in range(10, 30))
    assert 'class="chg up"' in later and 'class="chg down"' in later
    assert later.count('class="chg new"') > 20


def test_missing_and_bad_dates(client):
    assert client.get("/date/2020-01-01").status_code == 404
    r = client.get("/date/not-a-date")
    assert r.status_code == 404 and "YYYY-MM-DD" in r.text
    r = client.get("/date", params={"d": "2026-12-01"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/date/2026-12-01"


def test_title_page(client, engine):
    with sessionmaker(bind=engine)() as s:
        t = s.query(Title).filter(Title.last_seen == END).first()
        tid, name = t.id, t.name
    r = client.get(f"/title/{tid}")
    assert r.status_code == 200
    assert name in r.text and "Days in Top 10" in r.text and "Best rank" in r.text
    assert "First seen" in r.text and "Last seen" in r.text and "2026-12-08" in r.text
    assert client.get("/title/999999").status_code == 404


def test_runs_page(client):
    r = client.get("/runs")
    assert r.status_code == 200
    assert r.text.count('class="status success"') >= 25
    assert "sample failure" in r.text


def test_api_latest_and_date(client):
    r = client.get("/api/top10/latest")
    assert r.status_code == 200
    data = r.json()
    assert data["date"] == "2026-12-08"
    assert set(data["lists"]) == {"shows", "movies", "combined"}
    first = data["lists"]["shows"][0]
    assert first["rank"] == 1 and {
        "name",
        "type",
        "title_id",
        "prev_rank",
        "change",
        "arrow",
    } <= set(first)
    assert data["previous_date"] == "2026-12-07" and data["next_date"] is None
    assert client.get("/api/top10/2026-12-01").json()["date"] == "2026-12-01"
    r = client.get("/api/top10/1999-01-01")
    assert r.status_code == 404 and "detail" in r.json()


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok" and r.json()["latest_date"] == "2026-12-08"


def test_empty_database(empty_client):
    r = empty_client.get("/")
    assert r.status_code == 200 and "No data yet" in r.text and "never" in r.text
    assert empty_client.get("/api/top10/latest").status_code == 404
    assert empty_client.get("/health").json()["last_successful_update"] is None


def test_devseed_does_not_overwrite(engine):
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as s:
        assert seed(s, days=5, end=END) == 15
        s.commit()
        assert seed(s, days=10, end=END) == 15  # only the 5 missing days


def test_public_site_hides_run_errors(client):
    app.dependency_overrides[get_settings] = lambda: Settings(_env_file=None, public_site=True)
    r = client.get("/runs")
    assert r.status_code == 200
    assert r.text.count('class="status success"') >= 25  # runs are still listed
    assert "sample failure" not in r.text and "debug:" not in r.text
    assert "Could not read the Top 10 this time" in r.text
