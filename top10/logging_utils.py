"""Logging setup that never leaks secrets: e-mails are masked, known secrets redacted."""

from __future__ import annotations

import logging
import re

EMAIL_RE = re.compile(r"([A-Za-z0-9._%+-])([A-Za-z0-9._%+-]*)@([A-Za-z0-9.-]+\.[A-Za-z]{2,})")


def mask_email(text: str) -> str:
    """'john.doe@example.com' -> 'j***@example.com'. Works on any text."""
    return EMAIL_RE.sub(lambda m: f"{m.group(1)}***@{m.group(3)}", text)


def redact(text: str, secrets: list[str] | tuple[str, ...] = ()) -> str:
    for s in secrets:
        if s and len(s) >= 3:
            text = text.replace(s, "***")
    return mask_email(text)


class RedactingFilter(logging.Filter):
    def __init__(self, secrets: list[str] | None = None) -> None:
        super().__init__()
        self.secrets = list(secrets or [])

    def add_secret(self, value: str) -> None:
        if value and value not in self.secrets:
            self.secrets.append(value)

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except Exception:  # noqa: BLE001 - never break logging
            return True
        record.msg = redact(msg, self.secrets)
        record.args = None
        return True


_filter = RedactingFilter()


def register_secret(value: str) -> None:
    """Redact this value (e.g. a sign-in code) from all future log lines."""
    _filter.add_secret(value)


def setup_logging(level: str = "INFO", secrets: list[str] | None = None) -> None:
    for s in secrets or []:
        _filter.add_secret(s)
    root = logging.getLogger()
    root.setLevel(level.upper())
    if not any(getattr(h, "_top10", False) for h in root.handlers):
        h = logging.StreamHandler()
        h._top10 = True  # type: ignore[attr-defined]
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        h.addFilter(_filter)
        root.addHandler(h)
