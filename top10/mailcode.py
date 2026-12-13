"""Read the Netflix sign-in code from the mailbox over IMAP (read-only except marking it read)."""

from __future__ import annotations

import email
import imaplib
import logging
import re
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from email.message import Message
from email.utils import parsedate_to_datetime
from html import unescape

from top10.logging_utils import register_secret
from top10.settings import Settings

log = logging.getLogger(__name__)

MAX_AGE = timedelta(minutes=10)
CODE_PATTERNS = [
    re.compile(
        r"(?:sign[- ]?in|verification|access|login)?\s*code\b[^\d]{0,120}?\b(\d{4,8})\b",
        re.I | re.S,
    ),
]
NETFLIX_SENDER = re.compile(r"@(?:[a-z0-9-]+\.)*netflix\.com\b", re.I)


class SignInCodeError(RuntimeError):
    pass


def _body_text(msg: Message) -> str:
    plain, html = [], []
    for part in msg.walk() if msg.is_multipart() else [msg]:
        if part.get_content_maintype() == "multipart":
            continue
        payload = part.get_payload(decode=True)
        if payload is None:
            continue
        text = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
        (html if part.get_content_type() == "text/html" else plain).append(text)
    if plain:
        return "\n".join(plain)
    joined = "\n".join(html)
    joined = re.sub(r"(?is)<(script|style).*?</\1>", " ", joined)
    return unescape(re.sub(r"<[^>]+>", " ", joined))


def extract_code(msg: Message) -> str | None:
    """Return the sign-in code from a Netflix e-mail, or None."""
    text = _body_text(msg)
    for pattern in CODE_PATTERNS:
        m = pattern.search(text)
        if m:
            return m.group(1)
    # fallback: a line that is only a 4-8 digit number
    m = re.search(r"^\s*(\d{4,8})\s*$", text, re.M)
    return m.group(1) if m else None


def _msg_time(msg: Message) -> datetime | None:
    try:
        dt = parsedate_to_datetime(msg.get("Date", ""))
    except (TypeError, ValueError, IndexError):
        return None
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def find_code_once(conn: imaplib.IMAP4, now: datetime, max_age: timedelta = MAX_AGE) -> str | None:
    """One poll: newest unread Netflix message not older than max_age -> code (marked read)."""
    conn.select("INBOX")
    since = (now - timedelta(days=1)).strftime("%d-%b-%Y")
    typ, data = conn.search(None, "UNSEEN", "SINCE", since)
    if typ != "OK" or not data or not data[0]:
        return None
    candidates: list[tuple[datetime, bytes, Message]] = []
    for num in data[0].split():
        typ, parts = conn.fetch(num, "(BODY.PEEK[])")  # PEEK: do not mark read yet
        if typ != "OK" or not parts:
            continue
        raw = next((p[1] for p in parts if isinstance(p, tuple)), None)
        if raw is None:
            continue
        msg = email.message_from_bytes(raw)
        if not NETFLIX_SENDER.search(msg.get("From", "")):
            continue
        sent = _msg_time(msg)
        if sent is None or now - sent > max_age or sent - now > timedelta(minutes=2):
            continue
        candidates.append((sent, num, msg))
    for _sent, num, msg in sorted(candidates, key=lambda c: c[0], reverse=True):
        code = extract_code(msg)
        if code:
            register_secret(code)
            conn.store(num, "+FLAGS", "\\Seen")
            return code
    return None


def check_imap(
    settings: Settings,
    imap_factory: Callable[[str, int], imaplib.IMAP4] | None = None,
) -> int:
    """Log in, open INBOX read-only and count unread messages. Changes nothing."""
    if not (settings.mail_imap_host and settings.mail_user):
        raise SignInCodeError("IMAP is not configured (MAIL_IMAP_HOST / MAIL_USER)")
    factory = imap_factory or (lambda host, port: imaplib.IMAP4_SSL(host, port, timeout=30))
    conn = factory(settings.mail_imap_host, settings.mail_imap_port)
    try:
        conn.login(settings.mail_user, settings.mail_app_password.get_secret_value())
        conn.select("INBOX", readonly=True)
        typ, data = conn.search(None, "UNSEEN")
        return len(data[0].split()) if typ == "OK" and data and data[0] else 0
    finally:
        try:
            conn.logout()
        except Exception:  # noqa: BLE001,S110
            pass


def wait_for_signin_code(
    settings: Settings,
    *,
    imap_factory: Callable[[str, int], imaplib.IMAP4] | None = None,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    sleep: Callable[[float], None] = time.sleep,
    timeout: float = 120,
    interval: float = 10,
) -> str:
    """Poll the mailbox every `interval` s for up to `timeout` s. Raises SignInCodeError."""
    if not (settings.mail_imap_host and settings.mail_user):
        raise SignInCodeError("Netflix asked for a sign-in code but IMAP is not configured")
    factory = imap_factory or (lambda host, port: imaplib.IMAP4_SSL(host, port, timeout=30))
    attempts = int(timeout // interval) + 1  # e.g. 120 s / 10 s -> checks at 0, 10, ... 120 s
    for attempt in range(1, attempts + 1):
        conn = factory(settings.mail_imap_host, settings.mail_imap_port)
        try:
            conn.login(settings.mail_user, settings.mail_app_password.get_secret_value())
            code = find_code_once(conn, clock())
        except imaplib.IMAP4.error as exc:
            raise SignInCodeError(f"IMAP error: {exc}") from exc
        finally:
            try:
                conn.logout()
            except Exception:  # noqa: BLE001,S110 - best effort
                pass
        if code:
            log.info("Sign-in code received from mailbox (attempt %d)", attempt)
            return code
        if attempt < attempts:
            log.info("No sign-in code yet, checking again in %d s", interval)
            sleep(interval)
    raise SignInCodeError(f"no Netflix sign-in code e-mail arrived within {int(timeout)} s")
