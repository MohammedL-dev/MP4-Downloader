"""wit_resolver.py - turn a metadata-API anime entry into the exact WitAnime page.

WitAnime has no universal slug rule (English vs romaji, dropped punctuation, "2nd-season" vs "second-season" vs
"season-3-part-2", one URL per season/part) and its own search only matches spellings it knows. A title that the user
picked from Tenrai/AniList is therefore resolved with a ranked fallback chain, cheapest and most reliable first:

  0. cache      a previous successful resolution for the same provider id (re-verified when it is old)
  1. search     WitAnime search with title variants (English, romaji, synonyms, stripped/normalised forms,
                season-suffix forms, then >=4-character prefixes)
  2. slug       direct /anime/{slug} probes with generated slug variants
  3. browse     /browse filters built from the metadata, relaxed step by step when they return nothing

Every candidate is scored (title similarity, season, part, year, type, episode count). A clearly best candidate is
resolved; otherwise the caller receives a short ranked list to show to the user, never a silent failure.

Provider ids are only ever copied, never translated: a Tenrai id stays a Tenrai id (`provider` + `provider_id`), the
AniList/MAL ids found in the metadata are kept next to them as provenance.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
import unicodedata
from difflib import SequenceMatcher
from typing import Any

import db
import wit_search

logger = logging.getLogger("wit_resolver")

CONFIDENT = 0.82            # a best candidate at or above this is accepted automatically
MIN_CANDIDATE = 0.50        # below this a candidate is not even offered to the user
AMBIGUOUS_MARGIN = 0.05     # a runner-up this close (for a different page) makes the choice ambiguous
CACHE_FRESH_SECONDS = 7 * 86400
DEFAULT_BUDGET = 24.0       # seconds for the whole resolution
PER_REQUEST_CAP = 9.0       # seconds for any single site request
MAX_SEARCH_QUERIES = 14
MAX_SLUG_PROBES = 12
MAX_BROWSE_CALLS = 6
FATAL_CODES = ("ratelimit", "offline", "blocked")      # the site cannot be used right now: stop instead of hammering

STRATEGIES = ("search", "slug", "browse")


# ----------------------------------------------------------------------------------------------------------
# Text helpers
# ----------------------------------------------------------------------------------------------------------
def _fold(text: Any) -> str:
    """Unicode-aware comparison form: accents removed, case folded, punctuation gone. Works for Arabic/Japanese too."""
    value = unicodedata.normalize("NFKD", str(text or ""))
    value = "".join(ch for ch in value if unicodedata.category(ch) != "Mn")
    value = value.casefold().replace("&", " and ")
    return " ".join(re.findall(r"\w+", value))


def similarity(a: Any, b: Any) -> float:
    """0..1 similarity of two titles, tolerant of word order, dropped punctuation and an added subtitle."""
    na, nb = _fold(a), _fold(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    ratio = SequenceMatcher(None, na, nb).ratio()
    ta, tb = set(na.split()), set(nb.split())
    inter = len(ta & tb)
    jaccard = inter / len(ta | tb) if (ta | tb) else 0.0
    score = max(ratio, 0.5 * ratio + 0.5 * jaccard)
    if min(len(ta), len(tb)) >= 2 and inter == min(len(ta), len(tb)):
        score = max(score, 0.9)                    # one title is a word-for-word part of the other (added subtitle)
    return min(1.0, score)


def _season_info(*texts: Any):
    """(season, part) found in the first text that names one. Slugs are handled by turning hyphens into spaces."""
    for text in texts:
        _base, season, part = wit_search.split_season(str(text or "").replace("-", " ").replace("_", " "))
        if season or part:
            return season, part
    return None, None


def meta_titles(meta: dict[str, Any]) -> list[str]:
    """Every spelling we know for the entry, best first, without duplicates."""
    values: list[Any] = [meta.get("english"), meta.get("romaji"), meta.get("title")]
    values += list(meta.get("titles") or []) + list(meta.get("aliases") or []) + list(meta.get("synonyms") or [])
    values.append(meta.get("native"))
    out, seen = [], set()
    for value in values:
        text = " ".join(str(value or "").split())
        key = _fold(text) or text
        if text and key not in seen:
            seen.add(key)
            out.append(text)
    return out


def build_queries(meta: dict[str, Any], limit: int = MAX_SEARCH_QUERIES) -> list[tuple[str, str]]:
    """Ordered (query, label) pairs for the WitAnime search strategy."""
    titles = meta_titles(meta)
    latin = [t for t in titles if re.search(r"[A-Za-z]", t)]
    out: list[tuple[str, str]] = []
    seen: set[str] = set()

    def add(query: str, label: str):
        q = wit_search.clean_query(query)
        key = _fold(q)
        if len(q) >= 2 and key and key not in seen:
            seen.add(key)
            out.append((q, label))

    for t in latin[:4]:
        add(t, "title")
    for t in latin[:3]:
        base, season, part = wit_search.split_season(t)
        add(re.sub(r"[^\w\s]", "", t), "no-punctuation")
        main = re.split(r"\s*[:：]\s*|\s+-\s+", base, maxsplit=1)[0]
        if season and season > 1:
            ordinal = wit_search._ordinal(season)
            add(f"{base} {ordinal} season", "season-ordinal")
            add(f"{base} season {season}", "season-number")
            add(f"{main} {ordinal} season", "season-ordinal-short")
            add(f"{main} season {season}", "season-number-short")
            if part:
                add(f"{base} season {season} part {part}", "season-part")
        elif part:
            add(f"{base} part {part}", "part")
        add(base, "base")
        if main != base:
            add(main, "main-title")
    for t in latin[:2]:                                    # last resort: short prefixes (the site wants >=4 characters)
        base, _s, _p = wit_search.split_season(t)
        words = re.findall(r"[^\W_]+", base)
        if len(words) >= 3:
            add(" ".join(words[:3]), "prefix-3-words")
        if len(words) >= 2 and len(" ".join(words[:2])) >= 4:
            add(" ".join(words[:2]), "prefix-2-words")
        if words and len(words[0]) >= 4:
            add(words[0], "prefix-first-word")
        if words and len(words[0]) >= 6:
            add(words[0][:4], "prefix-4-chars")
    for t in titles:
        if t not in latin and len(t) <= 40:
            add(t, "native")
            break
    return out[:limit]


# ----------------------------------------------------------------------------------------------------------
# Scoring
# ----------------------------------------------------------------------------------------------------------
def _meta_season(meta: dict[str, Any]):
    explicit = meta.get("season_number")
    if explicit:
        try:
            return int(explicit), _season_info(*meta_titles(meta))[1]
        except (TypeError, ValueError):
            pass
    return _season_info(*meta_titles(meta))


def _is_movie(meta: dict[str, Any]) -> bool:
    return "movie" in str(meta.get("type") or "").casefold()


def score_candidate(meta: dict[str, Any], cand: dict[str, Any]) -> tuple[float, dict[str, float]]:
    """-> (score 0..1, the parts that made it up). Higher is a better match for `meta`."""
    wanted = meta_titles(meta)
    have = [t for t in (cand.get("title"), cand.get("alt_title"), str(cand.get("slug") or "").replace("-", " ")) if t]
    if not wanted or not have:
        return 0.0, {}
    wanted_base = [wit_search.split_season(t)[0] for t in wanted]
    have_base = [wit_search.split_season(t)[0] for t in have]
    sim_full = max(similarity(a, b) for a in wanted for b in have)
    sim_base = max(similarity(a, b) for a in wanted_base for b in have_base)
    parts = {"title": round(0.7 * sim_base + 0.3 * sim_full, 4)}
    score = parts["title"]

    m_season, m_part = _meta_season(meta)
    c_season, c_part = _season_info(cand.get("title"), cand.get("alt_title"), str(cand.get("slug") or ""))
    m_s, c_s = (m_season or 1), (c_season or 1)
    if m_s == c_s:
        adj = 0.10 if (m_season and c_season) else 0.0
    else:
        adj = -0.35
    parts["season"] = adj
    score += adj
    if m_part or c_part:
        if m_part == c_part:
            padj = 0.04
        elif m_part and c_part:
            padj = -0.15
        else:
            padj = -0.08
        parts["part"] = padj
        score += padj

    try:
        m_year, c_year = int(meta.get("year") or 0), int(cand.get("year") or 0)
    except (TypeError, ValueError):
        m_year = c_year = 0
    if m_year and c_year:
        gap = abs(m_year - c_year)
        yadj = 0.05 if gap == 0 else (0.0 if gap == 1 else -0.10)
        parts["year"] = yadj
        score += yadj

    cand_movie = cand.get("kind") == "movie" or "movie" in str(cand.get("type") or "").casefold()
    if cand.get("kind") or cand.get("type"):
        tadj = 0.03 if cand_movie == _is_movie(meta) else -0.15
        parts["type"] = tadj
        score += tadj

    try:
        m_eps, c_eps = int(meta.get("episodes") or 0), int(cand.get("episodes_count") or cand.get("declared") or 0)
    except (TypeError, ValueError):
        m_eps = c_eps = 0
    if m_eps and c_eps:
        eadj = 0.05 if m_eps == c_eps else (0.0 if abs(m_eps - c_eps) <= max(2, m_eps // 5) else -0.05)
        parts["episodes"] = eadj
        score += eadj
    return max(0.0, min(1.0, round(score, 4))), parts


# ----------------------------------------------------------------------------------------------------------
# Cache (table wit_resolutions, created by db migration 6)
# ----------------------------------------------------------------------------------------------------------
_schema_ready: set[str] = set()
_schema_lock = threading.Lock()


def _conn(db_path=None):
    key = str(db_path or db.DB_PATH)
    with _schema_lock:
        if key not in _schema_ready:
            db.init_db(db_path)
            _schema_ready.add(key)
    return db.get_connection(db_path)


def cache_key(meta: dict[str, Any]) -> str:
    provider, pid = str(meta.get("provider") or "").lower(), str(meta.get("provider_id") or "").strip()
    if provider and pid:
        return f"{provider}:{pid}"
    first = (meta_titles(meta) or [""])[0]
    return f"title:{_fold(first)}:{int(meta.get('year') or 0)}"


def cache_get(meta: dict[str, Any], db_path=None) -> dict[str, Any] | None:
    try:
        conn = _conn(db_path)
        try:
            row = conn.execute("SELECT * FROM wit_resolutions WHERE key = ?", (cache_key(meta),)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()
    except Exception:
        logger.warning("resolution cache read failed", exc_info=True)
        return None


def cache_put(meta: dict[str, Any], cand: dict[str, Any], strategy: str, query: str, score: float, db_path=None) -> None:
    ids = {k: meta.get(k) for k in ("mal_id", "anilist_id", "tmdb_id") if meta.get(k)}
    now = time.time()
    try:
        with db._write_lock:
            conn = _conn(db_path)
            try:
                conn.execute(
                    "INSERT INTO wit_resolutions (key, provider, provider_id, title, year, kind, slug, url, strategy, "
                    "matched_query, score, ids_json, created_at, last_verified_at, hits) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,0) "
                    "ON CONFLICT(key) DO UPDATE SET slug=excluded.slug, kind=excluded.kind, url=excluded.url, "
                    "strategy=excluded.strategy, matched_query=excluded.matched_query, score=excluded.score, "
                    "ids_json=excluded.ids_json, title=excluded.title, year=excluded.year, last_verified_at=excluded.last_verified_at",
                    (cache_key(meta), str(meta.get("provider") or "title"), str(meta.get("provider_id") or ""),
                     str((meta_titles(meta) or [""])[0]), int(meta.get("year") or 0), cand.get("kind") or "anime",
                     cand["slug"], cand.get("url") or wit_search.item_url(cand.get("kind") or "anime", cand["slug"]),
                     strategy, query, float(score), json.dumps(ids), now, now),
                )
                conn.commit()
            finally:
                conn.close()
    except Exception:
        logger.warning("resolution cache write failed", exc_info=True)


def cache_touch(key: str, db_path=None, delete: bool = False) -> None:
    try:
        with db._write_lock:
            conn = _conn(db_path)
            try:
                if delete:
                    conn.execute("DELETE FROM wit_resolutions WHERE key = ?", (key,))
                else:
                    conn.execute("UPDATE wit_resolutions SET hits = hits + 1, last_verified_at = ? WHERE key = ?",
                                 (time.time(), key))
                conn.commit()
            finally:
                conn.close()
    except Exception:
        logger.warning("resolution cache update failed", exc_info=True)


def remember_choice(meta: dict[str, Any], slug: str, kind: str = "anime", db_path=None) -> None:
    """The user picked a page from the candidate list: remember it with provenance 'manual'."""
    if not wit_search.SLUG_RE.match(slug or ""):
        return
    cache_put(meta, {"slug": slug, "kind": kind if kind in wit_search.KINDS else "anime"}, "manual", "", 1.0, db_path)


# ----------------------------------------------------------------------------------------------------------
# The resolver
# ----------------------------------------------------------------------------------------------------------
class _Run:
    def __init__(self, meta, site, budget, strategies):
        self.meta, self.site = meta, site
        self.deadline = time.time() + budget
        self.strategies = strategies
        self.cands: dict[str, dict[str, Any]] = {}
        self.attempts: list[dict[str, Any]] = []
        self.fatal: str | None = None
        self.fatal_message = ""
        self.timeouts = 0

    def left(self) -> float:
        return self.deadline - time.time()

    def request_deadline(self) -> float:
        return min(self.deadline, time.time() + PER_REQUEST_CAP)

    def add(self, cards, strategy, query):
        for card in cards:
            slug = card.get("slug")
            if not slug:
                continue
            cand = dict(card)
            cand.setdefault("kind", "anime")
            cand.setdefault("url", wit_search.item_url(cand["kind"], slug))
            cand["score"], cand["score_parts"] = score_candidate(self.meta, cand)
            known = self.cands.get(slug)
            if known is None or cand["score"] > known["score"]:
                cand["strategy"], cand["query"] = strategy, query
                self.cands[slug] = cand

    def ranked(self):
        return sorted(self.cands.values(), key=lambda c: (-c["score"], c["slug"]))

    def decision(self):
        ranked = self.ranked()
        if not ranked or ranked[0]["score"] < CONFIDENT:
            return None
        best = ranked[0]
        rival = next((c for c in ranked[1:] if c["slug"] != best["slug"]), None)
        if rival and best["score"] - rival["score"] < AMBIGUOUS_MARGIN:
            return None                                       # two different pages fit equally well: let the user choose
        return best

    def record(self, strategy, query, found, started, error=""):
        self.attempts.append({"strategy": strategy, "query": query, "found": found,
                              "ms": int((time.time() - started) * 1000), **({"error": error} if error else {})})

    def guard(self, error: wit_search.SiteError) -> bool:
        """True when the whole resolution must stop."""
        if error.code in FATAL_CODES:
            self.fatal = error.code
            self.fatal_message = str(error)
            return True
        if error.code == "timeout":
            self.timeouts += 1
            if self.timeouts >= 2:
                self.fatal, self.fatal_message = "timeout", str(error)
                return True
        return False


def _strategy_search(run: _Run):
    for query, label in build_queries(run.meta):
        if run.left() < 2 or run.fatal or run.decision():
            return
        started = time.time()
        try:
            result = run.site.search(query, _deadline=run.request_deadline())
        except wit_search.SiteError as exc:
            run.record("search", query, 0, started, exc.code)
            if run.guard(exc):
                return
            continue
        cards = result.get("results") or []
        run.add(cards, "search", query)
        run.record("search", f"{label}: {query}", len(cards), started)


def _strategy_slug(run: _Run):
    probes = 0
    tried: set[str] = set()
    for title in meta_titles(run.meta)[:4]:
        for slug in run.site.slug_variants(title):
            if slug in tried:
                continue
            tried.add(slug)
            if probes >= MAX_SLUG_PROBES or run.left() < 2 or run.fatal or run.decision():
                return
            probes += 1
            started = time.time()
            try:
                page = run.site.probe_anime(slug, "anime", _deadline=run.request_deadline())
            except wit_search.SiteError as exc:
                run.record("slug", slug, 0, started, exc.code)
                if run.guard(exc):
                    return
                continue
            run.record("slug", slug, 1 if page else 0, started)
            if page:
                info = page.get("info") or {}
                run.add([{"slug": page["slug"], "kind": page.get("kind", "anime"), "title": page.get("title"),
                          "alt_title": page.get("alt_title"), "poster": page.get("poster"), "type": page.get("type"),
                          "year": info.get("year") or "", "episodes_count": page.get("declared") or page.get("count")}],
                        "slug", slug)


_SEASON_FILTER = {"winter": "winter", "spring": "spring", "summer": "summer", "fall": "fall", "autumn": "fall"}


def browse_filter_steps(meta: dict[str, Any]) -> list[dict[str, str]]:
    """Filter combinations from the metadata, most specific first, then relaxed one filter at a time."""
    full: dict[str, str] = {}
    kind = "movie" if _is_movie(meta) else "tv"
    full["type"] = kind
    if meta.get("year"):
        full["year"] = str(int(meta["year"]))
    season = _SEASON_FILTER.get(str(meta.get("season") or "").casefold())
    if season:
        full["season"] = season
    status = str(meta.get("status") or "").casefold()
    if "finished" in status or "complete" in status:
        full["status"] = "finished"
    elif "airing" in status or "releasing" in status:
        full["status"] = "airing"
    if meta.get("studio"):
        full["studio"] = str(meta["studio"])
    steps, current = [], dict(full)
    steps.append(dict(current))
    for drop in ("studio", "status", "season", "type"):          # relax progressively; the year is kept longest
        if drop in current:
            current = {k: v for k, v in current.items() if k != drop}
            if current:
                steps.append(dict(current))
    unique, seen = [], set()
    for step in steps:
        key = json.dumps(step, sort_keys=True)
        if key not in seen:
            seen.add(key)
            unique.append(step)
    return unique[:MAX_BROWSE_CALLS]


def _strategy_browse(run: _Run):
    for filters in browse_filter_steps(run.meta):
        if run.left() < 2 or run.fatal or run.decision():
            return
        started = time.time()
        try:
            cards = run.site.browse(filters, _deadline=run.request_deadline())
        except wit_search.SiteError as exc:
            run.record("browse", json.dumps(filters), 0, started, exc.code)
            if run.guard(exc):
                return
            continue
        run.add(cards, "browse", json.dumps(filters, sort_keys=True))
        run.record("browse", json.dumps(filters, sort_keys=True), len(cards), started)
        if not cards:
            continue                                                # 0 results: relax the filters and try again


def _public(cand: dict[str, Any]) -> dict[str, Any]:
    keys = ("slug", "kind", "title", "alt_title", "poster", "type", "year", "url", "score", "strategy", "query",
            "score_parts", "episodes_count")
    return {k: cand.get(k) for k in keys if k in cand}


def resolve(meta: dict[str, Any], *, budget: float = DEFAULT_BUDGET, strategies=STRATEGIES, use_cache: bool = True,
            site=None, db_path=None) -> dict[str, Any]:
    """Resolve `meta` (a card from search_anime_primary, or {title, aliases, year}) to a WitAnime page.

    Returns {"status": "resolved" | "ambiguous" | "not_found" | "error", ...} with `candidates`, `attempts`
    (what was tried, for diagnostics and the benchmark) and, when resolved, the page `slug`, `kind`, `url`, `score`,
    `strategy` and `query` that found it."""
    site = site or wit_search
    meta = dict(meta or {})
    if not meta_titles(meta):
        return {"status": "error", "error": "There is no title to look up.", "candidates": [], "attempts": []}

    key = cache_key(meta)
    if use_cache:
        hit = cache_get(meta, db_path)
        if hit:
            fresh = time.time() - float(hit.get("last_verified_at") or 0) < CACHE_FRESH_SECONDS
            if fresh:
                cache_touch(key, db_path)
                return {"status": "resolved", "slug": hit["slug"], "kind": hit["kind"], "url": hit["url"],
                        "score": hit["score"], "strategy": "cache", "query": hit.get("matched_query", ""),
                        "found_by": hit.get("strategy", ""), "candidates": [], "attempts": [], "cached": True}
            try:                                              # old entry: one cheap request confirms the page still exists
                page = site.probe_anime(hit["slug"], hit["kind"], _deadline=time.time() + PER_REQUEST_CAP)
            except wit_search.SiteError:
                page = True                                   # cannot check right now: trust the earlier answer
            if page:
                cache_touch(key, db_path)
                return {"status": "resolved", "slug": hit["slug"], "kind": hit["kind"], "url": hit["url"],
                        "score": hit["score"], "strategy": "cache", "query": hit.get("matched_query", ""),
                        "found_by": hit.get("strategy", ""), "candidates": [], "attempts": [], "cached": True}
            cache_touch(key, db_path, delete=True)            # the page is gone: forget it and resolve again

    run = _Run(meta, site, budget, strategies)
    runners = {"search": _strategy_search, "slug": _strategy_slug, "browse": _strategy_browse}
    for name in strategies:
        if run.fatal or run.decision() or run.left() < 2:
            break
        runners[name](run)

    best = run.decision()
    ranked = [c for c in run.ranked() if c["score"] >= MIN_CANDIDATE]
    out: dict[str, Any] = {"attempts": run.attempts, "candidates": [_public(c) for c in ranked[:6]]}
    if best:
        cache_put(meta, best, best["strategy"], best["query"], best["score"], db_path)
        out.update(status="resolved", slug=best["slug"], kind=best["kind"], url=best["url"], score=best["score"],
                   strategy=best["strategy"], query=best["query"])
    elif ranked:
        out.update(status="ambiguous",
                   message="We found more than one possible match on WitAnime. Choose the right one.")
    elif run.fatal:
        out.update(status="error", code=run.fatal, error=getattr(run, "fatal_message", "WitAnime could not be reached."))
    else:
        out.update(status="not_found",
                   message="This title could not be found on WitAnime. It may not be listed there yet.")
    if run.fatal and ranked and not best:
        out["warning"] = getattr(run, "fatal_message", "")
    return out
