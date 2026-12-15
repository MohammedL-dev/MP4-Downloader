"""Metadata providers for the local Media Library.

Ordinary TV uses TMDB. Anime uses Tenrai/MAL and AniList only. This module
never inspects download-site pages or the 111477 index/matcher.
"""
from __future__ import annotations

import re
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
from typing import Any

import requests
import tmdb_client

API = "https://api.themoviedb.org/3"
TENRAI_API = "https://api.tenrai.org/v1"
ANILIST_API = "https://graphql.anilist.co"
LANGUAGE = "en-US"
TIMEOUT = (6, 15)
CACHE_TTL = 6 * 60 * 60
ANIME_CACHE_TTL = 12 * 60 * 60
_lock = threading.RLock()
_cache: dict[str, tuple[float, Any]] = {}
_anime_cache: dict[str, tuple[float, Any]] = {}
_last_request = 0.0
_last_tenrai_request = 0.0
_last_anilist_request = 0.0


class LibraryMetadataError(Exception):
    def __init__(self, message: str, code: str = "metadata_error"):
        super().__init__(message)
        self.code = code


def _normalise(value: str) -> str:
    value = str(value or "").casefold()
    value = value.replace("&", " and ")
    return re.sub(r"[^a-z0-9]+", "", value)


def _title_score(wanted: str, candidate: str) -> float:
    a, b = _normalise(wanted), _normalise(candidate)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    # Subtitle-heavy TMDB titles are common (e.g. a short local folder name
    # against a full international title). Only accept the short-name prefix
    # when it ends on a token-like boundary in the original candidate.
    if b.startswith(a) and len(a) >= 4:
        return 0.95
    if a.startswith(b) and len(b) >= 4:
        return 0.93
    return SequenceMatcher(None, a, b).ratio()


