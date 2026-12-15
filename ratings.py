"""ratings.py - one place that puts every provider score on the app's 10-point scale.

The app shows ratings only as "x.x/10". Providers disagree about the scale:

  * AniList          averageScore            0-100   -> divide by 10
  * TMDB             vote_average            0-10    -> as is
  * Tenrai / MAL     show score              0-10    -> as is
  * Tenrai / MAL     EPISODE score           0-5     -> multiply by 2 (these are poll averages out of 5)
  * WitAnime         page rating             0-10    -> as is

Nothing here stores or deletes anything; callers decide what to write. A converted value keeps its decimals
(4.5/5 -> 9.0/10, 4.3/5 -> 8.6/10), so the half-step precision of the 5-point source is never lost.
"""
from __future__ import annotations

import math
from typing import Any

TEN_POINT = 10.0

# provider (and, where it matters, the kind of score) -> the maximum value of that provider's scale
PROVIDER_MAX = {
    "anilist": 100.0,
    "tmdb": 10.0,
    "tenrai": 10.0,
    "mal": 10.0,
    "witanime": 10.0,
    "tenrai_episode": 5.0,
    "tenrai_related": 5.0,
    "mal_episode": 5.0,
}


def _number(value: Any):
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def to_ten_point(value: Any, scale: Any = TEN_POINT, digits: int = 2):
    """`value` out of `scale` -> a number from 0 to 10, or None when there is no usable (positive) score."""
    number, maximum = _number(value), _number(scale)
    if number is None or maximum is None or maximum <= 0 or number <= 0:
        return None
    return round(max(0.0, min(TEN_POINT, number * TEN_POINT / maximum)), digits)


def normalize_provider_score(provider: str, value: Any, digits: int = 2):
    """Score from a named provider (see PROVIDER_MAX) -> 0-10. Unknown providers are assumed to be on 10."""
    return to_ten_point(value, PROVIDER_MAX.get(str(provider or "").strip().lower(), TEN_POINT), digits)


def normalize_episode_meta(meta: dict[str, Any] | None) -> dict[str, Any]:
    """Return a copy of an episode-metadata dict whose rating is on the 10-point scale.

    The provider's own value and scale are kept as rating_raw / rating_scale_raw (provenance)."""
    out = dict(meta or {})
    raw = out.get("rating")
    raw_scale = _number(out.get("rating_scale")) or TEN_POINT
    if raw is None:
        # Always expose a "rating" key: callers index meta["rating"] directly (KeyError: 'rating' otherwise).
        out["rating"] = None
        out["rating_scale"] = 10
        return out
    converted = to_ten_point(raw, raw_scale)
    out.setdefault("rating_raw", raw)
    out.setdefault("rating_scale_raw", raw_scale)
    out["rating"] = converted
    out["rating_scale"] = 10
    return out


def display_ten_point(value: Any, scale: Any = TEN_POINT) -> str:
    """'8.6' for display, '' when there is nothing to show."""
    converted = to_ten_point(value, scale, 1)
    return "" if converted is None else f"{converted:.1f}"
