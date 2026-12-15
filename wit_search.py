"""
wit_search.py - search WitAnime and read an anime page. No GUI, no download logic.

How the site is organised (verified on saved copies of the real pages):

  search     https://witanime.site/search?q=QUERY
             -> one <div data-preview-card> per result. Inside it:
                  <a href=".../anime/SLUG"> (or ".../movie/SLUG") around the whole card
                  <img src alt>               poster
                  a small "TV" / movie-type badge, <h3> title, <span>year</span>, a star + rating
  anime page https://witanime.site/anime/SLUG
             -> title, poster, synopsis, genres, an info grid, and ONE plain link per episode:
                  https://witanime.site/watch/SLUG/N
             Those are the same links the download engine (witanime_dl.py) works from.

The search result alone only gives a slug. The anime page is needed because it tells us which episode numbers
really exist (they do not always start at 1) and gives the details shown on the card. From it we hand the
FIRST episode link to the existing downloader, which already finds the last episode by itself.

Parsing uses only the standard library (no new dependency). Fetching uses `requests` first and falls back to a
headless browser only if the site answers with a robot-check page.

Improvement 1: Robust zero-results detection, session reuse, search result caching, and
cooldown-aware request gating.
"""
import html as _html
import logging
import os
import re
import time
import threading
import unicodedata
from collections import Counter
from pathlib import Path
from urllib.parse import quote, urljoin, urlencode

import requests

import cooldown

BASE = os.environ.get("WITDL_BASE", "https://witanime.site").rstrip("/")
APP_DIR = Path(__file__).resolve().parent
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/124.0.0.0 Safari/537.36")
HEADERS = {"User-Agent": UA, "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
           "Accept-Language": "ar,en;q=0.8"}
SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._~%-]{0,200}$")
KINDS = ("anime", "movie")

# labels in the info grid of an anime page (Arabic on the site) -> key used by the app
INFO_LABELS = {"الاستوديو": "studio", "البلد": "country", "المصدر": "source", "الحلقات": "episodes",
               "السنة": "year", "الموسم": "season", "المدة": "duration", "التصنيف العمري": "age_rating"}

# Every network operation gets a wall-clock budget. `requests` timeouts are per socket read, not per request, so a
# server that trickles bytes (or a hidden browser that never settles) could otherwise keep one call alive for minutes
# and leave the UI on an endless spinner. See _run_bounded().
DEFAULT_FETCH_BUDGET = 30          # seconds for one page fetch when the caller gives no deadline
HTTP_TIMEOUT = (6, 12)             # (connect, read) per attempt
RETRY_MIN_REMAINING = 6.0          # only retry a transient network error when at least this much budget is left

# Search result cache (Improvement 1): {normalized_query: {time, result}}
_search_cache = {}
_search_cache_lock = threading.Lock()
SEARCH_CACHE_TTL = 300          # 5 minutes (configurable)
SEARCH_CACHE_MAX = 50

# Reusable session for connection reuse and consistent headers (Improvement 1)
_session = None
_session_lock = threading.Lock()

logger = logging.getLogger("wit_search")


def _get_session():
    """Return a reusable requests.Session with WitAnime headers."""
    global _session
    with _session_lock:
        if _session is None:
            _session = requests.Session()
            _session.headers.update(HEADERS)
        return _session


class SiteError(Exception):
    """A problem the user can understand. str(e) is the message shown in the app."""

    def __init__(self, message, code="error"):
        super().__init__(message)
        self.code = code


# ----------------------------------------------------------------------------------------------------------
# Fetching
# ----------------------------------------------------------------------------------------------------------
# A genuine Cloudflare challenge page is recognised by what it SAYS about itself. The string "challenge-platform" is
# NOT such a sign: Cloudflare's JavaScript Detections (switched on automatically with Bot Fight Mode) injects
# <script src="/cdn-cgi/challenge-platform/..."> into ordinary HTML pages. Treating that string as a robot check made
# every small, perfectly good search page look blocked, so it was sent to a hidden browser that could never get past the
# same marker - the endless "Searching..." for queries with few results (small pages) while short prefixes (large
# pages, over the old 60 000 character limit) worked. Sources: developers.cloudflare.com/cloudflare-challenges/
# challenge-types/javascript-detections and .../challenge-pages/detect-response (the `cf-mitigated: challenge` header).
_CHALLENGE_STRONG = ("just a moment", "cf-browser-verification", "attention required", "__cf_chl", "cf-chl-",
                     "cf-turnstile", 'id="challenge-form"', "challenges.cloudflare.com")
