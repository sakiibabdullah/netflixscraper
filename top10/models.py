"""SQLAlchemy 2 ORM models."""

from __future__ import annotations

from datetime import UTC, date, datetime

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

TITLE_TYPES = ("show", "movie", "unknown")
LIST_TYPES = ("shows", "movies", "combined")
RUN_STATUSES = ("running", "success", "failed")


def utcnow() -> datetime:
    return datetime.now(UTC)


def as_utc(dt: datetime | None) -> datetime | None:
    """SQLite returns naive datetimes; they are stored as UTC."""
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


class Base(DeclarativeBase):
    pass


class Title(Base):
    __tablename__ = "titles"
    __table_args__ = (
        UniqueConstraint("netflix_id", name="uq_titles_netflix_id"),
        CheckConstraint("type IN ('show','movie','unknown')", name="ck_titles_type"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    netflix_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    name: Mapped[str] = mapped_column(String(500), index=True)
    type: Mapped[str] = mapped_column(String(10))
    first_seen: Mapped[date | None] = mapped_column(Date, nullable=True)
    last_seen: Mapped[date | None] = mapped_column(Date, nullable=True)

    entries: Mapped[list[ChartEntry]] = relationship(back_populates="title")


class Chart(Base):
    __tablename__ = "charts"
    __table_args__ = (
        UniqueConstraint("date", "list_type", name="uq_charts_date_list_type"),
        CheckConstraint("list_type IN ('shows','movies','combined')", name="ck_charts_list_type"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    date: Mapped[date] = mapped_column(Date, index=True)
    list_type: Mapped[str] = mapped_column(String(10))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    entries: Mapped[list[ChartEntry]] = relationship(
        back_populates="chart",
        order_by="ChartEntry.rank",
        cascade="all, delete-orphan",
    )


class ChartEntry(Base):
    __tablename__ = "chart_entries"
    __table_args__ = (
        UniqueConstraint("chart_id", "rank", name="uq_chart_entries_chart_rank"),
        CheckConstraint("rank BETWEEN 1 AND 10", name="ck_chart_entries_rank"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chart_id: Mapped[int] = mapped_column(ForeignKey("charts.id", ondelete="CASCADE"), index=True)
    rank: Mapped[int] = mapped_column(Integer)
    title_id: Mapped[int] = mapped_column(ForeignKey("titles.id"), index=True)

    chart: Mapped[Chart] = relationship(back_populates="entries")
    title: Mapped[Title] = relationship(back_populates="entries")


class Run(Base):
    __tablename__ = "runs"
    __table_args__ = (
        CheckConstraint("status IN ('running','success','failed')", name="ck_runs_status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(10), default="running", index=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    debug_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
