#!/usr/bin/env python3
"""
tmdb_client.py - The Movie Database (TMDB) search + details. No GUI, no 111477 logic.

  search(query)               -> result cards (movies and TV shows only) for "type while you search"
  reference(type, id)         -> everything the 111477 matcher needs: title, original title, year, type,
                                 alternative titles, origin country / language
  fetch_poster(url)           -> a poster as a data: URI (same idea as wit_search.fetch_image)

Credentials (first one found wins):
  1. environment variables  TMDB_TOKEN (v4 "API Read Access Token")  or  TMDB_API_KEY (v3 key)
  2. the per-user tmdb_config.json: {"token": "...", "api_key": "..."}

Politeness: a short gap between requests, an in-memory cache, and a back-off that honours "Retry-After"
when TMDB answers 429. Nothing here tries to get around a limit.
"""
import base64
import json
import os
import re
import threading
import time
from pathlib import Path

import requests

APP_DIR = Path(__file__).resolve().parent
API = os.environ.get("TMDB_API_BASE", "https://api.themoviedb.org/3").rstrip("/")
IMG_HOST = "image.tmdb.org"
IMG_BASE = f"https://{IMG_HOST}/t/p"
LANGUAGE = os.environ.get("TMDB_LANGUAGE", "en-US")
MAX_QUERY = 100
CACHE_TTL = 3600
MIN_GAP = 0.06                    # seconds between two requests (TMDB allows far more; this is just polite)
MAX_RETRIES = 3

_lock = threading.Lock()
_cache = {}
_last = [0.0]


class TmdbError(Exception):
    """A problem the user can understand. str(e) is the message shown in the app."""

    def __init__(self, message, code="error"):
        super().__init__(message)
        self.code = code


# ----------------------------------------------------------------------------------------------- credentials
def credentials():
    token = os.environ.get("TMDB_TOKEN", "").strip()
    key = os.environ.get("TMDB_API_KEY", "").strip()
    if not (token or key):
        try:
            config_path = Path(os.environ.get("WITDL_TMDB_CONFIG") or (APP_DIR / "tmdb_config.json"))
            cfg = json.loads(config_path.read_text(encoding="utf-8-sig"))
            token = str(cfg.get("token") or cfg.get("read_access_token") or "").strip()
            key = str(cfg.get("api_key") or "").strip()
        except (OSError, ValueError):
            pass
    return token, key


# ----------------------------------------------------------------------------------------------- HTTP
def _get(path, params=None):
    token, key = credentials()
    if not (token or key):
        raise TmdbError("TMDB is not set up: put your key in tmdb_config.json (see README).", "no_key")
    params = dict(params or {})
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    else:
        params["api_key"] = key
    ck = path + "?" + json.dumps(params, sort_keys=True)
    hit = _cache.get(ck)
    if hit and time.time() - hit[0] < CACHE_TTL:
        return hit[1]
    net_fail = False
    for attempt in range(MAX_RETRIES):
        with _lock:
            wait = _last[0] + MIN_GAP - time.time()
            if wait > 0:
                time.sleep(wait)
            _last[0] = time.time()
        try:
            r = requests.get(API + path, params=params, headers=headers, timeout=(8, 20))
        except requests.RequestException:
            net_fail = True
            if attempt + 1 < MAX_RETRIES:
                time.sleep(0.8 * (attempt + 1))
            continue
        net_fail = False
        if r.status_code == 200:
            try:
                data = r.json()
            except ValueError:
                raise TmdbError("TMDB sent an answer the program could not read.", "error")
            if len(_cache) > 300:
                _cache.clear()
            _cache[ck] = (time.time(), data)
            return data
        if r.status_code in (401, 403):
            raise TmdbError("TMDB refused the key. Check the token in tmdb_config.json.", "auth")
        if r.status_code == 404:
            raise TmdbError("TMDB does not have that title.", "not_found")
        if r.status_code == 429 or r.status_code >= 500:
            try:
                delay = float(r.headers.get("Retry-After", ""))
            except ValueError:
                delay = 1.5 * (2 ** attempt)
            if attempt + 1 < MAX_RETRIES:
                time.sleep(min(delay, 10))
            continue
        raise TmdbError(f"TMDB answered with an error ({r.status_code}).", "error")
    if net_fail:
        raise TmdbError("Could not reach TMDB. Check the internet connection.", "network")
    raise TmdbError("TMDB is busy or unreachable right now. Try again in a moment.", "busy")


# ----------------------------------------------------------------------------------------------- helpers
def clean_query(q):
    return re.sub(r"\s+", " ", (q or "")).strip()[:MAX_QUERY]


def _year(date):
    m = re.match(r"(\d{4})", date or "")
    return int(m.group(1)) if m else 0


def _short(text, n=240):
    text = re.sub(r"\s+", " ", text or "").strip()
    if len(text) <= n:
        return text
    cut = text[:n].rsplit(" ", 1)[0]
    return cut.rstrip(",;:- ") + "…"


def poster_url(path, size="w500"):
    return f"{IMG_BASE}/{size}{path}" if path and path.startswith("/") else ""