_CHALLENGE = _CHALLENGE_STRONG          # kept for callers/tests that import the old name
_SITE_CONTENT = ("data-preview-card", "عدد النتائج", "نتائج البحث", "/watch/", "/anime/", "/movie/")


def _lower_headers(headers):
    try:
        return {str(k).lower(): str(v) for k, v in dict(headers or {}).items()}
    except Exception:
        return {}


def has_site_content(text):
    """True when the page carries WitAnime's own markup (cards, result counter, zero-result message, episode links)."""
    t = text or ""
    return any(m in t for m in _SITE_CONTENT) or any(m in t for m in _ZERO_RESULTS_MARKERS)


def looks_like_challenge(text, headers=None):
    """True only for a real robot-check page. Content from the site itself always wins over a marker."""
    if _lower_headers(headers).get("cf-mitigated", "").strip().lower() == "challenge":
        return True
    t = text or ""
    if len(t) >= 60000 or has_site_content(t):
        return False
    low = t.lower()
    return any(m in low for m in _CHALLENGE_STRONG)


def _remaining(deadline):
    return None if deadline is None else deadline - time.time()


def _run_bounded(fn, deadline, message, code="timeout"):
    """Run fn() and stop WAITING for it when the wall-clock deadline passes.

    fn runs in a daemon thread. If it is still busy at the deadline the caller gets a SiteError at once; the worker
    finishes on its own (it has its own socket/browser timeouts) and its result is discarded."""
    left = _remaining(deadline)
    if left is None:
        return fn()
    if left <= 0:
        raise SiteError(message, code)
    box = {}

    def target():
        try:
            box["value"] = fn()
        except BaseException as exc:            # re-raised in the caller's thread below
            box["error"] = exc

    worker = threading.Thread(target=target, daemon=True, name="wit-bounded")
    worker.start()
    worker.join(left)
    if worker.is_alive():
        raise SiteError(message, code)
    if "error" in box:
        raise box["error"]
    return box.get("value")


_browser_gate = threading.Semaphore(1)          # at most one hidden browser at a time (they are heavy and slow)


def _fetch_with_browser(url, _deadline=None):
    """Last resort when the site shows a robot check to plain requests: ask a hidden browser."""
    # Improvement 4: don't use browser fallback if rate-limited
    if cooldown.is_cooled_down(url):
        raise SiteError("WitAnime is rate-limiting requests. Wait before trying again.", "ratelimit")
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        raise SiteError("WitAnime is asking for a robot check and the built-in browser is not available. "
                        "Run 'Repair setup.bat' and try again.", "blocked")
    if (APP_DIR / "browsers").exists() and not os.environ.get("PLAYWRIGHT_BROWSERS_PATH"):
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(APP_DIR / "browsers")
    if _deadline is None:
        _deadline = time.time() + DEFAULT_FETCH_BUDGET
    wait = max(0.1, _deadline - time.time())
    if not _browser_gate.acquire(timeout=wait):
        raise SiteError("Another page is already being opened in the background browser. Try again in a moment.", "busy")
    try:
        last = None
        with sync_playwright() as pw:
            for channel in (None, "msedge", "chrome"):
                left = _deadline - time.time()
                if left < 2.5:
                    raise SiteError("The search took too long and was stopped. Try again in a moment.", "timeout")
                browser = None
                try:
                    kw = {"headless": True, "args": ["--disable-blink-features=AutomationControlled"],
                          "timeout": int(max(2000, min(15000, left * 1000 * 0.5)))}
                    if channel:
                        kw["channel"] = channel
                    browser = pw.chromium.launch(**kw)
                    page = browser.new_context(user_agent=UA, locale="ar").new_page()
                    budget = int(max(2000, min(30000, (_deadline - time.time()) * 1000)))
                    page.goto(url, wait_until="domcontentloaded", timeout=budget)
                    while True:                      # give an automatic check a few seconds to finish
                        text = page.content()
                        if not looks_like_challenge(text):
                            return text
                        if time.time() > _deadline - 1:
                            break
                        page.wait_for_timeout(1000)
                    last = "robot check"
                except SiteError:
                    raise
                except Exception as e:
                    last = str(e).splitlines()[0] if str(e).strip() else type(e).__name__
                finally:
                    if browser:
                        try:
                            browser.close()
                        except Exception:
                            pass
        logger.info("hidden browser gave no usable page for %s (%s)", url, last)
        raise SiteError("WitAnime showed a robot check that could not be passed automatically. Wait a few minutes "
                        "and try again, or paste an episode link instead.", "blocked")
    finally:
        _browser_gate.release()


