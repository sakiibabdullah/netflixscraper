"""Fill the database with N days of fake (clearly made-up) Top 10 data for local development."""

from __future__ import annotations

import random
from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from top10.models import Chart, Run
from top10.repository import EntryIn, save_chart

FAKE_SHOWS = [
    "The Glass Harbor",
    "Midnight Cartographers",
    "Saltwater Kings",
    "Paper Crowns",
    "The Last Lighthouse",
    "Ember & Ash",
    "Signal Lost",
    "Quiet Street",
    "The Orchard Files",
    "Neon Monks",
    "Frostline",
    "House of Lanterns",
    "Running Tides",
    "The Undertow",
    "Copper Valley",
    "Wild Hearts Academy",
    "Northbound",
    "The Fifth Floor",
    "Velvet Heist",
    "Comet Kids",
    "Dust Devils",
    "The Inheritance Game",
    "Low Orbit",
    "Second Chances",
]
FAKE_MOVIES = [
    "Iron Meridian",
    "A Very Cozy Christmas",
    "The Long Fuse",
    "Moonlit Getaway",
    "Rogue Satellite",
    "Sugar Rush Wedding",
    "Deep Freeze",
    "The Getaway Driver",
    "Shadow Protocol",
    "Lucky Seven",
    "Little Big Bear",
    "Borrowed Time",
    "Night Shift",
    "The Paper Plane",
    "Thunder Road Trip",
    "Kitchen Confidential Too",
    "Harbor Lights",
    "Blackout City",
    "Snowed In Together",
    "The Quiet Agent",
    "Cosmic Pets",
    "Last Train Home",
    "Double Cross",
    "Summer of '89",
]


def _evolve(rng: random.Random, current: list[str], pool: list[str]) -> list[str]:
    nxt = current[:]
    # 0-3 titles drop out (more likely from the bottom), replaced by newcomers
    for _ in range(rng.choice([0, 1, 1, 2, 2, 3])):
        out_idx = min(9, int(rng.triangular(3, 10, 9)))
        candidates = [t for t in pool if t not in nxt]
        if candidates:
            nxt[out_idx] = rng.choice(candidates)
    # a few neighbour swaps and one bigger jump
    for _ in range(rng.randint(1, 4)):
        i = rng.randint(0, 8)
        nxt[i], nxt[i + 1] = nxt[i + 1], nxt[i]
    i, j = rng.randint(3, 9), rng.randint(0, 3)
    nxt.insert(j, nxt.pop(i))
    return nxt


def seed(session: Session, days: int = 30, end: date | None = None, seed_value: int = 42) -> int:
    """Insert charts for the `days` days ending at `end`. Days that already have charts
    are skipped, so real data is never overwritten. Returns the number of charts created."""
    rng = random.Random(seed_value)
    end = end or date.today()
    start = end - timedelta(days=days - 1)
    existing = set(session.scalars(select(Chart.date).distinct()))
    shows = rng.sample(FAKE_SHOWS, 10)
    movies = rng.sample(FAKE_MOVIES, 10)
    created = 0
    for n in range(days):
        day = start + timedelta(days=n)
        if n:
            shows = _evolve(rng, shows, FAKE_SHOWS)
            movies = _evolve(rng, movies, FAKE_MOVIES)
        if day in existing:
            continue
        started = datetime.combine(day, time(15, 0), tzinfo=UTC)
        if n % 11 == 7:  # an occasional failed run, retried a bit later
            session.add(
                Run(
                    started_at=started,
                    finished_at=started + timedelta(seconds=40),
                    status="failed",
                    error="Top 10 row(s) not found: movies (sample failure)",
                )
            )
            started += timedelta(hours=1)
        save_chart(session, day, "shows", [EntryIn(i + 1, t, "show") for i, t in enumerate(shows)])
        save_chart(
            session, day, "movies", [EntryIn(i + 1, t, "movie") for i, t in enumerate(movies)]
        )
        combined = sorted(
            [(i * 1.0 + rng.random() * 1.5, t, "show") for i, t in enumerate(shows)]
            + [(i * 1.3 + rng.random() * 1.5, t, "movie") for i, t in enumerate(movies)]
        )[:10]
        save_chart(
            session,
            day,
            "combined",
            [EntryIn(i + 1, t, typ) for i, (_, t, typ) in enumerate(combined)],
        )
        session.add(
            Run(started_at=started, finished_at=started + timedelta(seconds=75), status="success")
        )
        created += 3
    session.flush()
    return created