def card(item):
    """One TMDB search hit -> the dict the UI draws as a card (None if it is not a movie / TV show)."""
    mt = item.get("media_type")
    if mt not in ("movie", "tv") or not item.get("id"):
        return None
    movie = mt == "movie"
    title = item.get("title" if movie else "name") or item.get("original_title" if movie else "original_name") or ""
    orig = item.get("original_title" if movie else "original_name") or ""
    date = item.get("release_date" if movie else "first_air_date") or ""
    return {
        "id": item["id"], "media_type": mt, "type_label": "Movie" if movie else "TV show",
        "title": title, "original_title": orig if orig and orig != title else "",
        "year": _year(date), "overview": _short(item.get("overview")),
        "poster": poster_url(item.get("poster_path")),
        "rating": round(item.get("vote_average") or 0, 1) or None,
        "popularity": item.get("popularity") or 0,
        "country": list(item.get("origin_country") or []),
        "language": item.get("original_language") or "",
    }


# ----------------------------------------------------------------------------------------------- public API
def search(query, language=None):
    """-> {"results": [cards], "total": n}.  Movies and TV shows only, best (TMDB's order) first."""
    q = clean_query(query)
    if len(q) < 2:
        return {"results": [], "total": 0}
    data = _get("/search/multi", {"query": q, "include_adult": "false", "language": language or LANGUAGE, "page": 1})
    out, seen = [], set()
    for it in data.get("results") or []:
        c = card(it)
        if c and (c["media_type"], c["id"]) not in seen:
            seen.add((c["media_type"], c["id"]))
            out.append(c)
    return {"results": out[:20], "total": len(out)}


def alt_titles(details):
    """Every alternative title TMDB lists (movie: titles, tv: results) + translated titles."""
    block = details.get("alternative_titles") or {}
    names = [t.get("title") for t in (block.get("titles") or block.get("results") or [])]
    for tr in (details.get("translations") or {}).get("translations") or []:
        d = tr.get("data") or {}
        names += [d.get("title"), d.get("name")]
    out, seen = [], set()
    for n in names:
        n = (n or "").strip()
        if n and n.casefold() not in seen:
            seen.add(n.casefold())
            out.append(n)
    return out


def reference(media_type, tmdb_id, language=None):
    """The details the matcher needs (one request: details + alternative titles + translations)."""
    if media_type not in ("movie", "tv"):
        raise TmdbError("That result is not a movie or a TV show.", "error")
    d = _get(f"/{media_type}/{int(tmdb_id)}",
             {"language": language or LANGUAGE, "append_to_response": "alternative_titles,translations"})
    movie = media_type == "movie"
    title = d.get("title" if movie else "name") or ""
    orig = d.get("original_title" if movie else "original_name") or ""
    date = d.get("release_date" if movie else "first_air_date") or ""
    ref = {
        "tmdb_id": d.get("id") or int(tmdb_id), "media_type": media_type,
        "title": title, "original_title": orig, "year": _year(date),
        "titles": alt_titles(d), "tagline": d.get("tagline") or "",
        "overview": _short(d.get("overview"), 400), "poster": poster_url(d.get("poster_path")),
        "rating": round(d.get("vote_average") or 0, 1) or None,
        "origin_country": list(d.get("origin_country") or [c.get("iso_3166_1") for c in d.get("production_countries") or []]),
        "original_language": d.get("original_language") or "",
        "genres": [g.get("name") for g in d.get("genres") or [] if g.get("name")],
        "seasons": d.get("number_of_seasons") or 0,
        "collection": ({"id": (d.get("belongs_to_collection") or {}).get("id"), "name": (d.get("belongs_to_collection") or {}).get("name")} if movie and d.get("belongs_to_collection") else None),
    }
    if not ref["title"] and not ref["original_title"]:
        raise TmdbError("TMDB returned no title for that entry.", "error")
    return ref



def collection(collection_id):
    """Return the movie parts of a TMDB collection in release order."""
    data = _get(f"/collection/{int(collection_id)}", {"language": LANGUAGE})
    items = [card({**x, "media_type": "movie"}) for x in (data.get("parts") or [])]
    items = [x for x in items if x]
    items.sort(key=lambda x: (x.get("year") or 0, x.get("title") or ""))
    return {"id": data.get("id"), "name": data.get("name") or "Collection", "overview": _short(data.get("overview"), 320), "movies": items}


def recommendations(media_type, tmdb_id):
    """Return up to four recommended movies or TV shows from TMDB."""
    if media_type not in ("movie", "tv"):
        raise TmdbError("That result is not a movie or a TV show.", "error")
    data = _get(f"/{media_type}/{int(tmdb_id)}/recommendations", {"language": LANGUAGE, "page": 1})
    out = []
    for item in data.get("results") or []:
        c = card({**item, "media_type": media_type})
        if c:
            out.append(c)
        if len(out) == 4:
            break
    return out


def fetch_poster(url):
    """A TMDB poster as a data: URI. Only image.tmdb.org is allowed."""
    from urllib.parse import urlparse
    p = urlparse(url or "")
    if p.scheme != "https" or p.netloc != IMG_HOST:
        raise TmdbError("Not a TMDB image address.", "error")
    try:
        r = requests.get(url, timeout=(8, 20))
    except requests.RequestException:
        raise TmdbError("Could not download the poster.", "network")
    if r.status_code != 200 or not r.content or len(r.content) > 3_000_000:
        raise TmdbError("Could not download the poster.", "error")
    ctype = (r.headers.get("Content-Type") or "image/jpeg").split(";")[0]
    if not ctype.startswith("image/"):
        raise TmdbError("Not an image.", "error")
    return f"data:{ctype};base64," + base64.b64encode(r.content).decode("ascii")