def _http_get(url, timeout, deadline):
    """One GET, retried once for a transient network error while budget remains. Raises SiteError."""
    attempt = 0
    while True:
        attempt += 1
        left = _remaining(deadline)
        if left is not None and left <= 0:
            raise SiteError("The search took too long and was stopped.", "timeout")
        t = timeout if left is None else (min(timeout[0], max(1.0, left)), min(timeout[1], max(1.0, left)))
        try:
            return _run_bounded(lambda: requests.get(url, headers=HEADERS, timeout=t, allow_redirects=True), deadline,
                                "WitAnime took too long to answer. Try again in a moment.")
        except requests.exceptions.Timeout:
            raise SiteError("WitAnime took too long to answer. Try again in a moment.", "timeout")
        except (requests.exceptions.ConnectionError, requests.exceptions.ChunkedEncodingError):
            left = _remaining(deadline)
            if attempt < 2 and (left is None or left > RETRY_MIN_REMAINING):
                time.sleep(0.6)
                continue
            raise SiteError("Could not reach WitAnime. Check your internet connection (or whether the website is "
                            "blocked on your network).", "offline")
        except requests.exceptions.RequestException as e:
            raise SiteError(f"The request to WitAnime failed: {e}", "error")


def fetch_html(url, timeout=HTTP_TIMEOUT, _deadline=None):
    """Return the page text, or raise SiteError with a friendly message.

    Always bounded by a wall-clock deadline (default DEFAULT_FETCH_BUDGET seconds)."""
    if _deadline is None:
        _deadline = time.time() + DEFAULT_FETCH_BUDGET
    # Improvement 4: check cooldown before making any request
    info = cooldown.check_and_raise(url, error_class=None)
    if info:
        remaining = info.get("remaining", 0)
        if remaining > 3600:
            time_str = f"about {remaining / 3600:.0f} hour(s)"
        elif remaining > 60:
            time_str = f"about {remaining / 60:.0f} minute(s)"
        else:
            time_str = f"about {remaining:.0f} seconds"
        raise SiteError(
            f"WitAnime is rate-limiting requests. Wait {time_str} before searching again.",
            "ratelimit"
        )

    if time.time() > _deadline:
        raise SiteError("The search took too long and was stopped.", "timeout")

    r = _http_get(url, timeout, _deadline)
    text = r.content.decode("utf-8", "replace")

    # A search page that says "nothing matched" is a complete answer. Return it straight away instead of treating a
    # 403/404/503 status as a robot check (which opened a hidden browser and made empty searches take minutes).
    if "/search" in url and any(m in text for m in _ZERO_RESULTS_MARKERS):
        return text

    # Improvement 4: detect rate limiting from response
    headers = dict(getattr(r, "headers", None) or {})
    if cooldown.from_response(url, r.status_code, headers, text):
        cooldown_info = cooldown.cooldown_info(url)
        remaining = cooldown_info.get("remaining", 0) if cooldown_info else 0
        if remaining > 60:
            time_str = f"about {remaining / 60:.0f} minute(s)"
        else:
            time_str = f"about {remaining:.0f} seconds"
        raise SiteError(
            f"The website is limiting requests. Wait {time_str} before searching again.",
            "ratelimit"
        )

    if r.status_code == 404:
        raise SiteError("That page does not exist on WitAnime.", "notfound")
    if r.status_code == 429 or "error code: 1015" in text.lower():
        raise SiteError("The website is limiting requests. Wait a while before searching again.", "ratelimit")
    if r.status_code in (403, 503) or looks_like_challenge(text, headers):
        return _run_bounded(lambda: _fetch_with_browser(url, _deadline), _deadline,
                            "The search took too long and was stopped. Try again in a moment.")
    if r.status_code >= 400:
        raise SiteError(f"WitAnime answered with an error (HTTP {r.status_code}). Try again later.", "http")

    # Improvement 4: successful request clears any cooldown
    cooldown.on_successful_request(url)
    return text


