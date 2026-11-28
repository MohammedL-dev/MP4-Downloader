"""
unified_search.py - Unified multi-source search aggregator.

Coordinates searches across:
  - TMDB (Primary metadata discovery: titles, years, posters, descriptions)
  - WitAnime (Arabic anime source)
  - 111477 (High-definition releases for series, dramas, and movies)

Produces a normalized result card model with source availability badges.
If one source fails or is rate-limited, results from other sources remain intact.
"""
import concurrent.futures
import logging
import time
from typing import Dict, List, Optional, Any

import tmdb_client
import wit_search

logger = logging.getLogger("unified_search")

_search_cache: Dict[str, Dict[str, Any]] = {}
CACHE_TTL = 300  # 5 minutes


class UnifiedSearch:
    def __init__(self):
        pass

    def search(self, query: str, category: str = "all") -> Dict[str, Any]:
        """
        Unified search across TMDB and WitAnime.
        Category: 'all', 'anime', 'tv', 'movie'.
        """
        q = query.strip()
        if len(q) < 2:
            return {"ok": False, "error": "Search query too short", "results": []}

        cache_key = f"{category}:{q.lower()}"
        cached = _search_cache.get(cache_key)
        if cached and (time.time() - cached["timestamp"] < CACHE_TTL):
            return cached["data"]

        # Run TMDB search and WitAnime search concurrently
        tmdb_results = []
        wit_results = []
        errors = []

        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as executor:
            future_tmdb = executor.submit(self._search_tmdb, q)
            future_wit = executor.submit(self._search_wit, q) if category in ("all", "anime") else None

            try:
                tmdb_res = future_tmdb.result(timeout=8)
                if tmdb_res.get("ok"):
                    tmdb_results = tmdb_res.get("results", [])
                elif tmdb_res.get("error"):
                    errors.append(f"TMDB: {tmdb_res['error']}")
            except Exception as e:
                errors.append(f"TMDB error: {e}")

            if future_wit:
                try:
                    wit_res = future_wit.result(timeout=8)
                    if wit_res.get("ok"):
                        wit_results = wit_res.get("results", [])
                    elif wit_res.get("error"):
                        errors.append(f"WitAnime: {wit_res['error']}")
                except Exception as e:
                    errors.append(f"WitAnime error: {e}")

        # Aggregate and normalize results
        unified_cards = []
        seen_titles = set()

        # 1. Process TMDB items
        for item in tmdb_results:
            m_type = item.get("media_type") or "tv"
            if category == "anime" and "anime" not in (item.get("overview") or "").lower() and "animation" not in str(item.get("genre_ids", [])):
                pass  # still include or tag
            title = item.get("title") or item.get("name") or ""
            norm_title = title.lower()
            seen_titles.add(norm_title)

            # Check if available in WitAnime
            wit_match = next((w for w in wit_results if norm_title in (w.get("name") or "").lower() or (w.get("name") or "").lower() in norm_title), None)

            sources = ["idx"]
            sources_detail = {
                "idx": {
                    "available": True,
                    "query": title,
                    "tmdb_id": item.get("id"),
                    "media_type": m_type,
                    "year": item.get("year", 0)
                }
            }
            if wit_match:
                sources.append("wit")
                sources_detail["wit"] = {
                    "available": True,
                    "slug": wit_match.get("slug"),
                    "kind": wit_match.get("kind", "anime"),
                    "watch_url": wit_match.get("watch_url", "")
                }

            unified_cards.append({
                "id": f"tmdb_{item.get('id')}",
                "title": title,
                "original_title": item.get("original_title") or item.get("original_name") or "",
                "year": item.get("year", 0),
                "media_type": m_type,
                "poster_url": item.get("poster_url") or "",
                "overview": item.get("overview") or "",
                "sources": sources,
                "sources_detail": sources_detail,
                "tmdb_id": item.get("id")
            })

        # 2. Add WitAnime items that didn't match TMDB
        for w in wit_results:
            w_name = (w.get("name") or "").strip()
            if w_name.lower() in seen_titles:
                continue

            unified_cards.append({
                "id": f"wit_{w.get('slug')}",
                "title": w_name,
                "original_title": "",
                "year": w.get("year", 0),
                "media_type": "anime",
                "poster_url": w.get("poster_url") or "",
                "overview": w.get("story") or "",
                "sources": ["wit"],
                "sources_detail": {
                    "wit": {
                        "available": True,
                        "slug": w.get("slug"),
                        "kind": w.get("kind", "anime"),
                        "watch_url": w.get("watch_url", "")
                    }
                },
                "tmdb_id": None
            })

        result = {
            "ok": True,
            "query": q,
            "category": category,
            "results": unified_cards,
            "errors": errors
        }

        # Save to cache
        _search_cache[cache_key] = {"data": result, "timestamp": time.time()}
        return result

    def _search_tmdb(self, query: str) -> Dict[str, Any]:
        try:
            return tmdb_client.search(query)
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def _search_wit(self, query: str) -> Dict[str, Any]:
        try:
            return wit_search.search(query)
        except Exception as e:
            return {"ok": False, "error": str(e)}
