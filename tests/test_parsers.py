import pytest

from tests.helpers import fixture
from top10.parsers import (
    PageState,
    classify_header,
    classify_page,
    login_error_text,
    merge_rows,
    parse_top10_rows,
    profile_names,
    profile_targets,
)

SHOWS = [
    "Squid Game",
    "Wednesday",
    "Stranger Things 5",
    "The Diplomat",
    "Nobody Wants This",
    "Black Doves",
    "The Night Agent",
    "Ginny & Georgia",
    "Love Is Blind",
    "Monsters: The Lyle and Erik Menendez Story",
]
MOVIES = [
    "Carry-On",
    "The Six Triple Eight",
    "Red Notice",
    "Back in Action",
    "Kinda Pregnant",
    "Lonely Planet",
    "The Electric State",
    "Hot Frosty",
    "Damsel",
    "Rebel Ridge",
]


def names(row):
    return [i.name for i in row.items]


def test_home_rows_found():
    rows = parse_top10_rows(fixture("home.html"))
    assert set(rows) == {"shows", "movies", "combined"}


def test_home_shows_complete_skips_clones_and_other_rows():
    row = parse_top10_rows(fixture("home.html"))["shows"]
    assert row.complete
    assert names(row) == SHOWS
    assert [i.rank for i in row.items] == list(range(1, 11))
    assert row.items[0].netflix_id == "81040344"
    assert row.container_id == "row-1"
    assert row.header == "Top 10 TV Shows in the U.S. Today"


def test_name_from_fallback_text_when_no_aria_label():
    row = parse_top10_rows(fixture("home.html"))["shows"]
    # rank 2 card has no aria-label in the fixture; the name comes from .fallback-text
    assert row.items[1].name == "Wednesday"


def test_home_movies_partially_rendered_then_merged():
    first = parse_top10_rows(fixture("home.html"))["movies"]
    assert not first.complete
    assert names(first) == MOVIES[:6]
    second = parse_top10_rows(fixture("home_movies_next.html"))["movies"]
    merged = merge_rows(first, second)
    assert merged.complete
    assert names(merged) == MOVIES


def test_combined_row():
    row = parse_top10_rows(fixture("home.html"))["combined"]
    assert row.complete
    assert names(row)[:3] == ["Squid Game", "Carry-On", "Wednesday"]


def test_home_without_top10():
    assert parse_top10_rows(fixture("home_no_top10.html")) == {}


@pytest.mark.parametrize(
    ("page", "list_type", "expected"),
    [("tv_shows.html", "shows", SHOWS), ("movies.html", "movies", MOVIES)],
)
def test_genre_pages_dom_order(page, list_type, expected):
    rows = parse_top10_rows(fixture(page))
    assert list(rows) == [list_type]
    assert rows[list_type].complete
    assert names(rows[list_type]) == expected


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("Top 10 TV Shows in the U.S. Today", "shows"),
        ("Top 10 Shows in the US Today", "shows"),
        ("Top 10 Movies in the U.S. Today", "movies"),
        ("Top 10 on Netflix in the U.S. Today", "combined"),
        ("Top 10 in the U.S. Today", "combined"),
        ("Trending Now", None),
        ("Top 10 TV Shows in the U.S. This Week", None),
    ],
)
def test_classify_header(header, expected):
    assert classify_header(header) == expected


@pytest.mark.parametrize(
    ("page", "url", "state"),
    [
        ("login.html", "https://www.netflix.com/login", PageState.LOGIN),
        ("login_email_first.html", "https://www.netflix.com/login", PageState.LOGIN),
        ("login_error.html", "https://www.netflix.com/login", PageState.LOGIN),
        ("code.html", "https://www.netflix.com/login", PageState.CODE),
        ("profile_gate.html", "https://www.netflix.com/browse", PageState.PROFILE_GATE),
        ("captcha.html", "https://www.netflix.com/login", PageState.CAPTCHA),
        ("home.html", "https://www.netflix.com/browse", PageState.BROWSE),
        ("tv_shows.html", "https://www.netflix.com/browse/genre/83", PageState.BROWSE),
        ("home.html", "https://www.netflix.com/YourAccount", PageState.FORBIDDEN),
    ],
)
def test_classify_page(page, url, state):
    assert classify_page(fixture(page), url) == state