# ----------------------------------------------------------------------------------------------------------
# Parsing helpers
# ----------------------------------------------------------------------------------------------------------
_TAG = re.compile(r"<[^>]+>")


def _text(fragment):
    return " ".join(_html.unescape(_TAG.sub(" ", fragment or "")).split())


def _attr(tag, name):
    m = re.search(r"(?<![\w-])" + name + r'\s*=\s*"([^"]*)"', tag or "")
    return _html.unescape(m.group(1)).strip() if m else ""


def _image_url(tag, base=BASE):
    """Absolute http(s) URL of an <img>, or '' (the saved/offline copies use local paths we cannot show)."""
    cands = [_attr(tag, n) for n in ("data-src", "data-lazy-src", "data-original", "src")]
    for n in ("data-srcset", "srcset"):
        v = _attr(tag, n)
        if v:
            cands.append(v.split(",")[0].strip().split(" ")[0])
    for v in cands:
        if not v or v.startswith(("data:", "./", "../")):
            continue
        if v.startswith(("http://", "https://", "//", "/")):
            return urljoin(base + "/", v)
    return ""


def _image_host_ok(url):
    from urllib.parse import urlparse
    host = (urlparse(url).hostname or "").lower()
    return urlparse(url).scheme in ("http", "https") and (host == "witanime.site" or host.endswith(".witanime.site")
                                                          or host == (urlparse(BASE).hostname or ""))


def fetch_image(url, max_bytes=4 * 1024 * 1024):
    """Download a poster the way a browser on the site would (with its Referer) and return a data: URI.
    Only WitAnime hosts are allowed. Raises SiteError."""
    import base64
    if not _image_host_ok(url):
        raise SiteError("Not a WitAnime image.", "invalid")
    try:
        r = requests.get(url, headers={**HEADERS, "Accept": "image/avif,image/webp,image/*,*/*;q=0.8",
                                       "Referer": BASE + "/"}, timeout=(8, 20))
    except requests.exceptions.RequestException:
        raise SiteError("Could not load the image.", "offline")
    ctype = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
    if r.status_code != 200 or not ctype.startswith("image/") or len(r.content) > max_bytes:
        raise SiteError("Could not load the image.", "http")
    return f"data:{ctype};base64," + base64.b64encode(r.content).decode("ascii")


_INVISIBLE = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2060"
                                    "\u2066\u2067\u2068\u2069\ufeff"), None)
_QUOTES = {ord("\u2018"): "'", ord("\u2019"): "'", ord("\u201c"): '"', ord("\u201d"): '"'}


def clean_query(q):
    """Whitespace-collapsed query without invisible direction marks (pasted Arabic often carries them) and with
    typographic quotes straightened. Letters are never dropped or reordered."""
    text = unicodedata.normalize("NFKC", str(q or "")).translate(_INVISIBLE).translate(_QUOTES)
    return " ".join(text.split())


def _cache_key(query):
    """Normalize query for cache lookup."""
    return " ".join(query.lower().split())


def _get_cached_search(query):
    """Return cached search result if fresh, or None."""
    key = _cache_key(query)
    with _search_cache_lock:
        entry = _search_cache.get(key)
        if entry and time.time() - entry["time"] < SEARCH_CACHE_TTL:
            logger.debug("search cache hit for %r", query)
            return entry["result"]
    return None


def _get_stale_cache(query):
    """Return cached result even if expired (for fallback on failure)."""
    key = _cache_key(query)
    with _search_cache_lock:
        entry = _search_cache.get(key)
        if entry:
            return dict(entry["result"])  # shallow copy
    return None


def _cache_search_result(query, result):
    """Cache a successful search result."""
    key = _cache_key(query)
    with _search_cache_lock:
        if len(_search_cache) >= SEARCH_CACHE_MAX and key not in _search_cache:
            oldest = min(_search_cache, key=lambda k: _search_cache[k]["time"])
            del _search_cache[oldest]
        _search_cache[key] = {"time": time.time(), "result": result}


def search_url(query):
    return f"{BASE}/search?q={quote(query, safe='')}"


def item_url(kind, slug):
    return f"{BASE}/{kind}/{slug}"


