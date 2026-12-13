"""Fake Playwright page/context and fake IMAP/SMTP servers for offline tests."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

from tests.helpers import fixture


class FakePage:
    """Scripted stand-in for playwright Page.

    routes: requested URL -> (final URL, fixture name) or a callable(page) doing the same.
    on_click: substring of selector -> callable(page) that changes the current page.
    """

    def __init__(self, routes=None, on_click=None):
        self.routes: dict[str, object] = routes or {}
        self.on_click: dict[str, Callable[[FakePage], None]] = on_click or {}
        self._url = "about:blank"
        self.html = "<html><body></body></html>"
        self.visited: list[str] = []
        self.fills: list[tuple[str, str]] = []
        self.clicks: list[str] = []
        self.scrolls = 0

    @property
    def url(self) -> str:
        return self._url

    def show(self, url: str, fixture_name: str | None = None, html: str | None = None) -> None:
        self._url = url
        self.html = html if html is not None else fixture(fixture_name)

    async def goto(self, url, **kw):
        self.visited.append(url)
        target = self.routes.get(url)
        if target is None:
            raise AssertionError(f"unexpected navigation to {url}")
        if callable(target):
            target(self)
        else:
            self.show(*target)

    async def content(self):
        return self.html

    async def fill(self, selector, value, **kw):
        self.fills.append((selector, value))

    async def click(self, selector, **kw):
        self.clicks.append(selector)
        for key, handler in self.on_click.items():
            if key in selector:
                handler(self)
                return
        raise AssertionError(f"click on unexpected selector {selector}")

    async def evaluate(self, expression, arg=None):
        self.scrolls += 1
        return True  # at bottom

    async def screenshot(self, path=None, **kw):
        Path(path).write_bytes(b"\x89PNG fake")
        return b""


class FakeContext:
    def __init__(self):
        self.saved: list[str] = []

    async def storage_state(self, path=None, **kw):
        Path(path).write_text(json.dumps({"cookies": [], "origins": []}))
        self.saved.append(path)


async def no_sleep(_seconds: float) -> None:
    return None


# ----------------------------------------------------------------- IMAP


class FakeIMAP:
    """Minimal imaplib.IMAP4 stand-in. messages: list of dicts {raw: bytes, seen: bool}."""

    instances: list[FakeIMAP] = []

    def __init__(self, messages, login_ok=True):
        self.messages = messages
        self.login_ok = login_ok
        self.logged_in_as = None
        self.stored: list[tuple[bytes, str, str]] = []
        self.searches = 0

    def login(self, user, password):
        import imaplib

        if not self.login_ok:
            raise imaplib.IMAP4.error("AUTHENTICATIONFAILED")
        self.logged_in_as = user
        return "OK", [b"logged in"]

    def select(self, mailbox="INBOX", readonly=False):
        return "OK", [str(len(self.messages)).encode()]

    def search(self, charset, *criteria):
        self.searches += 1
        nums = [str(i + 1).encode() for i, m in enumerate(self.messages) if not m["seen"]]
        return "OK", [b" ".join(nums)]

    def fetch(self, num, parts):
        m = self.messages[int(num) - 1]
        assert "PEEK" in parts
        return "OK", [(num + b" (BODY[] {%d}" % len(m["raw"]), m["raw"]), b")"]

    def store(self, num, op, flags):
        self.stored.append((num, op, flags))
        if flags == "\\Seen" and op == "+FLAGS":
            self.messages[int(num) - 1]["seen"] = True
        return "OK", [b""]

    def logout(self):
        return "BYE", [b""]


class FakeSMTP:
    sent: list = []

    def __init__(self, host, port, **kw):
        self.host, self.port = host, port
        self.started_tls = False
        self.user = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def ehlo(self):
        pass

    def starttls(self, context=None):
        self.started_tls = True

    def login(self, user, password):
        self.user = user

    def send_message(self, msg):
        FakeSMTP.sent.append(msg)
