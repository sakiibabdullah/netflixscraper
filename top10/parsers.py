"""Pure HTML parsers: Top 10 rows and page-state detection. No network, no browser."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import StrEnum
from urllib.parse import unquote

from bs4 import BeautifulSoup, Tag

from top10 import selectors as S


@dataclass(frozen=True)
class RowItem:
    rank: int
    name: str
    netflix_id: str | None = None


@dataclass
class Top10Row:
    list_type: str  # shows / movies / combined
    header: str
    container_id: str | None = None
    items: list[RowItem] = field(default_factory=list)

    @property
    def complete(self) -> bool:
        return sorted(i.rank for i in self.items) == list(range(1, 11))


def _soup(html: str) -> BeautifulSoup:
    return BeautifulSoup(html, "html.parser")


def _text(tag: Tag | None) -> str:
    return re.sub(r"\s+", " ", tag.get_text(" ", strip=True)).strip() if tag else ""


def classify_header(header: str) -> str | None:
    for list_type, pattern in S.ROW_PATTERNS:
        if pattern.search(header):
            return list_type
    return None


def _item_index(item: Tag) -> int | None:
    """Index from the 'slider-item-N' class. -1 for clone placeholders ('slider-item-')."""
    for cls in item.get("class", []):
        if cls == "slider-item-":
            return -1
        m = S.ITEM_INDEX_RE.match(cls)
        if m:
            return int(m.group(1))
    return None


def _netflix_id(item: Tag) -> str | None:
    for a in item.select("a[href]"):
        m = S.NETFLIX_ID_FROM_HREF.search(a["href"])
        if m:
            return m.group(1)
    tracked = (
        item if item.has_attr("data-ui-tracking-context") else item.select_one(S.ITEM_TRACKING)
    )
    if tracked is not None:
        raw = tracked.get("data-ui-tracking-context", "")
        m = S.NETFLIX_ID_FROM_TRACKING.search(raw) or S.NETFLIX_ID_FROM_TRACKING.search(
            unquote(raw)
        )
        if m:
            return m.group(1) or m.group(2)
    return None


def _item_name(item: Tag) -> str:
    link = item.select_one(S.ITEM_LINK)
    if link is not None and link.get("aria-label", "").strip():
        return re.sub(r"\s+", " ", link["aria-label"]).strip()
    fb = item.select_one(S.ITEM_FALLBACK_TEXT)
    if fb is not None:
        return _text(fb)
    img = item.select_one("img[alt]")
    return img["alt"].strip() if img is not None else ""


def _row_header(row: Tag) -> str:
    for sel in S.ROW_HEADER:
        tag = row.select_one(sel)
        if tag is not None:
            text = _text(tag) or tag.get("aria-label", "")
            if text:
                return text
    return ""


def parse_row(row: Tag, list_type: str, header: str) -> Top10Row:
    container = row.select_one(S.ROW_CONTAINER)
    result = Top10Row(
        list_type=list_type,
        header=header,
        container_id=container.get("id") if container is not None else None,
    )
    seen_ranks: set[int] = set()
    seen_titles: set[str] = set()
    position = 0
    for item in row.select(S.ROW_ITEM):
        idx = _item_index(item)
        if idx == -1:
            continue  # carousel clone
        name = _item_name(item)
        if not name:
            continue  # skeleton / loading card
        nid = _netflix_id(item)
        position += 1
        rank = idx + 1 if idx is not None else position
        key = nid or name.casefold()
        if rank > 10 or rank in seen_ranks or key in seen_titles:
            continue
        seen_ranks.add(rank)
        seen_titles.add(key)
        result.items.append(RowItem(rank=rank, name=name, netflix_id=nid))
    result.items.sort(key=lambda i: i.rank)
    return result


def parse_carousel_row(row: Tag, list_type: str, header: str) -> Top10Row:
    """Current Netflix layout: ranked cards in numbered virtual slots (see selectors.NEW_ROW).

    Rank = position counted from the first filled slot (the page is read unscrolled, so the
    carousel starts at #1); slots 10 further on are wrap-around repeats and map to the same
    rank, so they are dropped as duplicates.
    """
    cards: list[tuple[int, str, str | None]] = []
    for slot in row.select(S.NEW_SLOT):
        try:
            idx = int(slot.get(S.NEW_SLOT_ATTR, ""))
        except ValueError:
            continue
        card = slot.select_one(S.NEW_CARD)
        if card is None:
            continue  # empty wrap-around placeholder
        name = re.sub(r"\s+", " ", card.get("aria-label", "")).strip()
        if not name:
            continue
        m = S.NETFLIX_ID_FROM_JBV.search(card.get("href", "")) or S.NETFLIX_ID_FROM_HREF.search(
            card.get("href", "")
        )
        cards.append((idx, name, m.group(1) if m else None))
    result = Top10Row(list_type=list_type, header=header, container_id=None)
    if not cards:
        return result
    base = min(idx for idx, _, _ in cards)
    seen_ranks: set[int] = set()
    seen_titles: set[str] = set()
    for idx, name, nid in sorted(cards):
        rank = (idx - base) % 10 + 1
        key = nid or name.casefold()
        if rank in seen_ranks or key in seen_titles:
            continue
        seen_ranks.add(rank)
        seen_titles.add(key)
        result.items.append(RowItem(rank=rank, name=name, netflix_id=nid))
    result.items.sort(key=lambda i: i.rank)
    return result


def parse_top10_rows(html: str) -> dict[str, Top10Row]:
    """Find the Top 10 rows on a home/genre page. Returns {list_type: row} (first row wins)."""
    soup = _soup(html)
    rows: dict[str, Top10Row] = {}
    for row in soup.select(S.NEW_ROW):  # current layout
        h = row.select_one(S.NEW_ROW_HEADER)
        header = _text(h) if h is not None else ""
        list_type = classify_header(header)
        if list_type is None or list_type in rows:
            continue
        rows[list_type] = parse_carousel_row(row, list_type, header)
    for row in soup.select(S.ROW):  # older "lolomo" layout
        header = _row_header(row)
        list_type = classify_header(header)
        if list_type is None or list_type in rows:
            continue
        rows[list_type] = parse_row(row, list_type, header)
    return rows


def merge_rows(old: Top10Row | None, new: Top10Row) -> Top10Row:
    """Combine items seen in two snapshots of the same row (e.g. after clicking 'next')."""
    if old is None:
        return new
    by_rank = {i.rank: i for i in old.items}
    titles = {i.netflix_id or i.name.casefold() for i in old.items}
    for i in new.items:
        key = i.netflix_id or i.name.casefold()
        if i.rank not in by_rank and key not in titles:
            by_rank[i.rank] = i
            titles.add(key)
    return Top10Row(
        list_type=old.list_type,
        header=old.header,
        container_id=old.container_id or new.container_id,
        items=sorted(by_rank.values(), key=lambda i: i.rank),
    )


# ------------------------------------------------------------- page states


class PageState(StrEnum):
    LOGIN = "login"  # e-mail / password form
    CODE = "code"  # "enter the sign-in code we e-mailed you"
    PROFILE_GATE = "profile_gate"  # "Who's watching?"
    BROWSE = "browse"  # logged-in home / genre page
    CAPTCHA = "captcha"  # stop immediately
    FORBIDDEN = "forbidden"  # account / plan / payment pages - never act there
    UNKNOWN = "unknown"


_HIDDEN_STYLE = re.compile(r"visibility\s*:\s*hidden|display\s*:\s*none", re.I)


def _is_hidden(el: Tag) -> bool:
    """True if the element or an ancestor is hidden by an inline style."""
    node: Tag | None = el
    while isinstance(node, Tag):
        if _HIDDEN_STYLE.search(str(node.get("style") or "")):
            return True
        node = node.parent
    return False


def _has_visible_captcha(soup: BeautifulSoup) -> bool:
    """A captcha the user would have to solve - not Netflix's invisible background reCAPTCHA."""
    for el in soup.select(S.CAPTCHA_MARKERS):
        if S.CAPTCHA_INVISIBLE_SRC in str(el.get("src") or ""):
            continue
        if el.find_parent(class_=S.CAPTCHA_BACKGROUND_CONTAINER.lstrip(".")) is not None:
            continue
        if _is_hidden(el):
            continue
        return True
    return False


def classify_page(html: str, url: str = "") -> PageState:
    soup = _soup(html)
    text = _text(soup.body or soup)
    if _has_visible_captcha(soup) or S.CAPTCHA_TEXT.search(text):
        return PageState.CAPTCHA
    if any(part.lower() in url.lower() for part in S.FORBIDDEN_URL_PARTS) and not any(
        part.lower() in url.lower() for part in S.LOGGED_OUT_URL_PARTS
    ):
        return PageState.FORBIDDEN
    if soup.select_one(S.CODE_INPUT) is not None or (
        S.CODE_PAGE_TEXT.search(text) and soup.select_one(S.LOGIN_PASSWORD_INPUT) is None
    ):
        return PageState.CODE
    if soup.select_one(S.PROFILE_GATE) is not None:
        return PageState.PROFILE_GATE
    if (
        soup.select_one(S.LOGIN_EMAIL_INPUT) is not None
        or soup.select_one(S.LOGIN_PASSWORD_INPUT) is not None
    ):
        return PageState.LOGIN
    if (
        soup.select_one(S.BROWSE_MARKERS) is not None
        or soup.select_one(S.ROW) is not None
        or soup.select_one(S.NEW_ROW) is not None
    ):
        return PageState.BROWSE
    return PageState.UNKNOWN


def login_error_text(html: str) -> str:
    return _text(_soup(html).select_one(S.LOGIN_ERROR))


def profile_targets(html: str) -> list[tuple[str, str | None]]:
    """[(profile name, CSS selector to click it)] on the "Who's watching?" page.

    Current layout: a precise selector for the tile button. Older layout: None (the caller
    clicks via S.PROFILE_LINK_BY_NAME).
    """
    soup = _soup(html)
    out: list[tuple[str, str | None]] = []
    for tile in soup.select(S.PROFILE_TILE):
        name = _text(tile)
        if name:
            out.append((name, f"button[data-uia='{tile['data-uia']}']"))
    if not out:
        out = [(_text(n), None) for n in soup.select(S.PROFILE_NAME) if _text(n)]
    return out


def profile_names(html: str) -> list[str]:
    return [name for name, _ in profile_targets(html)]