# ----------------------------------------------------------------------------------------------------------
# Search results
# ----------------------------------------------------------------------------------------------------------
# Zero-results indicators (Improvement 1)
_ZERO_RESULTS_MARKERS = (
    "عذرًا، لم يتم العثور على محتوى",      # "Sorry, no content was found"
    "عذرا، لم يتم العثور على محتوى",        # variant without diacritics
    "لم يُطابق شيء البحث عن",              # "Nothing matched the search for"
    "لم يطابق شيء البحث عن",               # variant without diacritics
)
# Arabic-Indic digit mapping for count parsing
_ARABIC_INDIC = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")


def parse_search(page):
    """-> {"total": int|None, "results": [...], "zero_confirmed": bool, "status": str}

    Improvement 1: Robust parser with multiple card patterns, zero-results detection,
    Arabic-Indic digit support, and parser-mismatch detection.
    """
    results, seen = [], set()

    # Primary pattern: data-preview-card (current site layout)
    chunks = page.split("data-preview-card")[1:]
    for chunk in chunks:
        chunk = chunk.split("data-preview-slot", 1)[0]
        m = re.search(r'href="([^"]*?/(anime|movie)/([^"/?#]+))/?"', chunk)
        if not m:
            continue
        kind, slug = m.group(2), m.group(3)
        if slug in seen or not SLUG_RE.match(slug):
            continue
        seen.add(slug)
        img = re.search(r"<img\b[^>]*>", chunk)
        h3 = re.search(r"<h3\b[^>]*>(.*?)</h3>", chunk, re.S)
        badge = re.search(r'<div[^>]*bg-black/70[^>]*>\s*([^<]*?)\s*</div>', chunk)
        year = re.search(r"<span>\s*((?:19|20)\d{2})\s*</span>", chunk)
        rating = re.search(r"</svg>\s*(\d+(?:\.\d+)?)\s*</span>", chunk)
        title = _text(h3.group(1)) if h3 else ""
        if not title and img:
            title = _attr(img.group(0), "alt")
        results.append({
            "kind": kind, "slug": slug, "title": title or slug.replace("-", " ").title(),
            "poster": _image_url(img.group(0)) if img else "",
            "type": _text(badge.group(1)) if badge else ("Movie" if kind == "movie" else ""),
            "year": year.group(1) if year else "", "rating": rating.group(1) if rating else "",
            "url": item_url(kind, slug),
        })

    # Fallback pattern: look for anime/movie links even without data-preview-card (Improvement 1)
    if not results:
        for m in re.finditer(r'<a\b[^>]*href="([^"]*?/(anime|movie)/([^"/?#]+))/?"[^>]*>', page):
            kind, slug = m.group(2), m.group(3)
            if slug in seen or not SLUG_RE.match(slug):
                continue
            seen.add(slug)
            context = page[m.start():min(m.end() + 500, len(page))]
            h3 = re.search(r"<h3\b[^>]*>(.*?)</h3>", context, re.S)
            title = _text(h3.group(1)) if h3 else slug.replace("-", " ").title()
            results.append({
                "kind": kind, "slug": slug, "title": title,
                "poster": "", "type": "Movie" if kind == "movie" else "",
                "year": "", "rating": "", "url": item_url(kind, slug),
            })

    # Parse total count (supports both Western and Arabic-Indic digits)
    total = None
    count_match = re.search(r"عدد النتائج\s*:\s*([\u0660-\u0669\d]+)", page)
    if count_match:
        digits = count_match.group(1).translate(_ARABIC_INDIC)
        try:
            total = int(digits)
        except ValueError:
            pass

    # Zero-results detection (Improvement 1)
    zero_confirmed = False
    status = "ok"

    if total == 0:
        zero_confirmed = True
        status = "zero_results"
    elif any(marker in page for marker in _ZERO_RESULTS_MARKERS):
        zero_confirmed = True
        status = "zero_results"
    elif total is not None and total > 0 and not results:
        status = "parser_mismatch"
        logger.warning("parse_search: site reports %d results but parser found 0 cards", total)

    return {"total": total, "results": results, "zero_confirmed": zero_confirmed, "status": status}


SEARCH_BUDGET_SECONDS = 25


