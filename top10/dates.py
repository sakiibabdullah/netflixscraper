"""Date formatting that works on Windows as well as Linux/macOS."""

from __future__ import annotations

from datetime import date


def fmt_date(day: date, fmt: str) -> str:
    """strftime, plus "%-d" for the day without a leading zero.

    "%-d" is a glibc extension; Windows' strftime rejects it, so expand it here.
    """
    return day.strftime(fmt.replace("%-d", str(day.day)))
