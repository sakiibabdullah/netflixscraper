"""Every Netflix-specific selector, URL and text pattern lives here.

Netflix changes its markup from time to time. When the collector starts failing with
"row not found" or "unexpected page", open the saved debug HTML (DATA_DIR/debug/<ts>/page.html),
find the new class names / data-uia attributes and update this file only.

CSS selectors use the soupsieve/Playwright common subset, so the same strings work for the
offline parser (BeautifulSoup) and for live clicks (Playwright).
"""

from __future__ import annotations

import re

# ----------------------------------------------------------------------- URLs
BASE_URL = "https://www.netflix.com"
LOGIN_URL = f"{BASE_URL}/login"
BROWSE_URL = f"{BASE_URL}/browse"
TV_SHOWS_URL = f"{BASE_URL}/browse/genre/83"
MOVIES_URL = f"{BASE_URL}/browse/genre/34399"
PROFILES_URL = f"{BASE_URL}/ProfilesGate"

# URL fragments that mean "you are not logged in"
LOGGED_OUT_URL_PARTS = ("/login", "/LoginHelp", "/signup")

# ---------------------------------------------------------------- Top 10 rows
# One "row" of title cards on the home / genre pages.
ROW = "div.lolomoRow"
# Tried in order; the first one found gives the header text.
ROW_HEADER = (".row-header-title", "h2.rowHeader", "a.rowTitle")
# The DOM id of the row container, used to click the row's "next" arrow live.
ROW_CONTAINER = "div.rowContainer"
ROW_NEXT_HANDLE = "span.handleNext"

# One title card inside a row. Clone/peek placeholders have the class "slider-item-"
# (no index) and are skipped by the parser.
ROW_ITEM = "div.slider-item"
ITEM_INDEX_RE = re.compile(r"^slider-item-(\d+)$")
ITEM_LINK = "a[href*='/watch/'], a[href*='/title/'], a[aria-label]"
ITEM_FALLBACK_TEXT = ".fallback-text"
ITEM_TRACKING = "[data-ui-tracking-context]"
NETFLIX_ID_FROM_HREF = re.compile(r"/(?:watch|title)/(\d+)")
NETFLIX_ID_FROM_TRACKING = re.compile(r"video_id%22:(\d+)|\"video_id\":\s*(\d+)")

# --- Current layout (seen Dec 2026, "hawkins" carousel) --------------------------------
# <section class="carousel-row" data-uia="carousel-row-section-N">
#   <h2>Top 10 Movies in the U.S. Today</h2>
#   <div data-virtual-slot="6"> ... <a data-uia="ranked-card" aria-label="Title"
#        href="/browse?jbv=80996790"> ...
# Slots before rank 1 are empty wrap-around placeholders; ranks 1-10 are the next ten
# filled slots; slot (rank-1 slot + 10) repeats rank 1. Class names are hashed - don't use them.
NEW_ROW = "section.carousel-row, section[data-uia^='carousel-row-section']"
NEW_ROW_HEADER = "h2"
NEW_SLOT = "[data-virtual-slot]"
NEW_SLOT_ATTR = "data-virtual-slot"
NEW_CARD = "a[data-uia='ranked-card'], a[data-uia$='-card'][aria-label]"
NETFLIX_ID_FROM_JBV = re.compile(r"[?&]jbv=(\d+)")

# Row header texts. Checked in this order; first match wins.
ROW_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("shows", re.compile(r"top\s*10\s+(?:tv\s+)?shows\s+in\s+the\s+u\.?\s?s\.?\s+today", re.I)),
    ("movies", re.compile(r"top\s*10\s+movies\s+in\s+the\s+u\.?\s?s\.?\s+today", re.I)),
    (
        "combined",
        re.compile(r"top\s*10\s+(?:on\s+netflix\s+)?(?:in\s+the\s+u\.?\s?s\.?\s+)?today", re.I),
    ),
]

# ------------------------------------------------------------------- Log in
LOGIN_EMAIL_INPUT = "input[name='userLoginId'], input[data-uia='field-userLoginId']"
LOGIN_PASSWORD_INPUT = "input[name='password'], input[data-uia='field-password']"
LOGIN_SUBMIT = "button[data-uia='login-submit-button'], button[type='submit']"
# Newer flow: e-mail first, then "Use password instead".
LOGIN_USE_PASSWORD = "button[data-uia='login-toggle-button']"
LOGIN_ERROR = "[data-uia='error-message-container'], [data-uia='text'].ui-message-error"

# Sign-in code ("Enter the code we sent to ...")
CODE_INPUT = (
    "input[data-uia='field-otpCode'], input[name='otpCode'], input[autocomplete='one-time-code'], "
    "input[data-uia*='otp']"
)
CODE_SUBMIT = "button[data-uia='otp-submit-button'], button[type='submit']"
CODE_PAGE_TEXT = re.compile(r"enter (?:the|your) (?:sign-in )?code|we sent (?:a|the) code", re.I)

# ----------------------------------------------------------------- Profiles
PROFILE_GATE = (
    "div.list-profiles, [data-uia='profile-choices-page'], "
    # current layout (Dec 2026): div[data-uia=profile-gate-screen] > div[data-uia=profile-selector]
    "[data-uia='profile-gate-screen'], [data-uia='profile-selector']"
)
# Current layout: one <button data-uia="profile-selector+tile-<ID>">Name</button> per profile
# (plus "profile-selector+add" for "Add Profile", which is not a tile).
PROFILE_TILE = "button[data-uia^='profile-selector+tile-']"
PROFILE_LINK = "a.profile-link, [data-uia='action-select-profile+primary']"
PROFILE_NAME = "span.profile-name, .profile-name"
# Playwright-only selector to click one profile by its exact name ({name} is JSON-quoted).
PROFILE_LINK_BY_NAME = "a.profile-link:has(.profile-name:text-is({name}))"

# Logged-in app shell (home / genre pages)
BROWSE_MARKERS = "div.lolomo, div.mainView, [data-uia='browse-page']"

# ---------------------------------------------------- Stop immediately pages
CAPTCHA_MARKERS = (
    "iframe[src*='recaptcha'], iframe[src*='captcha'], iframe[title*='captcha' i], "
    "div.g-recaptcha, [data-uia*='captcha'], #captcha"
)
# Netflix loads Google's invisible reCAPTCHA (Enterprise) on every login page: a background
# score check with no challenge shown. Its frame has "size=invisible" in the URL and sits in a
# hidden ".grecaptcha-badge". Those are NOT a captcha; only a visible challenge is.
CAPTCHA_INVISIBLE_SRC = "size=invisible"
CAPTCHA_BACKGROUND_CONTAINER = ".grecaptcha-badge"
CAPTCHA_TEXT = re.compile(
    r"verify (?:that )?you(?:'|’)?re (?:a )?human|are you a robot|complete the captcha", re.I
)
# Pages we must never act on (account / plan / payment) - only used to detect & stop.
FORBIDDEN_URL_PARTS = ("/YourAccount", "/account", "/simplemember", "/signup", "/payment")