def search(query, _deadline=None):
    """Search the site. Returns {"query", "total", "results", "status"}; raises SiteError.

    Improvement 1: Caches results, distinguishes zero-results from failures.
    Improvement 2: Supports operation deadline for cancellation.
    """
    q = clean_query(query)
    if not q:
        raise SiteError("Type an anime name or keyword to search.", "empty")
    # Improvement 1: check cache first
    cached = _get_cached_search(q)
    if cached is not None:
        return cached

    if _deadline is None:
        _deadline = time.time() + SEARCH_BUDGET_SECONDS
    try:
        page = fetch_html(search_url(q), _deadline=_deadline)
    except SiteError:
        # On failure, try to serve stale cache
        stale = _get_stale_cache(q)
        if stale is not None:
            logger.info("serving stale cache for %r after fetch failure", q)
            stale["_stale"] = True
            return stale
        raise

    parsed = parse_search(page)

    # Distinguish: no results found vs. unexpected page
    if not parsed["results"] and not parsed["zero_confirmed"]:
        if "نتائج البحث" not in page and "/search" not in page:
            raise SiteError(
                "WitAnime answered, but the page does not look like a search result. "
                "The website may have changed or be having problems - try again later.",
                "layout"
            )

    if parsed.get("status") == "parser_mismatch":
        logger.warning("Parser mismatch for query %r: site says %s results but 0 parsed", q, parsed["total"])

    result = {"query": q, **parsed, "source_url": search_url(q)}

    # Cache successful results
    _cache_search_result(q, result)

    return result


# ----------------------------------------------------------------------------------------------------------
# Anime page
# ----------------------------------------------------------------------------------------------------------
def parse_anime(page, slug, kind="anime"):
    """Read an /anime/SLUG (or /movie/SLUG) page. Raises SiteError if it has no episode links."""
    pairs = re.findall(r'href="[^"]*?/watch/([^/"?#]+)/(\d+)/?"', page)
    if not pairs:
        what = "movie" if kind == "movie" else "anime"
        raise SiteError(f"No episode links were found on this {what}'s page. It may have no episodes yet, or "
                        "WitAnime may have changed its layout.", "no_episodes")
    watch_slug = slug if any(s == slug for s, _ in pairs) else Counter(s for s, _ in pairs).most_common(1)[0][0]
    numbers = sorted({int(n) for s, n in pairs if s == watch_slug})

    h1 = re.search(r"<h1\b[^>]*>(.*?)</h1>", page, re.S)
    title = _text(h1.group(1)) if h1 else ""
    if not title:
        t = re.search(r"<title>(.*?)</title>", page, re.S)
        title = re.sub(r"\s*[—-]\s*WitAnime.*$", "", _text(t.group(1))) if t else ""
    first_watch = page.find("/watch/" + watch_slug + "/")
    head = page[h1.start():first_watch] if h1 and first_watch > h1.start() else page[:first_watch if first_watch > 0 else 0]

    alt = re.search(r'<p[^>]*text-lg[^>]*text-neutral-400[^>]*>(.*?)</p>', head, re.S)
    poster_tag = re.search(r'<img\b[^>]*\bwidth="192"[^>]*>', page)
    poster = _image_url(poster_tag.group(0)) if poster_tag else ""
    og = re.search(r'<meta[^>]*property="og:image"[^>]*content="([^"]+)"', page)     # a wide banner, not a poster
    banner = _image_url('src="%s"' % og.group(1)) if og else ""
    badge = re.search(r'bg-white px-3 py-1[^>]*>\s*([^<]+?)\s*</span>', head)
    status = re.search(r'bg-neutral-800 px-3 py-1[^>]*>\s*([^<]+?)\s*</span>', head)
    rating = re.search(r"</svg>\s*(\d+(?:\.\d+)?)\s*</span>", head)
    synopsis = re.search(r'<p[^>]*leading-relaxed[^>]*>(.*?)</p>', head, re.S)
    genres = [_text(g) for g in re.findall(r'<span[^>]*rounded-full bg-white/10[^>]*>(.*?)</span>', head, re.S)]
    info = {}
    for label, value in re.findall(r'<span class="text-neutral-400">\s*([^<]+?)\s*</span>\s*<p[^>]*>(.*?)</p>', head, re.S):
        key = INFO_LABELS.get(_text(label))
        if key:
            info[key] = _text(value)

    declared = int(info["episodes"]) if info.get("episodes", "").isdigit() else None
    return {
        "kind": kind, "slug": watch_slug, "title": title or watch_slug.replace("-", " ").title(),
        "alt_title": _text(alt.group(1)) if alt else "", "poster": poster, "banner": banner,
        "type": _text(badge.group(1)) if badge else "", "status": _text(status.group(1)) if status else "",
        "rating": rating.group(1) if rating else "", "synopsis": _text(synopsis.group(1)) if synopsis else "",
        "genres": [g for g in genres if g], "info": info,
        "episodes": numbers, "first": numbers[0], "last": numbers[-1], "count": len(numbers), "declared": declared,
        "watch_url": f"{BASE}/watch/{watch_slug}/{numbers[0]}", "url": item_url(kind, slug),
    }


