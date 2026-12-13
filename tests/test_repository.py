from datetime import date

import pytest
from sqlalchemy import func, select

from top10.models import Chart, ChartEntry, Title
from top10.repository import (
    ChartValidationError,
    EntryIn,
    get_chart,
    neighbour_dates,
    save_chart,
    title_stats,
)

D1, D2, D3 = date(2026, 12, 1), date(2026, 12, 2), date(2026, 12, 3)


def ten(prefix="Show", start=0, with_ids=True):
    return [
        EntryIn(
            rank=i + 1,
            name=f"{prefix} {start + i}",
            netflix_id=str(8000 + start + i) if with_ids else None,
        )
        for i in range(10)
    ]


def test_save_creates_chart_and_titles(session):
    chart = save_chart(session, D1, "shows", ten())
    session.commit()
    assert chart.id
    assert session.scalar(select(func.count(Title.id))) == 10
    c = get_chart(session, D1, "shows")
    assert [e.rank for e in c.entries] == list(range(1, 11))
    assert c.entries[0].title.name == "Show 0"
    assert c.entries[0].title.type == "show"
    assert c.entries[0].title.first_seen == D1 == c.entries[0].title.last_seen


def test_save_is_idempotent(session):
    save_chart(session, D1, "shows", ten())
    save_chart(session, D1, "shows", ten())
    session.commit()
    assert session.scalar(select(func.count(Chart.id))) == 1
    assert session.scalar(select(func.count(ChartEntry.id))) == 10
    assert session.scalar(select(func.count(Title.id))) == 10


def test_rerun_same_day_replaces_entries(session):
    save_chart(session, D1, "shows", ten())
    changed = ten()
    changed[9] = EntryIn(10, "Brand New", netflix_id="9999")
    save_chart(session, D1, "shows", changed)
    session.commit()
    names = [e.title.name for e in get_chart(session, D1, "shows").entries]
    assert names[-1] == "Brand New"
    assert session.scalar(select(func.count(ChartEntry.id))) == 10


@pytest.mark.parametrize("n", [0, 9, 11])
def test_reject_wrong_count(session, n):
    entries = [EntryIn(i + 1, f"T{i}") for i in range(n)]
    with pytest.raises(ChartValidationError):
        save_chart(session, D1, "movies", entries)


def test_reject_duplicate_ranks_and_titles(session):
    e = ten()
    e[1] = EntryIn(1, "X", netflix_id="1")
    with pytest.raises(ChartValidationError):
        save_chart(session, D1, "movies", e)
    e = ten(with_ids=False)
    e[1] = EntryIn(2, "show 0")  # same title as rank 1, different case
    with pytest.raises(ChartValidationError):
        save_chart(session, D1, "movies", e)


def test_reject_bad_list_type(session):
    with pytest.raises(ChartValidationError):
        save_chart(session, D1, "weekly", ten())


def test_first_last_seen_and_stats(session):
    save_chart(session, D1, "shows", ten())
    save_chart(
        session,
        D3,
        "shows",
        list(
            reversed(
                [EntryIn(10 - i, e.name, netflix_id=e.netflix_id) for i, e in enumerate(ten())]
            )
        ),
    )
    session.commit()
    t = session.scalar(select(Title).where(Title.name == "Show 9"))
    assert (t.first_seen, t.last_seen) == (D1, D3)
    stats = title_stats(session, t.id)
    assert stats.days_in_top10 == 2
    assert stats.best_rank == 1
    assert stats.history[0][0] == D3
    assert neighbour_dates(session, D3) == (D1, None)
    assert neighbour_dates(session, D2) == (D1, D3)


def test_title_matching_without_ids_and_combined_type(session):
    save_chart(session, D1, "shows", ten("Show", with_ids=False))
    save_chart(session, D1, "movies", ten("Movie", with_ids=False))
    combined = [
        EntryIn(i + 1, n)
        for i, n in enumerate(
            [
                "Show 0",
                "Movie 0",
                "Show 1",
                "Movie 1",
                "Show 2",
                "Movie 2",
                "Show 3",
                "Movie 3",
                "Show 4",
                "Only Combined",
            ]
        )
    ]
    save_chart(session, D1, "combined", combined)
    session.commit()
    assert session.scalar(select(func.count(Title.id))) == 21
    c = get_chart(session, D1, "combined")
    assert c.entries[1].title.type == "movie"
    assert c.entries[9].title.type == "unknown"
    # later learned as a show -> type upgraded, same row reused
    e = ten("Show", with_ids=False)
    e[9] = EntryIn(10, "Only Combined", type="show")
    save_chart(session, D2, "shows", e)
    session.commit()
    t = session.scalar(select(Title).where(Title.name == "Only Combined"))
    assert t.type == "show"
    assert session.scalar(select(func.count(Title.id))) == 21


def test_netflix_id_added_later(session):
    save_chart(session, D1, "movies", ten("Movie", with_ids=False))
    save_chart(session, D2, "movies", ten("Movie"))
    session.commit()
    assert session.scalar(select(func.count(Title.id))) == 10
    assert session.scalar(select(Title.netflix_id).where(Title.name == "Movie 3")) == "8003"
