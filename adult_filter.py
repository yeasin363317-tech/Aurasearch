"""
adult_filter.py
----------------
Three-level adult-content filter for AuraSearch.

Level 1 -- DNS-style block:   preloaded domain list, exact/subdomain match.
Level 2 -- URL regex match:   catches path patterns like /xxx/, /adult/, etc.
Level 3 -- Page text scoring: profanity/explicit-word density on crawled text.
           If score > 0.7 the page is blocked.

The whole filter can be toggled on/off via database.get_setting('adult_filter').
"""

import re
from urllib.parse import urlparse

from better_profanity import profanity

# ---------------------------------------------------------------------------
# Level 1: preloaded domain block list (DNS-style).
# This is a representative starter list, not an exhaustive one -- add more
# domains via the /block/add endpoint or by editing ADULT_DOMAINS directly.
# ---------------------------------------------------------------------------
ADULT_DOMAINS: set[str] = {
    "pornhub.com", "xvideos.com", "xnxx.com", "xhamster.com", "redtube.com",
    "youporn.com", "tube8.com", "spankbang.com", "brazzers.com", "onlyfans.com",
    "chaturbate.com", "livejasmin.com", "stripchat.com", "youjizz.com",
    "porn.com", "sex.com", "adult-empire.com", "hentaihaven.xxx",
    "motherless.com", "thumbzilla.com", "beeg.com", "eporner.com",
    "porntrex.com", "xmovies8.com", "sunporno.com", "extremetube.com",
}

# ---------------------------------------------------------------------------
# Level 2: URL path / query regex patterns.
# ---------------------------------------------------------------------------
URL_PATTERNS = [
    re.compile(r"/xxx/", re.IGNORECASE),
    re.compile(r"/adult/", re.IGNORECASE),
    re.compile(r"/porn/?", re.IGNORECASE),
    re.compile(r"[?&]category=nsfw", re.IGNORECASE),
    re.compile(r"\bnsfw\b", re.IGNORECASE),
    re.compile(r"/sex-?tape", re.IGNORECASE),
    re.compile(r"/escorts?/", re.IGNORECASE),
]

# ---------------------------------------------------------------------------
# Level 3: profanity/explicit word density scoring.
# ---------------------------------------------------------------------------
profanity.load_censor_words()

# Extra explicit vocabulary the base `better_profanity` list misses, used to
# strengthen the density score for level 3.
_EXTRA_EXPLICIT_TERMS = {
    "porn", "pornographic", "xxx", "hentai", "camgirl", "escort", "fetish",
    "nsfw", "erotic", "nude", "striptease",
}

SCORE_THRESHOLD = 0.7


def _domain_of(url: str) -> str:
    """Extract a bare, lowercase domain (no port, no 'www.') from a URL."""
    netloc = urlparse(url).netloc.lower()
    netloc = netloc.split(":")[0]
    if netloc.startswith("www."):
        netloc = netloc[4:]
    return netloc


def check_domain(url: str) -> bool:
    """Level 1: return True if the URL's domain matches the block list.

    Matches the exact domain or any subdomain of a blocked entry.
    """
    domain = _domain_of(url)
    return any(domain == d or domain.endswith("." + d) for d in ADULT_DOMAINS)


def check_url_pattern(url: str) -> bool:
    """Level 2: return True if the URL matches any explicit regex pattern."""
    return any(p.search(url) for p in URL_PATTERNS)


def score_text(text: str) -> float:
    """Level 3: compute an explicit-content density score for page text.

    The score is the fraction of words in the text that are flagged as
    profane/explicit, roughly in [0, 1]. A short text with one bad word
    scores high; a long, mostly-clean text scores low.

    Args:
        text: plain text content of the page (already stripped of HTML).

    Returns:
        float score between 0.0 and 1.0.
    """
    if not text:
        return 0.0

    words = re.findall(r"[a-zA-Z']+", text.lower())
    if not words:
        return 0.0

    flagged = 0
    for word in words:
        if profanity.contains_profanity(word) or word in _EXTRA_EXPLICIT_TERMS:
            flagged += 1

    return flagged / len(words)


def is_blocked(url: str, page_text: str = "") -> tuple[bool, str]:
    """Run all three levels and decide whether a URL/page should be blocked.

    Args:
        url: the URL being requested/indexed.
        page_text: extracted text content, if available (level 3 only runs
            when this is provided, e.g. after a page has been fetched).

    Returns:
        (blocked, reason) tuple. reason is one of
        'domain', 'url_pattern', 'content_score', or '' if not blocked.
    """
    if check_domain(url):
        return True, "domain"

    if check_url_pattern(url):
        return True, "url_pattern"

    if page_text:
        score = score_text(page_text)
        if score > SCORE_THRESHOLD:
            return True, "content_score"

    return False, ""