def _request(path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    global _last_request
    token, key = tmdb_client.credentials()
    if not (token or key):
        raise LibraryMetadataError("TMDB is not configured.", "no_credentials")
    query = dict(params or {})
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    else:
        query["api_key"] = key
    cache_key = path + "?" + repr(sorted(query.items()))
    now = time.time()
    with _lock:
        cached = _cache.get(cache_key)
        if cached and now - cached[0] < CACHE_TTL:
            return cached[1]
        wait = _last_request + 0.12 - now
        if wait > 0:
            time.sleep(wait)
        _last_request = time.time()
    try:
        response = requests.get(API + path, params=query, headers=headers, timeout=TIMEOUT)
    except requests.RequestException as exc:
        raise LibraryMetadataError("TMDB could not be reached.", "network") from exc
    if response.status_code in (401, 403):
        raise LibraryMetadataError("TMDB rejected the configured credentials.", "auth")
    if response.status_code == 404:
        raise LibraryMetadataError("TMDB has no matching record.", "not_found")
    if response.status_code == 429:
        raise LibraryMetadataError("TMDB rate limit reached. Try again later.", "rate_limited")
    if response.status_code != 200:
        raise LibraryMetadataError(f"TMDB returned HTTP {response.status_code}.", "http_error")
    try:
        data = response.json()
    except ValueError as exc:
        raise LibraryMetadataError("TMDB returned invalid JSON.", "invalid_response") from exc
    if not isinstance(data, dict):
        raise LibraryMetadataError("TMDB returned an unexpected response.", "invalid_response")
    with _lock:
        if len(_cache) > 500:
            _cache.clear()
        _cache[cache_key] = (time.time(), data)
    return data


def resolve_tv_show(title: str) -> dict[str, Any] | None:
    """Resolve a local series title only when the search result is unambiguous.

    Returns TMDB details plus the Library category ('anime' or 'tv'). No match
    is a normal outcome; callers should retain their current category.
    """
    query = str(title or "").strip()
    if len(_normalise(query)) < 3:
        return None
    data = _request("/search/tv", {"query": query, "include_adult": "false", "language": LANGUAGE, "page": 1})
    results = [x for x in (data.get("results") or []) if isinstance(x, dict) and x.get("id")]
    ranked = []
    for result in results[:20]:
        score = max(
            _title_score(query, result.get("name") or ""),
            _title_score(query, result.get("original_name") or ""),
        )
        ranked.append((score, result))
    ranked.sort(key=lambda row: row[0], reverse=True)
    if not ranked or ranked[0][0] < 0.88:
        return None
    if len(ranked) > 1 and ranked[0][0] - ranked[1][0] < 0.045 and ranked[0][0] < 0.99:
        return None

    hit = ranked[0][1]
    details = _request(f"/tv/{int(hit['id'])}", {"language": LANGUAGE})
    genres = {str(g.get("name", "")).casefold() for g in details.get("genres") or [] if isinstance(g, dict)}
    countries = {str(c).upper() for c in (details.get("origin_country") or [])}
    original_language = str(details.get("original_language") or "").lower()
    is_japanese_animation = "animation" in genres and ("JP" in countries or original_language == "ja")
    poster = details.get("poster_path") or hit.get("poster_path") or ""
    return {
        "tmdb_id": int(details.get("id") or hit["id"]),
        "tmdb_title": details.get("name") or hit.get("name") or query,
        "year": int(str(details.get("first_air_date") or hit.get("first_air_date") or "")[:4] or 0),
        "category": "anime" if is_japanese_animation else "tv",
        "poster_url": tmdb_client.poster_url(poster) if poster else "",
        "rating": _rating(details.get("vote_average") or hit.get("vote_average")),
        "seasons": [
            {
                "season_number": int(season.get("season_number")),
                "episode_count": int(season.get("episode_count") or 0),
                "rating": _rating(season.get("vote_average")),
            }
            for season in (details.get("seasons") or [])
            if isinstance(season, dict) and season.get("season_number") is not None
            and int(season.get("episode_count") or 0) > 0
        ],
        "season_numbers": [
            int(s.get("season_number")) for s in (details.get("seasons") or [])
            if isinstance(s, dict) and s.get("season_number") is not None and int(s.get("episode_count") or 0) > 0
        ],
        "metadata_source": "tmdb",
    }


def _rating(value):
    try:
        rating = float(value)
    except (TypeError, ValueError):
        return None
    return round(rating, 1) if rating > 0 else None


def fetch_tv_show_details(tmdb_id: int) -> dict[str, Any]:
    """Return the current show-level rating and season summaries for a TMDB ID."""
    details = _request(f"/tv/{int(tmdb_id)}", {"language": LANGUAGE})
    return {
        "tmdb_id": int(details.get("id") or tmdb_id),
        "rating": _rating(details.get("vote_average")),
        "seasons": [
            {
                "season_number": int(season.get("season_number")),
                "episode_count": int(season.get("episode_count") or 0),
                "rating": _rating(season.get("vote_average")),
            }
            for season in (details.get("seasons") or [])
            if isinstance(season, dict) and season.get("season_number") is not None
            and int(season.get("episode_count") or 0) > 0
        ],
    }


def fetch_episode_titles(tmdb_id: int, seasons: list[int] | None = None) -> dict[tuple[int, int], dict[str, Any]]:
    """Return the complete episode timeline (or requested seasons) from TMDB.

    ``seasons=None`` discovers every non-empty season from the TV details
    endpoint. This is important when the user only has a few episodes on disk:
    local files must not define how much of the show's episode schedule exists.
    """
    if seasons is None:
        details = _request(f"/tv/{int(tmdb_id)}", {"language": LANGUAGE})
        seasons = [
            int(item["season_number"])
            for item in (details.get("seasons") or [])
            if isinstance(item, dict)
            and item.get("season_number") is not None
            and int(item.get("episode_count") or 0) > 0
        ]
    output: dict[tuple[int, int], dict[str, str]] = {}
    for season in sorted({int(s) for s in seasons if int(s) >= 0}):
        data = _request(f"/tv/{int(tmdb_id)}/season/{season}", {"language": LANGUAGE})
        season_rating = _rating(data.get("vote_average"))
        for episode in data.get("episodes") or []:
            if not isinstance(episode, dict):
                continue
            number = episode.get("episode_number")
            name = str(episode.get("name") or "").strip()
            air_date = str(episode.get("air_date") or "")
            if number is None:
                continue
            # Keep the full season schedule, including future-dated episodes.
            # The Library UI marks those as Upcoming rather than Not downloaded.
            # Keep the episode number even when its label is generic or absent:
            # it still tells the Library that the episode exists in this season.
            if re.fullmatch(r"(?:episode|ep)\s*\d+", name, re.I):
                name = ""
            output[(season, int(number))] = {
                "title": name,
                "air_date": air_date,
                "rating": _rating(episode.get("vote_average")),
                "season_rating": season_rating,
            }
    return output


# --------------------------------------------------------------------------------------
# Anime-specific metadata providers
#
# TMDB remains useful for ordinary television, but anime matching and episode metadata
# are better served by Tenrai (MAL catalogue data) and AniList (cross-catalogue metadata).
# All provider calls are read-only, cached, and deliberately rate-limited.


def _cached_anime(key: str):
    with _lock:
        entry = _anime_cache.get(key)
        if entry and time.time() - entry[0] < ANIME_CACHE_TTL:
            return entry[1]
    return None


def _store_anime(key: str, value: Any) -> Any:
    with _lock:
        if len(_anime_cache) > 800:
            cutoff = time.time() - ANIME_CACHE_TTL
            for old_key, entry in list(_anime_cache.items()):
                if entry[0] < cutoff:
                    _anime_cache.pop(old_key, None)
            if len(_anime_cache) > 800:
                _anime_cache.clear()
        _anime_cache[key] = (time.time(), value)
    return value


def _provider_get(url: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    """GET a public anime API endpoint with a small shared cache and rate limit."""
    global _last_tenrai_request
    query = dict(params or {})
    cache_key = "GET " + url + "?" + repr(sorted(query.items()))
    cached = _cached_anime(cache_key)
    if cached is not None:
        return cached
    with _lock:                                  # reserve a time slot under the lock, wait for it OUTSIDE the lock
        now = time.time()
        slot = max(now, _last_tenrai_request + 0.51)   # Stay below the public 120 requests/minute cap.
        _last_tenrai_request = slot
    if slot > now:
        time.sleep(slot - now)
    try:
        response = requests.get(url, params=query, headers={"Accept": "application/json"}, timeout=TIMEOUT)
    except requests.RequestException as exc:
        raise LibraryMetadataError("Tenrai could not be reached.", "network") from exc
    if response.status_code == 404:
        raise LibraryMetadataError("Tenrai has no matching anime record.", "not_found")
    if response.status_code == 429:
        raise LibraryMetadataError("Tenrai rate limit reached. Try again later.", "rate_limited")
    if response.status_code != 200:
        raise LibraryMetadataError(f"Tenrai returned HTTP {response.status_code}.", "http_error")
    try:
        data = response.json()
    except ValueError as exc:
        raise LibraryMetadataError("Tenrai returned invalid JSON.", "invalid_response") from exc
    if not isinstance(data, dict):
        raise LibraryMetadataError("Tenrai returned an unexpected response.", "invalid_response")
    return _store_anime(cache_key, data)


def _anilist_graphql(query: str, variables: dict[str, Any], cache_key: str) -> dict[str, Any]:
    """Call AniList GraphQL; a long spacing avoids its temporarily reduced public cap."""
    global _last_anilist_request
    cache_key = "ANILIST " + cache_key
    cached = _cached_anime(cache_key)
    if cached is not None:
        return cached
    with _lock:
        now = time.time()
        slot = max(now, _last_anilist_request + 2.1)
        _last_anilist_request = slot
    if slot > now:
        time.sleep(slot - now)
    try:
        response = requests.post(
            ANILIST_API,
            json={"query": query, "variables": variables},
            headers={"Accept": "application/json", "Content-Type": "application/json"},
            timeout=TIMEOUT,
        )
    except requests.RequestException as exc:
        raise LibraryMetadataError("AniList could not be reached.", "network") from exc
    if response.status_code == 429:
        raise LibraryMetadataError("AniList rate limit reached. Try again later.", "rate_limited")
    if response.status_code != 200:
        raise LibraryMetadataError(f"AniList returned HTTP {response.status_code}.", "http_error")
    try:
        payload = response.json()
    except ValueError as exc:
        raise LibraryMetadataError("AniList returned invalid JSON.", "invalid_response") from exc
    if not isinstance(payload, dict) or payload.get("errors"):
        raise LibraryMetadataError("AniList returned a GraphQL error.", "invalid_response")
    data = payload.get("data")
    if not isinstance(data, dict):
        raise LibraryMetadataError("AniList returned an unexpected response.", "invalid_response")
    return _store_anime(cache_key, data)


def _anime_candidates_from_tenrai(data: dict[str, Any]) -> list[dict[str, Any]]:
    results = data.get("data") or []
    if isinstance(results, dict):
        results = [results]
    return [dict(x) for x in results if isinstance(x, dict) and x.get("mal_id")]


def _anime_title_score(wanted: str, candidate: str) -> float:
    def normalise(value):
        value = unicodedata.normalize("NFKC", str(value or "")).casefold()
        return "".join(char for char in value if char.isalnum())
    a, b = normalise(wanted), normalise(candidate)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if b.startswith(a) and len(a) >= 4:
        return 0.95
    if a.startswith(b) and len(b) >= 4:
        return 0.93
    return SequenceMatcher(None, a, b).ratio()


def _anime_title_candidates(record: dict[str, Any]) -> list[str]:
    values = [record.get("title"), record.get("title_english"), record.get("title_japanese")]
    values.extend(record.get("title_synonyms") or [])
    for item in record.get("titles") or []:
        if isinstance(item, dict):
            values.append(item.get("title"))
    return [str(value).strip() for value in values if str(value or "").strip()]


def _anime_search_card_from_tenrai(record: dict[str, Any], query: str) -> dict[str, Any]:
    titles = _anime_title_candidates(record)
    title = str(record.get("title_english") or record.get("title") or (titles[0] if titles else "")).strip()
    year = record.get("year") or 0
    try:
        year = int(year or 0)
    except (TypeError, ValueError):
        year = 0
    return {
        "title": title,
        "original_title": str(record.get("title") or "").strip(),
        "year": year,
        "episodes": int(record.get("episodes") or 0),
        "rating": _rating(record.get("score")),
        "poster": _record_image(record),
        "mal_id": int(record.get("mal_id") or 0),
        "anilist_id": 0,
        "source": "Tenrai / MyAnimeList",
        "match": round(max((_anime_title_score(query, name) for name in titles), default=0.0) * 100),
    }


def _anime_search_card_from_anilist(record: dict[str, Any], query: str) -> dict[str, Any]:
    titles = record.get("title") or {}
    names = [titles.get("english"), titles.get("romaji"), titles.get("native")]
    title = str(titles.get("english") or titles.get("romaji") or titles.get("native") or "").strip()
    year = ((record.get("startDate") or {}).get("year") or 0)
    score = _rating(record.get("averageScore"))
    try:
        year = int(year or 0)
    except (TypeError, ValueError):
        year = 0
    return {
        "title": title,
        "original_title": str(titles.get("romaji") or titles.get("native") or "").strip(),
        "year": year,
        "episodes": int(record.get("episodes") or 0),
        "rating": round(score / 10, 1) if score is not None else None,
        "poster": _poster_from_anilist(record),
        "mal_id": int(record.get("idMal") or 0),
        "anilist_id": int(record.get("id") or 0),
        "source": "AniList",
        "match": round(max((_anime_title_score(query, name) for name in names if name), default=0.0) * 100),
    }


def search_anime_catalogues(title: str) -> dict[str, Any]:
    """Search Tenrai and AniList independently for the Anime-category picker.

    Results intentionally remain in separate provider lists: anime catalogue
    matches are never mixed with TMDB TV/movie matches.
    """
    query = re.sub(r"\s+", " ", str(title or "")).strip()[:100]
    if len(query) < 2:
        return {"tenrai": [], "anilist": [], "errors": []}
    cache_key = "search-anime-catalogues:" + _normalise(query)
    cached = _cached_anime(cache_key)
    if cached is not None:
        return cached

    def tenrai_search():
        data = _provider_get(TENRAI_API + "/anime", {"q": query, "limit": 12})
        cards = [_anime_search_card_from_tenrai(row, query) for row in _anime_candidates_from_tenrai(data)]
        cards = [card for card in cards if card["title"]]
        cards.sort(key=lambda card: (-card["match"], card["title"].casefold()))
        return cards[:12]

    def anilist_search():
        fields = _anilist_media_fields()
        gql = ("query ($search: String!) { Page(page: 1, perPage: 12) { media(search: $search, "
               "type: ANIME, sort: SEARCH_MATCH) { " + fields + " } } }")
        data = _anilist_graphql(gql, {"search": query}, "picker-search-" + _normalise(query))
        rows = ((data.get("Page") or {}).get("media") or [])
        cards = [_anime_search_card_from_anilist(row, query) for row in rows if isinstance(row, dict)]
        cards = [card for card in cards if card["title"]]
        cards.sort(key=lambda card: (-card["match"], card["title"].casefold()))
        return cards[:12]

    errors: list[str] = []
    tenrai: list[dict[str, Any]] = []
    anilist: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=2, thread_name_prefix="anime-search") as pool:
        jobs = {"tenrai": pool.submit(tenrai_search), "anilist": pool.submit(anilist_search)}
        for provider, future in jobs.items():
            try:
                value = future.result()
                if provider == "tenrai":
                    tenrai = value
                else:
                    anilist = value
            except LibraryMetadataError as exc:
                errors.append(f"{provider}: {exc}")
            except Exception as exc:
                errors.append(f"{provider}: {exc}")
    result = {"tenrai": tenrai, "anilist": anilist, "errors": errors}
    return _store_anime(cache_key, result)


def resolve_tenrai_mal_id(title: str) -> int:
    """Find a confident Tenrai/MAL ID for an AniList franchise entry by title."""
    query = re.sub(r"\s+", " ", str(title or "")).strip()[:100]
    if len(query) < 2:
        return 0
    cache_key = "tenrai-mal-id:" + _normalise(query)
    cached = _cached_anime(cache_key)
    if cached is not None:
        return int(cached or 0)
    try:
        data = _provider_get(TENRAI_API + "/anime", {"q": query, "limit": 10})
    except LibraryMetadataError:
        return 0
    ranked = []
    for record in _anime_candidates_from_tenrai(data):
        score = max((_anime_title_score(query, name) for name in _anime_title_candidates(record)), default=0.0)
        ranked.append((score, int(record.get("mal_id") or 0)))
    ranked.sort(reverse=True)
    mal_id = ranked[0][1] if ranked and ranked[0][0] >= 0.76 else 0
    _store_anime(cache_key, mal_id)
    return mal_id


def _record_image(record: dict[str, Any]) -> str:
    images = record.get("images") or {}
    for fmt in ("webp", "jpg"):
        sizes = images.get(fmt) or {}
        for key in ("large_image_url", "image_url", "small_image_url"):
            value = sizes.get(key)
            if value:
                return str(value)
    return ""


def _ani_rating(value):
    score = _rating(value)
    return score


def _poster_from_anilist(record: dict[str, Any] | None) -> str:
    if not isinstance(record, dict):
        return ""
    cover = record.get("coverImage") or {}
    return str(cover.get("extraLarge") or cover.get("large") or "")


def _anilist_media_fields():
    return """id idMal title { romaji english native } coverImage { extraLarge large } averageScore episodes format startDate { year }"""


def _fetch_anilist_by_mal(mal_id: int) -> dict[str, Any] | None:
    query = "query ($malId: Int!) { Media(idMal: $malId, type: ANIME) { " + _anilist_media_fields() + " relations { edges { relationType node { id idMal type format episodes startDate { year } title { romaji english } coverImage { extraLarge large } averageScore } } } } }"
    try:
        data = _anilist_graphql(query, {"malId": int(mal_id)}, f"media-mal-{int(mal_id)}")
    except LibraryMetadataError:
        return None
    record = data.get("Media")
    return record if isinstance(record, dict) else None


def _fetch_anilist_by_id(anilist_id: int) -> dict[str, Any] | None:
    if not anilist_id:
        return None
    query = "query ($id: Int!) { Media(id: $id, type: ANIME) { id idMal type format episodes startDate { year } title { romaji english } coverImage { extraLarge large } relations { edges { relationType node { id idMal type format episodes startDate { year } title { romaji english } coverImage { extraLarge large } averageScore } } } } }"
    try:
        data = _anilist_graphql(query, {"id": int(anilist_id)}, f"media-id-{int(anilist_id)}")
    except LibraryMetadataError:
        return None
    record = data.get("Media")
    return record if isinstance(record, dict) else None


def _fetch_anilist_by_ids(anilist_ids: list[int]) -> dict[int, dict[str, Any]]:
    """Fetch a layer of related AniList entries in one GraphQL request."""
    ids_set: set[int] = set()
    for value in anilist_ids:
        try:
            number = int(value or 0)
        except (TypeError, ValueError):
            continue
        if number > 0:
            ids_set.add(number)
    ids = sorted(ids_set)[:50]
    if not ids:
        return {}
    fields = (
        "id idMal type format episodes startDate { year } title { romaji english } "
        "coverImage { extraLarge large } averageScore relations { edges { relationType "
        "node { id idMal type format episodes startDate { year } title { romaji english } "
        "coverImage { extraLarge large } averageScore } } }"
    )
    query = ("query ($ids: [Int]) { Page(page: 1, perPage: 50) { "
             "media(id_in: $ids, type: ANIME) { " + fields + " } } }")
    try:
        data = _anilist_graphql(query, {"ids": ids}, "media-ids-" + "-".join(map(str, ids)))
    except LibraryMetadataError:
        return {}
    rows = ((data.get("Page") or {}).get("media") or [])
    return {int(row["id"]): row for row in rows if isinstance(row, dict) and row.get("id")}


def _tenrai_relations(mal_id: int) -> list[dict[str, Any]]:
    """Read related anime from Tenrai when AniList has no usable relation graph."""
    if not mal_id:
        return []
    try:
        payload = _provider_get(TENRAI_API + f"/anime/{int(mal_id)}/relations", {"sfw": "true"})
    except LibraryMetadataError:
        return []
    relation_names = {
        "sequel": "SEQUEL", "prequel": "PREQUEL", "side story": "SIDE_STORY",
        "spin-off": "SPIN_OFF", "spin off": "SPIN_OFF", "parent story": "PARENT",
        "alternative version": "ALTERNATIVE", "alternative setting": "ALTERNATIVE",
    }
    output = []
    for group in payload.get("data") or []:
        if not isinstance(group, dict):
            continue
        relation = relation_names.get(str(group.get("relation") or "").strip().casefold(), "")
        entries = group.get("entry") or []
        if isinstance(entries, dict):
            entries = [entries]
        for entry in entries:
            if not isinstance(entry, dict) or str(entry.get("type") or "anime").casefold() != "anime":
                continue
            try:
                related_id = int(entry.get("mal_id") or 0)
            except (TypeError, ValueError):
                related_id = 0
            if related_id and relation:
                output.append({"mal_id": related_id, "title": str(entry.get("name") or ""), "relation": relation})
    return output


def _title_candidates_for_anilist(title: str) -> dict[str, Any] | None:
    query = "query ($search: String!) { Page(page: 1, perPage: 8) { media(search: $search, type: ANIME, sort: SEARCH_MATCH) { " + _anilist_media_fields() + " } } }"
    try:
        data = _anilist_graphql(query, {"search": str(title)[:100]}, "search-" + _normalise(title))
    except LibraryMetadataError:
        return None
    rows = ((data.get("Page") or {}).get("media") or [])
    ranked = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        titles = row.get("title") or {}
        names = [titles.get("english"), titles.get("romaji"), titles.get("native")]
        score = max((_anime_title_score(title, name) for name in names if name), default=0.0)
        ranked.append((score, row))
    ranked.sort(key=lambda pair: pair[0], reverse=True)
    if not ranked or ranked[0][0] < 0.78:
        return None
    if len(ranked) > 1 and ranked[0][0] - ranked[1][0] < 0.035 and ranked[0][0] < 0.99:
        return None
    return ranked[0][1]


def resolve_anime(title: str, aliases: list[str] | None = None, year: int | None = None) -> dict[str, Any] | None:
    """Resolve anime to MAL/Tenrai first, then AniList; reject weak title matches.

    Returns normalized IDs, a 10-point show score, poster, episode count, year,
    provider labels, and AniList relation edges. No credentials are required.
    """
    queries = list(dict.fromkeys(str(x).strip() for x in [title, *(aliases or [])] if str(x or "").strip()))
    if not queries:
        return None
    cache_key = "resolve-anime:" + "|".join(_normalise(x) for x in queries) + ":" + str(year or 0)
    cached = _cached_anime(cache_key)
    if cached is not None:
        return cached

    mal_record = None
    best_score = 0.0
    best_query = ""
    tenrai_unavailable = False
    for query in queries[:4]:
        try:
            candidates = _anime_candidates_from_tenrai(_provider_get(TENRAI_API + "/anime", {"q": query, "limit": 10}))
        except LibraryMetadataError as exc:
            if exc.code in {"network", "rate_limited"}:
                tenrai_unavailable = True
                break
            continue
        for candidate in candidates:
            score = max((_anime_title_score(query, name) for name in _anime_title_candidates(candidate)), default=0.0)
            if year and candidate.get("year"):
                try:
                    delta = abs(int(candidate.get("year")) - int(year))
                    if delta > 2:
                        score -= 0.08
                except (TypeError, ValueError):
                    pass
            if score > best_score:
                best_score, mal_record, best_query = score, candidate, query
        if best_score >= 0.995:
            break
    # Do not let a short generic show title resolve to a similarly named series.
    if mal_record and best_score < 0.76:
        mal_record = None

    anilist_record = None
    if mal_record:
        try:
            mal_id = int(mal_record.get("mal_id") or 0)
        except (TypeError, ValueError):
            mal_id = 0
        if mal_id:
            anilist_record = _fetch_anilist_by_mal(mal_id)
    else:
        for query in queries[:1] if tenrai_unavailable else queries[:3]:
            anilist_record = _title_candidates_for_anilist(query)
            if anilist_record:
                break
            if tenrai_unavailable:
                break
        mal_id = int(anilist_record.get("idMal") or 0) if anilist_record else 0
        if mal_id:
            try:
                candidates = _anime_candidates_from_tenrai(_provider_get(TENRAI_API + "/anime", {"q": queries[0], "limit": 10}))
                mal_record = next((x for x in candidates if int(x.get("mal_id") or 0) == mal_id), None)
            except (LibraryMetadataError, TypeError, ValueError):
                mal_record = None

    if not mal_record and not anilist_record:
        return None

    mal_id = int((mal_record or {}).get("mal_id") or (anilist_record or {}).get("idMal") or 0)
    anilist_id = int((anilist_record or {}).get("id") or 0)
    # A MAL lookup already requests relation edges. Only the title-search path
    # needs a follow-up detail request; repeating the same query after an empty
    # edge list added a full AniList rate-limit wait without adding information.
    if anilist_id and not mal_record:
        expanded = _fetch_anilist_by_id(anilist_id)
        if expanded:
            anilist_record = expanded
    ani_titles = (anilist_record or {}).get("title") or {}
    title_value = (ani_titles.get("english") or ani_titles.get("romaji")
                   or (mal_record or {}).get("title_english") or (mal_record or {}).get("title") or title)
    mal_score = _rating((mal_record or {}).get("score"))
    ani_score = _rating((anilist_record or {}).get("averageScore"))
    anime_rating = mal_score if mal_score is not None else (round(ani_score / 10, 1) if ani_score else None)
    year_value = (mal_record or {}).get("year") or ((anilist_record or {}).get("startDate") or {}).get("year") or year or 0
    try:
        year_value = int(year_value or 0)
    except (ValueError, TypeError):
        year_value = 0
    poster = _poster_from_anilist(anilist_record) or _record_image(mal_record or {})
    episode_count = (mal_record or {}).get("episodes") or (anilist_record or {}).get("episodes") or 0
    # Expand the main AniList prequel/sequel chain. Movies remain separate
    # franchise entries and are never appended to an episode timeline.
    relations = []
    seen_ids = {anilist_id} if anilist_id else set()
    queue = [anilist_record] if anilist_record else []
    depth = 0
    while queue and len(relations) < 40 and depth <= 8:
        next_ids: set[int] = set()
        for parent in queue:
            if not isinstance(parent, dict):
                continue
            for edge in ((parent.get('relations') or {}).get('edges') or []):
                node = edge.get('node') if isinstance(edge, dict) else None
                if not isinstance(node, dict) or str(node.get('type') or '').upper() != 'ANIME':
                    continue
                relation = str(edge.get('relationType') or 'RELATED').upper()
                node_id = int(node.get('id') or 0)
                names = node.get('title') or {}
                fmt = str(node.get('format') or '').upper()
                year = int((node.get('startDate') or {}).get('year') or 0)
                anilist_score = _rating(node.get('averageScore'))
                entry = {
                    'id': node_id, 'anilist_id': node_id, 'mal_id': node.get('idMal'),
                    'title': names.get('english') or names.get('romaji') or '',
                    'relation': relation, 'format': fmt,
                    'episodes': int(node.get('episodes') or 0), 'year': year,
                    'poster': _poster_from_anilist(node),
                    'rating': round(anilist_score / 10, 1) if anilist_score else None,
                    'kind': 'movie' if fmt == 'MOVIE' else 'series',
                }
                if entry['title'] and not any(x.get('anilist_id') == node_id for x in relations):
                    relations.append(entry)
                if node_id and node_id not in seen_ids and relation in {'PREQUEL', 'SEQUEL'}:
                    seen_ids.add(node_id)
                    next_ids.add(node_id)
        # AniList's public API has a conservative request allowance. Fetch all
        # sequel/prequel details for this level together instead of paying one
        # full-rate-limit wait per relation.
        if not next_ids:
            break
        expanded = _fetch_anilist_by_ids(sorted(next_ids))
        queue = [expanded[value] for value in sorted(next_ids) if value in expanded]
        depth += 1
    if not relations and mal_id:
        relations = _tenrai_relations(mal_id)

    sequel_entries = [x for x in relations if x.get('kind') != 'movie' and x.get('relation') in {'PREQUEL', 'SEQUEL'} and int(x.get('anilist_id') or 0) != anilist_id]
    current_entry = {
        'title': str(title_value or title), 'year': year_value, 'anilist_id': anilist_id,
        'mal_id': mal_id, 'relation': 'CURRENT', 'kind': 'series',
        'format': str((anilist_record or {}).get('format') or 'TV'),
        'episodes': int(episode_count or 0), 'poster': poster,
    }
    if anilist_id:
        continuity = sequel_entries + [current_entry]
        continuity.sort(key=lambda x: (int(x.get('year') or 9999), int(x.get('anilist_id') or 0)))
        for index, entry in enumerate(continuity, 1):
            entry['season_number'] = index
        if not any(int(x.get('anilist_id') or 0) == anilist_id for x in relations):
            relations.append(current_entry)
    result = {
        "mal_id": mal_id, "anilist_id": anilist_id,
        "title": str(title_value or title), "year": year_value,
        "episodes": int(episode_count or 0), "rating": anime_rating,
        "mal_rating": mal_score, "anilist_rating": round(ani_score / 10, 1) if ani_score else None,
        "poster_url": poster, "metadata_source": "tenrai+anilist" if mal_record and anilist_record else ("tenrai" if mal_record else "anilist"),
        "relations": relations,
    }
    return _store_anime(cache_key, result)


def fetch_anime_episode_titles(mal_id: int) -> dict[int, dict[str, Any]]:
    """Fetch every paginated Tenrai episode entry for a MAL anime ID."""
    if not mal_id:
        return {}
    key = f"episodes:{int(mal_id)}"
    cached = _cached_anime(key)
    if cached is not None:
        return cached
    output: dict[int, dict[str, Any]] = {}
    complete = True
    for page in range(1, 201):
        try:
            try:
                data = _provider_get(TENRAI_API + f"/anime/{int(mal_id)}/episodes", {"page": page})
            except LibraryMetadataError as exc:
                if exc.code != "rate_limited":
                    raise
                time.sleep(2.5)                      # one patient retry; a rate limit usually clears within seconds
                data = _provider_get(TENRAI_API + f"/anime/{int(mal_id)}/episodes", {"page": page})
        except LibraryMetadataError:
            if page == 1:
                raise
            complete = False                         # keep the pages already read instead of losing every title
            break
        for episode in data.get("data") or []:
            if not isinstance(episode, dict) or not episode.get("mal_id"):
                continue
            try:
                number = int(episode.get("mal_id"))
            except (TypeError, ValueError):
                continue
            title = str(episode.get("title") or episode.get("title_romanji") or episode.get("title_japanese") or "").strip()
            if re.fullmatch(r"(?:episode|ep)\s*\d+", title, re.I):
                title = ""
            output[number] = {
                "title": title,
                "air_date": str(episode.get("aired") or "")[:10],
                "rating": _rating(episode.get("score")),
                "rating_scale": 5,
                "source": "tenrai",
                "filler": bool(episode.get("filler")),
                "recap": bool(episode.get("recap")),
            }
        pagination = data.get("pagination") or {}
        if not pagination.get("has_next_page"):
            break
    return _store_anime(key, output) if complete else output     # a partial list is never cached as if complete


def fetch_anime_episode_timeline(anime: dict[str, Any], minimum_count: int = 0) -> dict[int, dict[str, Any]]:
    """Build a Witanime-style continuous timeline across directly related shorts.

    Some Witanime pages combine a main short series and its sequel (for example,
    Re:ZERO Break Time followed by Re:PETIT). The catalogues keep those as separate
    anime IDs, so append only sequel/side-story/spin-off episode metadata when the
    Witanime page's own episode count proves the page spans beyond the main entry.
    The caller remains authoritative for the final episode count and truncates this
    metadata to the site's numbered timeline.
    """
    primary_id = int((anime or {}).get("mal_id") or 0)
    if not primary_id:
        return {}
    output = fetch_anime_episode_titles(primary_id)
    if minimum_count <= max(output, default=0):
        return output
    relations = list((anime or {}).get("relations") or [])
    preferred = {"SEQUEL": 0, "SIDE_STORY": 1, "SPIN_OFF": 2}
    relations.sort(key=lambda rel: preferred.get(str(rel.get("relation") or "").upper(), 99))
    # Resolve missing MAL IDs together, then fetch the independent episode
    # lists concurrently. Tenrai requests remain spaced by the shared limiter.
    candidate_relations = [rel for rel in relations
                           if str(rel.get("relation") or "").upper() in preferred
                           and int(rel.get("mal_id") or 0) != primary_id]
    missing_anilist = [int(rel.get("anilist_id") or 0) for rel in candidate_relations
                       if not int(rel.get("mal_id") or 0) and int(rel.get("anilist_id") or 0)]
    anilist_records = _fetch_anilist_by_ids(missing_anilist) if missing_anilist else {}
    tasks: list[tuple[dict[str, Any], int]] = []
    for relation in candidate_relations:
        related_id = int(relation.get("mal_id") or 0)
        if not related_id:
            full = anilist_records.get(int(relation.get("anilist_id") or 0)) or {}
            related_id = int(full.get("idMal") or 0)
        if not related_id and relation.get("title"):
            related_id = resolve_tenrai_mal_id(str(relation.get("title") or ""))
        if related_id and related_id != primary_id:
            tasks.append((relation, related_id))

    def load_related(task):
        relation, related_id = task
        try:
            return relation, fetch_anime_episode_titles(related_id)
        except LibraryMetadataError:
            return relation, {}

    with ThreadPoolExecutor(max_workers=min(5, max(1, len(tasks))), thread_name_prefix="anime-episodes") as pool:
        related_timelines = list(pool.map(load_related, tasks))
    next_number = max(output, default=0) + 1
    for _relation, related in related_timelines:
        for source_number in sorted(related):
            output[next_number] = dict(related[source_number])
            output[next_number]["source"] = "tenrai_related"
            next_number += 1
            if minimum_count and next_number > minimum_count:
                return output
    return output


def fetch_anime_recommendations(mal_id: int = 0, anilist_id: int = 0) -> list[dict[str, Any]]:
    """Merge Tenrai community recommendations and AniList's recommendation graph."""
    output: list[dict[str, Any]] = []
    seen: set[str] = set()
    def load_tenrai():
        if not mal_id:
            return {}
        try:
            return _provider_get(TENRAI_API + f"/anime/{int(mal_id)}/recommendations", {"sfw": "true"})
        except LibraryMetadataError:
            return {}

    def load_anilist():
        if not anilist_id:
            return {}
        query = "query ($id: Int!) { Media(id: $id, type: ANIME) { recommendations { nodes { rating mediaRecommendation { " + _anilist_media_fields() + " } } } } }"
        try:
            return _anilist_graphql(query, {"id": int(anilist_id)}, f"recommendations-{int(anilist_id)}")
        except LibraryMetadataError:
            return {}

    # Neither recommendation source depends on the other. Run both at once so
    # Tenrai's request can complete while AniList's conservative rate timer runs.
    with ThreadPoolExecutor(max_workers=2, thread_name_prefix="anime-recommendations") as pool:
        tenrai_future = pool.submit(load_tenrai)
        anilist_future = pool.submit(load_anilist)
        tenrai_data = tenrai_future.result()
        anilist_data = anilist_future.result()

    if mal_id:
        data = tenrai_data
        for row in data.get("data") or []:
            entry = row.get("entry") if isinstance(row, dict) else None
            if not isinstance(entry, dict):
                continue
            rec_id = str(entry.get("mal_id") or "")
            name = str(entry.get("title") or "").strip()
            if not name or (rec_id and rec_id in seen):
                continue
            if rec_id:
                seen.add(rec_id)
            output.append({
                "title": name, "poster": _record_image(entry), "rating": None,
                "year": 0, "votes": int(row.get("votes") or 0), "mal_id": int(rec_id or 0),
                "anilist_id": 0, "source": "Tenrai / MyAnimeList",
            })
    if anilist_id:
        media = (anilist_data.get("Media") or {})
        for node in (media.get("recommendations") or {}).get("nodes") or []:
            rec = node.get("mediaRecommendation") if isinstance(node, dict) else None
            if not isinstance(rec, dict):
                continue
            rec_id = str(rec.get("idMal") or "")
            title_obj = rec.get("title") or {}
            name = str(title_obj.get("english") or title_obj.get("romaji") or "").strip()
            identity = rec_id or str(rec.get("id") or "")
            if not name or identity in seen:
                continue
            if identity:
                seen.add(identity)
            score = _rating(rec.get("averageScore"))
            output.append({
                "title": name, "poster": _poster_from_anilist(rec),
                "rating": round(score / 10, 1) if score else None,
                "year": int(((rec.get("startDate") or {}).get("year") or 0)),
                "votes": 0,
                "mal_id": int(rec.get("idMal") or 0), "anilist_id": int(rec.get("id") or 0),
                "source": "AniList",
            })
    tenrai_items = [item for item in output if item.get("source") == "Tenrai / MyAnimeList"]
    anilist_items = [item for item in output if item.get("source") == "AniList"]
    tenrai_items.sort(key=lambda item: item.get("votes") or 0, reverse=True)
    anilist_items.sort(key=lambda item: item.get("rating") or 0, reverse=True)
    return tenrai_items[:5] + anilist_items[:3]


def get_anime_recommendations(title: str, aliases: list[str] | None = None, year: int | None = None) -> dict[str, Any]:
    """Public helper for the WitAnime recommendations panel."""
    resolved = resolve_anime(title, aliases=aliases, year=year)
    if not resolved:
        return {"ok": True, "items": [], "source": "none", "warning": "No confident anime catalogue match was found."}
    items = fetch_anime_recommendations(resolved.get("mal_id") or 0, resolved.get("anilist_id") or 0)
    return {"ok": True, "items": items, "source": resolved.get("metadata_source") or "anime providers",
            "matched_title": resolved.get("title") or title,
            "mal_id": resolved.get("mal_id") or 0, "anilist_id": resolved.get("anilist_id") or 0,
            "metadata": {
                "title": resolved.get("title") or title, "poster_url": resolved.get("poster_url") or "",
                "rating": resolved.get("rating"), "year": resolved.get("year") or 0,
                "mal_id": resolved.get("mal_id") or 0, "anilist_id": resolved.get("anilist_id") or 0,
                "source": resolved.get("metadata_source") or "anime providers",
            }}



# ---------------------------------------------------------------------------------------------------------------
# Phase 2: ONE metadata API for the WitAnime search results.
#
# Decision: Tenrai (a Jikan v4-compatible MyAnimeList mirror) is the primary source.
#   * Structure: MAL gives every season/part/cour its own entry - the same granularity as WitAnime, where each season
#     or part has its own /anime/{slug}. AniList sometimes folds cours together.
#   * Titles: default/english/japanese plus `title_synonyms` and a typed `titles` list - the spellings the resolver needs.
#   * Episode titles: /anime/{id}/episodes (the Library already uses it). AniList only has sparse streamingEpisodes.
#   * Limits: the code's shared limiter allows 120 requests/minute for Tenrai, AniList is currently capped at 30/minute.
#   * Risk: Tenrai is a newer mirror. AniList is therefore used ONLY as a failover when Tenrai cannot be reached or
#     answers nothing, the result says so (`failover`), and ids of the two providers are never mixed in one card.
# ---------------------------------------------------------------------------------------------------------------
def _anilist_rich_fields() -> str:
    return ("id idMal title { romaji english native } synonyms format season seasonYear status "
            "coverImage { extraLarge large } averageScore episodes startDate { year }")


def _unique_titles(values) -> list[str]:
    seen, out = set(), []
    for value in values:
        text = re.sub(r"\s+", " ", str(value or "")).strip()
        key = _normalise(text) or text.casefold()
        if text and key not in seen:
            seen.add(key)
            out.append(text)
    return out


def _rich_card_from_tenrai(record: dict[str, Any], query: str) -> dict[str, Any]:
    titles = _anime_title_candidates(record)
    english = str(record.get("title_english") or "").strip()
    romaji = str(record.get("title") or "").strip()
    native = str(record.get("title_japanese") or "").strip()
    try:
        year = int(record.get("year") or ((record.get("aired") or {}).get("prop") or {}).get("from", {}).get("year") or 0)
    except (TypeError, ValueError, AttributeError):
        year = 0
    return {
        "provider": "tenrai", "provider_id": str(record.get("mal_id") or ""),
        "mal_id": int(record.get("mal_id") or 0), "anilist_id": 0,
        "title": english or romaji or native, "romaji": romaji, "english": english, "native": native,
        "synonyms": _unique_titles(record.get("title_synonyms") or []),
        "titles": _unique_titles([english, romaji, native, *titles]),
        "type": str(record.get("type") or ""), "season": str(record.get("season") or "").lower(), "year": year,
        "episodes": int(record.get("episodes") or 0), "status": str(record.get("status") or ""),
        "rating": _rating(record.get("score")), "rating_scale": 10, "poster": _record_image(record),
        "source": "Tenrai / MyAnimeList",
        "match": round(max((_anime_title_score(query, name) for name in titles), default=0.0) * 100),
    }


def _rich_card_from_anilist(record: dict[str, Any], query: str) -> dict[str, Any]:
    titles = record.get("title") or {}
    english, romaji, native = (str(titles.get(k) or "").strip() for k in ("english", "romaji", "native"))
    names = _unique_titles([english, romaji, native, *(record.get("synonyms") or [])])
    score = _rating(record.get("averageScore"))
    try:
        year = int(record.get("seasonYear") or (record.get("startDate") or {}).get("year") or 0)
    except (TypeError, ValueError):
        year = 0
    return {
        "provider": "anilist", "provider_id": str(record.get("id") or ""),
        "mal_id": int(record.get("idMal") or 0), "anilist_id": int(record.get("id") or 0),
        "title": english or romaji or native, "romaji": romaji, "english": english, "native": native,
        "synonyms": _unique_titles(record.get("synonyms") or []), "titles": names,
        "type": str(record.get("format") or "").replace("_", " "), "season": str(record.get("season") or "").lower(),
        "year": year, "episodes": int(record.get("episodes") or 0), "status": str(record.get("status") or ""),
        "rating": round(score / 10, 1) if score is not None else None, "rating_scale": 10,
        "poster": _poster_from_anilist(record), "source": "AniList",
        "match": round(max((_anime_title_score(query, name) for name in names), default=0.0) * 100),
    }


def _relaxed_queries(query: str) -> list[str]:
    """Labelled fallbacks for a query with no matches: the same words minus the last one. Never silent."""
    words = query.split()
    return [" ".join(words[:-1])] if len(words) > 2 else []


def _search_primary_once(query: str, limit: int, allow_failover: bool = True) -> dict[str, Any]:
    cache_key = "primary-search:" + _normalise(query) + f":{limit}"
    cached = _cached_anime(cache_key)
    if cached is not None:
        return cached
    errors: list[str] = []
    try:
        data = _provider_get(TENRAI_API + "/anime", {"q": query, "limit": limit, "sfw": "true"})
        cards = [_rich_card_from_tenrai(row, query) for row in _anime_candidates_from_tenrai(data)]
        cards = [c for c in cards if c["title"]]
        if cards:
            cards.sort(key=lambda c: (-c["match"], c["title"].casefold()))
            return _store_anime(cache_key, {"provider": "tenrai", "failover": False, "results": cards[:limit], "errors": []})
        errors.append("tenrai: no matches")
    except LibraryMetadataError as exc:
        errors.append(f"tenrai: {exc}")
    # Failover: only reached when Tenrai failed or found nothing (and never for as-you-type searches).
    if not allow_failover:
        return {"provider": "tenrai", "failover": False, "results": [], "errors": errors,
                "unavailable": any("no matches" not in e for e in errors)}
    try:
        gql = ("query ($search: String!, $n: Int!) { Page(page: 1, perPage: $n) { media(search: $search, type: ANIME, "
               "sort: SEARCH_MATCH) { " + _anilist_rich_fields() + " } } }")
        data = _anilist_graphql(gql, {"search": query, "n": limit}, f"primary-{_normalise(query)}-{limit}")
        rows = ((data.get("Page") or {}).get("media") or [])
        cards = [_rich_card_from_anilist(row, query) for row in rows if isinstance(row, dict)]
        cards = [c for c in cards if c["title"]]
        cards.sort(key=lambda c: (-c["match"], c["title"].casefold()))
        return {"provider": "anilist", "failover": True, "results": cards[:limit], "errors": errors}
    except LibraryMetadataError as exc:
        errors.append(f"anilist: {exc}")
    return {"provider": "tenrai", "failover": False, "results": [], "errors": errors, "unavailable": True}


def search_anime_primary(title: str, limit: int = 12, allow_failover: bool = True) -> dict[str, Any]:
    """First-results search for the WitAnime source: Tenrai, AniList only as a failover (see the note above)."""
    query = re.sub(r"\s+", " ", str(title or "")).strip()[:100]
    if len(query) < 2:
        return {"provider": "tenrai", "failover": False, "results": [], "errors": [], "query": query}
    result = _search_primary_once(query, limit, allow_failover)
    result["query"] = query
    if not result["results"] and not result.get("unavailable"):
        for relaxed in _relaxed_queries(query):
            again = _search_primary_once(relaxed, limit, allow_failover)
            if again["results"]:
                again["query"], again["relaxed_from"] = relaxed, query
                return again
    return result


_STREAM_TITLE_RE = re.compile(r"^\s*(?:episode|ep\.?)\s*(\d+)\s*[-\u2013\u2014:]\s*(.+?)\s*$", re.I)


def fetch_anilist_streaming_titles(anilist_id: int) -> dict[int, str]:
    """{episode number: title} from AniList's streamingEpisodes ('Episode 5 - Title'). Sparse, so only a fallback."""
    if not anilist_id:
        return {}
    gql = "query ($id: Int!) { Media(id: $id, type: ANIME) { streamingEpisodes { title } } }"
    try:
        data = _anilist_graphql(gql, {"id": int(anilist_id)}, f"streaming-{int(anilist_id)}")
    except LibraryMetadataError:
        return {}
    out: dict[int, str] = {}
    for row in ((data.get("Media") or {}).get("streamingEpisodes") or []):
        m = _STREAM_TITLE_RE.match(str((row or {}).get("title") or ""))
        if m and int(m.group(1)) not in out:
            out[int(m.group(1))] = m.group(2)
    return out


def fill_missing_titles_from_anilist(titles: dict[int, dict[str, Any]], anilist_id: int, expected: int) -> dict[int, dict[str, Any]]:
    """Add AniList titles for episodes that still have none. Existing Tenrai titles are never replaced."""
    missing = [n for n in range(1, int(expected or 0) + 1) if not str((titles.get(n) or {}).get("title") or "").strip()]
    if not missing or not anilist_id:
        return titles
    extra = fetch_anilist_streaming_titles(int(anilist_id))
    out = dict(titles)
    for n in missing:
        if extra.get(n):
            out[n] = {**(out.get(n) or {}), "title": extra[n], "source": "anilist"}
    return out