def test_invisible_recaptcha_is_not_a_captcha():
    # Netflix's login page always carries Google's invisible reCAPTCHA badge (hidden, no challenge)
    html = fixture("login_invisible_recaptcha.html")
    assert classify_page(html, "https://www.netflix.com/bd/login") == PageState.LOGIN


CHALLENGE = (
    '<iframe title="recaptcha challenge expires in two minutes" '
    'src="https://www.google.com/recaptcha/enterprise/bframe?hl=en&k=TESTKEY"></iframe>'
)


def test_visible_recaptcha_challenge_is_a_captcha():
    html = fixture("login_invisible_recaptcha.html").replace(
        "</main>", f"</main><div style='visibility: visible'>{CHALLENGE}</div>"
    )
    assert classify_page(html, "https://www.netflix.com/login") == PageState.CAPTCHA


def test_hidden_recaptcha_challenge_is_not_a_captcha():
    # the challenge frame can be pre-loaded hidden; only a shown one needs solving
    html = fixture("login_invisible_recaptcha.html").replace(
        "</main>", f"</main><div style='visibility: hidden; position: absolute'>{CHALLENGE}</div>"
    )
    assert classify_page(html, "https://www.netflix.com/login") == PageState.LOGIN


def test_unknown_page():
    assert classify_page("<html><body><p>Something went wrong</p></body></html>") == (
        PageState.UNKNOWN
    )


def test_login_error_and_profiles():
    assert "Incorrect password" in login_error_text(fixture("login_error.html"))
    assert login_error_text(fixture("login.html")) == ""
    assert profile_names(fixture("profile_gate.html")) == ["Shahid", "Guest", "Kids"]


# ------------------------------------------- current "carousel-row" layout (Dec 2026)

CAROUSEL_MOVIES = [
    ("Dr. Seuss' The Grinch", "80996790"),
    ("In a Holidaze", "81901411"),
    ("The Peanuts Movie", "80057058"),
    ("The Super Mario Galaxy Movie", "82647444"),
    ("Gifted", "80149312"),
    ("The Kitchen", "81086569"),
    ("Shrek", "60020686"),
    ("The Heat", "70259168"),
    ("Three Identical Strangers", "80240088"),
    ("The Secret Life of Bees", "70104892"),
]


def test_carousel_layout_top10_row():
    rows = parse_top10_rows(fixture("movies_carousel.html"))
    assert set(rows) == {"movies"}  # other carousel rows are ignored
    row = rows["movies"]
    assert row.header == "Top 10 Movies in the U.S. Today"
    assert row.complete
    # ranks start at the first filled slot; the wrap-around repeat of #1 is dropped
    assert [(i.rank, i.name, i.netflix_id) for i in row.items] == [
        (r, n, nid) for r, (n, nid) in enumerate(CAROUSEL_MOVIES, 1)
    ]


def test_carousel_layout_partial_row_is_not_complete():
    html = fixture("movies_carousel.html")
    for slot in (13, 14, 15, 16):  # ranks 8-10 not rendered yet, nor the repeat
        start = html.index(f'data-virtual-slot="{slot}">')
        end = html.index("</div></div></div>", start) + len("</div></div></div>")
        html = html[:start] + f'data-virtual-slot="{slot}">' + html[end:]
    row = parse_top10_rows(html)["movies"]
    assert [i.rank for i in row.items] == [1, 2, 3, 4, 5, 6, 7] and not row.complete


def test_carousel_layout_page_is_browse():
    assert classify_page(
        fixture("movies_carousel.html"), "https://www.netflix.com/browse/genre/34399"
    ) == (PageState.BROWSE)


# ------------------------------------------- current "Who's watching?" layout (Dec 2026)


def test_profile_gate_v2_is_recognised_on_browse_url():
    html = fixture("profile_gate_v2.html")
    assert classify_page(html, "https://www.netflix.com/browse") == PageState.PROFILE_GATE


def test_profile_gate_v2_targets_skip_add_profile():
    assert profile_targets(fixture("profile_gate_v2.html")) == [
        ("Shahid", "button[data-uia='profile-selector+tile-AAA111TESTPROFILE']"),
        ("Kids", "button[data-uia='profile-selector+tile-BBB222TESTPROFILE']"),
    ]
    assert profile_names(fixture("profile_gate_v2.html")) == ["Shahid", "Kids"]


def test_old_profile_gate_targets_still_work():
    assert profile_targets(fixture("profile_gate.html")) == [
        ("Shahid", None),
        ("Guest", None),
        ("Kids", None),
    ]