def load_anime(kind, slug, _deadline=None):
    """Open the anime (or movie) page and return its details + episode numbers; raises SiteError."""
    if kind not in KINDS or not SLUG_RE.match(slug or ""):
        raise SiteError("That search result is not a valid anime link.", "invalid")
    # Improvement 4: check cooldown
    info = cooldown.check_and_raise(BASE, error_class=None)
    if info:
        remaining = info.get("remaining", 0)
        time_str = f"about {remaining / 60:.0f} minute(s)" if remaining > 60 else f"about {remaining:.0f} seconds"
        raise SiteError(f"WitAnime is rate-limiting requests. Wait {time_str}.", "ratelimit")
    try:
        page = fetch_html(item_url(kind, slug), _deadline=_deadline)
    except SiteError as e:
        if e.code == "notfound":
            raise SiteError("This anime's page no longer exists on WitAnime.", "notfound")
        raise
    return parse_anime(page, slug, kind)



# ----------------------------------------------------------------------------------------------------------
# Title -> slug helpers used by wit_resolver (Phase 2)
# ----------------------------------------------------------------------------------------------------------
# What the saved real pages show about slugs (tests/fixtures): the page title is lower-cased, punctuation is DROPPED
# (not turned into a hyphen: "Fate/Grand Order" -> "fategrand-order"), spaces become single hyphens and a season is
# spelled "season-2". Other titles use "2nd-season", "second-season" or "season-3-part-2", so there is no single rule;
# slug_variants() therefore returns an ordered list of the plausible spellings and the resolver probes them.
_ORD_WORDS = {1: "first", 2: "second", 3: "third", 4: "fourth", 5: "fifth", 6: "sixth", 7: "seventh", 8: "eighth"}
_WORD_ORD = {v: k for k, v in _ORD_WORDS.items()}
_SEASON_RES = (
    re.compile(r"\b(?:final\s+)?season\s*(\d{1,2})\b", re.I),
    re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)\s+season\b", re.I),
    re.compile(r"\b(first|second|third|fourth|fifth|sixth|seventh|eighth)\s+season\b", re.I),
    re.compile(r"\bS(\d{1,2})\b"),
)
_PART_RES = (
    re.compile(r"\bpart\s*(\d{1,2})\b", re.I),
    re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)\s+(?:part|cour)\b", re.I),
    re.compile(r"\bcour\s*(\d{1,2})\b", re.I),
)


def ascii_fold(text):
    """'Pokémon' -> 'Pokemon'. Characters with no ASCII form (Japanese, Arabic) are dropped."""
    return unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode("ascii")


def _ordinal(n):
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


_MARK = " zzseasonmarkzz "


def _parse_markers(title):
    """-> (text with the season/part marker left where it was, season, part). The marker keeps the POSITION of the
    season words because WitAnime puts them before a subtitle: 'Ore dake Level Up na Ken Season 2 -Arise from the
    Shadow-' is /anime/ore-dake-level-up-na-ken-season-2-arise-from-the-shadow."""
    text = clean_query(title)
    season = part = None
    marked = False
    for rx in _SEASON_RES:
        m = rx.search(text)
        if m:
            raw = m.group(1).lower()
            season = _WORD_ORD.get(raw) or int(raw)
            text = text[:m.start()] + _MARK + text[m.end():]
            marked = True
            break
    for rx in _PART_RES:
        m = rx.search(text)
        if m:
            part = int(m.group(1))
            text = text[:m.start()] + ("" if marked else _MARK) + text[m.end():]
            break
    text = re.sub(r"\(\s*(?:19|20)\d{2}\s*\)", " ", text)           # a year in brackets is not part of a slug
    return text, season, part


def _tidy(text):
    return re.sub(r"\s*[-:–—]\s*$", "", " ".join(text.split())).strip(" -:–—")


