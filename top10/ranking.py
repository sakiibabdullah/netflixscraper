"""Rank changes vs the previous chart and NEW badges (shared by website, API and e-mail)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date

from sqlalchemy.orm import Session

from top10.repository import get_chart, previous_chart

LIST_LABELS = {"shows": "TV Shows", "movies": "Movies", "combined": "Top 10 on Netflix"}


@dataclass
class RankedEntry:
    rank: int
    title_id: int
    name: str
    type: str
    prev_rank: int | None
    change: str | None  # "new" | "up" | "down" | "same" | None (nothing to compare with)
    delta: int  # positive = moved up

    @property
    def arrow(self) -> str:
        return {
            "new": "NEW",
            "up": f"▲{self.delta}",
            "down": f"▼{-self.delta}",
            "same": "=",
        }.get(self.change or "", "")

    def as_dict(self) -> dict:
        d = asdict(self)
        d["arrow"] = self.arrow
        return d


def compare(current: list[tuple[int, int]], previous: list[tuple[int, int]] | None):
    """current/previous: [(rank, title_id)]. Returns {title_id: (prev_rank, change, delta)}."""
    out: dict[int, tuple[int | None, str | None, int]] = {}
    prev = {tid: r for r, tid in previous} if previous is not None else None
    for rank, tid in current:
        if prev is None:
            out[tid] = (None, None, 0)
        elif tid not in prev:
            out[tid] = (None, "new", 0)
        else:
            delta = prev[tid] - rank
            out[tid] = (prev[tid], "up" if delta > 0 else "down" if delta < 0 else "same", delta)
    return out


def ranked_chart(session: Session, day: date, list_type: str) -> list[RankedEntry] | None:
    chart = get_chart(session, day, list_type)
    if chart is None:
        return None
    prev = previous_chart(session, day, list_type)
    changes = compare(
        [(e.rank, e.title_id) for e in chart.entries],
        [(e.rank, e.title_id) for e in prev.entries] if prev else None,
    )
    result = []
    for e in chart.entries:
        prev_rank, change, delta = changes[e.title_id]
        result.append(
            RankedEntry(e.rank, e.title_id, e.title.name, e.title.type, prev_rank, change, delta)
        )
    return result


def ranked_day(session: Session, day: date) -> dict[str, list[RankedEntry]]:
    """All lists available for a day, in display order."""
    out = {}
    for list_type in ("shows", "movies", "combined"):
        entries = ranked_chart(session, day, list_type)
        if entries is not None:
            out[list_type] = entries
    return out