def split_season(title):
    """-> (base title, season number or None, part number or None). 'Re:Zero 2nd Season Part 2' -> ('Re:Zero', 2, 2)."""
    text, season, part = _parse_markers(title)
    return _tidy(text.replace(_MARK, " ")), season, part


def slugify(text, punctuation="drop"):
    """Lower-case ASCII slug. punctuation='drop' removes marks ('Fate/Grand' -> 'fategrand'); 'hyphen' turns them into
    word breaks ('Re:Zero' -> 're-zero')."""
    t = ascii_fold(text).lower().replace("&", " and ").replace("'", "").replace("’", "")
    t = re.sub(r"[^a-z0-9\s-]+", "" if punctuation == "drop" else " ", t)
    return re.sub(r"-{2,}", "-", re.sub(r"[\s-]+", "-", t)).strip("-")


def _season_tails(season, part):
    tails = []
    if season and season > 1:
        word = _ORD_WORDS.get(season)
        tails = [f"season-{season}", f"{_ordinal(season)}-season"] + ([f"{word}-season"] if word else [])
        if part:
            tails = [f"{t}-part-{part}" for t in tails] + tails
    elif part:
        tails = [f"part-{part}", f"{_ordinal(part)}-part"]
    return tails


def slug_variants(title, limit=24):
    """Ordered, de-duplicated guesses for the /anime/{slug} of `title` (best guesses first)."""
    marked, season, part = _parse_markers(title)
    if not slugify(_tidy(marked.replace(_MARK, " ")), "drop"):
        return []                                            # nothing Latin to build a slug from (e.g. a Japanese title)
    out = []

    def add(value):
        value = re.sub(r"-{2,}", "-", (value or "")).strip("-")
        if value and value not in out and SLUG_RE.match(value):
            out.append(value)

    tails = _season_tails(season, part)
    for mode in ("drop", "hyphen"):
        whole = slugify(_tidy(marked.replace(_MARK, " ")), mode)
        pre, _sep, post = marked.partition(_MARK)
        pre_slug, post_slug = slugify(_tidy(pre), mode), slugify(_tidy(post), mode)
        stems = [whole]
        if whole.startswith("the-"):
            stems.append(whole[4:])
        for tail in tails:
            if post_slug:                                    # season before the subtitle (the site's usual layout)
                add(f"{pre_slug}-{tail}-{post_slug}")
            for stem in stems:                               # season at the end
                add(f"{stem}-{tail}")
        if not tails:
            for stem in stems:
                add(stem)
        if season == 1 or (season is None and part is None):
            add(f"{whole}-season-1")
    return out[:limit]


def probe_anime(slug, kind="anime", _deadline=None):
    """Open /anime/{slug} directly. -> parsed page dict, or None when there is no such page (or it lists no episodes).
    Other failures (offline, rate limit, robot check) are raised so the caller can stop instead of guessing on."""
    if not SLUG_RE.match(slug or ""):
        return None
    try:
        page = fetch_html(item_url(kind, slug), _deadline=_deadline)
    except SiteError as e:
        if e.code == "notfound":
            return None
        raise
    try:
        return parse_anime(page, slug, kind)
    except SiteError as e:
        if e.code == "no_episodes":
            return None
        raise


# /browse filters. The parameter names below are an ASSUMPTION (the live form could not be inspected while writing
# this): they mirror the filter labels the site exposes (genre, status, type, year, season, studio, version, country,
# source). They live in ONE place so the real names can be corrected without touching the resolver, and the resolver
# treats a failed or empty browse as "this strategy did not help", never as an error.
BROWSE_PARAM_MAP = {"type": "type", "status": "status", "year": "year", "season": "season", "studio": "studio",
                    "genre": "genre", "country": "country", "source": "source", "version": "version"}


def browse_url(filters):
    pairs = [(BROWSE_PARAM_MAP.get(k, k), str(v)) for k, v in (filters or {}).items() if str(v or "").strip()]
    return f"{BASE}/browse" + (("?" + urlencode(pairs, quote_via=quote)) if pairs else "")


def browse(filters, _deadline=None):
    """Cards from /browse for the given filters (same card markup as search). [] when nothing matched."""
    page = fetch_html(browse_url(filters), _deadline=_deadline)
    return parse_search(page)["results"]
