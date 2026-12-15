"""Title -> WitAnime page resolution: ranked fallback chain, scoring, ambiguity and the provenance cache."""
import tempfile
import unittest
from pathlib import Path

import db
import wit_resolver as wr
import wit_search


class FakeSite:
    """Stands in for the wit_search module. `search_map` maps a query to cards, `pages` maps a slug to a parsed page,
    `browse_map` maps a json-ish filter key to cards. Every call is recorded."""
    SiteError = wit_search.SiteError

    def __init__(self, search_map=None, pages=None, browse_map=None, error=None):
        self.search_map, self.pages, self.browse_map = search_map or {}, pages or {}, browse_map or {}
        self.error, self.calls = error, []

    def search(self, q, _deadline=None):
        self.calls.append(("search", q))
        if self.error:
            raise self.error
        return {"results": [dict(c) for c in self.search_map.get(q, [])]}

    def probe_anime(self, slug, kind="anime", _deadline=None):
        self.calls.append(("slug", slug))
        if self.error:
            raise self.error
        return self.pages.get(slug)

    def browse(self, filters, _deadline=None):
        self.calls.append(("browse", tuple(sorted(filters.items()))))
        if self.error:
            raise self.error
        return [dict(c) for c in self.browse_map.get(tuple(sorted(filters.items())), [])]

    slug_variants = staticmethod(wit_search.slug_variants)
    item_url = staticmethod(wit_search.item_url)


def card(slug, title, year="", kind="anime", **extra):
    return {"slug": slug, "kind": kind, "title": title, "year": year, **extra}


SOLO = {"provider": "tenrai", "provider_id": "52299", "mal_id": 52299, "title": "Solo Leveling", "english": "Solo Leveling",
        "romaji": "Ore dake Level Up na Ken", "synonyms": ["Only I Level Up"], "year": 2024, "type": "TV", "episodes": 12}
SOLO2 = {"provider": "tenrai", "provider_id": "58567", "mal_id": 58567, "title": "Solo Leveling Season 2 -Arise from the Shadow-",
         "romaji": "Ore dake Level Up na Ken Season 2: Arise from the Shadow", "year": 2025, "type": "TV", "episodes": 13}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="witdl_resolver_")
        self.db_path = Path(self.tmp) / "t.db"
        db.init_db(self.db_path)

    def resolve(self, meta, site, **kw):
        return wr.resolve(meta, site=site, db_path=self.db_path, **kw)


class Scoring(unittest.TestCase):
    def test_similarity_is_tolerant_but_not_sloppy(self):
        self.assertEqual(wr.similarity("Re:Zero", "re zero"), 1.0)
        self.assertGreater(wr.similarity("Ore dake Level Up na Ken", "Ore dake Level Up na Ken Season 2 Arise"), 0.85)
        self.assertLess(wr.similarity("Naruto", "Bleach"), 0.4)

    def test_season_mismatch_loses_to_the_right_season(self):
        s1 = card("ore-dake-level-up-na-ken", "Ore dake Level Up na Ken", "2024")
        s2 = card("ore-dake-level-up-na-ken-season-2-arise-from-the-shadow", "Ore dake Level Up na Ken Season 2 -Arise from the Shadow-", "2025")
        a1, _ = wr.score_candidate(SOLO, s1)
        a2, _ = wr.score_candidate(SOLO, s2)
        b1, _ = wr.score_candidate(SOLO2, s1)
        b2, _ = wr.score_candidate(SOLO2, s2)
        self.assertGreater(a1, a2)
        self.assertGreater(b2, b1)

    def test_movie_does_not_match_a_series(self):
        movie = {"title": "Kimi no Na wa", "type": "Movie", "year": 2016}
        series = card("kimi-no-na-wa", "Kimi no Na wa", "2016", kind="anime")
        film = card("kimi-no-na-wa", "Kimi no Na wa", "2016", kind="movie")
        self.assertGreater(wr.score_candidate(movie, film)[0], wr.score_candidate(movie, series)[0])

    def test_queries_include_variants_and_four_char_prefixes_last(self):
        qs = [q for q, _ in wr.build_queries(SOLO2)]
        self.assertIn("Ore dake Level Up na Ken 2nd season", qs)
        self.assertIn("Ore dake Level Up na Ken season 2", qs)
        prefix = [q for q, label in wr.build_queries(SOLO) if label.startswith("prefix")]
        self.assertTrue(all(len(q) >= 3 for q in prefix))
        self.assertLessEqual(len(qs), wr.MAX_SEARCH_QUERIES)

    def test_browse_filters_relax_progressively_and_never_repeat(self):
        meta = {"title": "X", "type": "TV", "year": 2024, "season": "winter", "status": "Finished Airing", "studio": "A-1"}
        steps = wr.browse_filter_steps(meta)
        self.assertGreater(len(steps), 2)
        self.assertEqual(len({tuple(sorted(s.items())) for s in steps}), len(steps))
        self.assertGreater(len(steps[0]), len(steps[-1]))
        self.assertIn("year", steps[-1])


class Chain(Base):
    def test_search_strategy_finds_the_page_first(self):
        site = FakeSite(search_map={"Solo Leveling": [card("solo-leveling", "Solo Leveling", "2024")]})
        r = self.resolve(SOLO, site)
        self.assertEqual((r["status"], r["slug"], r["strategy"]), ("resolved", "solo-leveling", "search"))
        self.assertEqual([c[0] for c in site.calls], ["search"])

    def test_falls_back_to_slug_probes_when_search_finds_nothing(self):
        page = {"slug": "ore-dake-level-up-na-ken-season-2-arise-from-the-shadow", "kind": "anime",
                "title": "Ore dake Level Up na Ken Season 2 -Arise from the Shadow-", "info": {"year": "2025"}, "count": 13}
        site = FakeSite(pages={page["slug"]: page})
        r = self.resolve(SOLO2, site)
        self.assertEqual((r["status"], r["slug"], r["strategy"]), ("resolved", page["slug"], "slug"))

    def test_falls_back_to_browse_and_relaxes_filters_on_zero_results(self):
        meta = {"title": "Hidden Gem", "type": "TV", "year": 2023, "season": "fall", "status": "Finished Airing"}
        steps = wr.browse_filter_steps(meta)
        key = tuple(sorted(steps[-1].items()))
        site = FakeSite(browse_map={key: [card("hidden-gem", "Hidden Gem", "2023")]})
        r = self.resolve(meta, site, strategies=("browse",))
        self.assertEqual((r["status"], r["slug"], r["strategy"]), ("resolved", "hidden-gem", "browse"))
        self.assertGreater(len([c for c in site.calls if c[0] == "browse"]), 1)

    def test_close_runners_up_are_ambiguous_not_guessed(self):
        meta = {"title": "Gintama", "year": 2006}
        site = FakeSite(search_map={"Gintama": [card("gintama", "Gintama", "2006"), card("gintama-2006", "Gintama", "2006")]})
        r = self.resolve(meta, site, strategies=("search",))
        self.assertEqual(r["status"], "ambiguous")
        self.assertGreaterEqual(len(r["candidates"]), 2)

    def test_nothing_found_is_reported_not_silent(self):
        r = self.resolve({"title": "Totally Unknown Show 9000"}, FakeSite())
        self.assertEqual(r["status"], "not_found")
        self.assertTrue(r["attempts"])

    def test_rate_limit_stops_the_whole_resolution(self):
        site = FakeSite(error=wit_search.SiteError("slow down", "ratelimit"))
        r = self.resolve(SOLO, site)
        self.assertEqual((r["status"], r["code"]), ("error", "ratelimit"))
        self.assertEqual(len(site.calls), 1)

    def test_resolution_is_bounded_by_the_budget(self):
        site = FakeSite()
        r = self.resolve({"title": "Another Unknown Show"}, site, budget=0.01)
        self.assertIn(r["status"], ("not_found", "error"))
        self.assertLessEqual(len(site.calls), 2)


class Cache(Base):
    def test_success_is_cached_with_provider_ids_and_provenance(self):
        site = FakeSite(search_map={"Solo Leveling": [card("solo-leveling", "Solo Leveling", "2024")]})
        self.resolve(SOLO, site)
        row = wr.cache_get(SOLO, self.db_path)
        self.assertEqual((row["provider"], row["provider_id"], row["slug"], row["strategy"]), ("tenrai", "52299", "solo-leveling", "search"))
        self.assertIn("52299", row["ids_json"])

    def test_second_resolution_makes_no_site_requests(self):
        site = FakeSite(search_map={"Solo Leveling": [card("solo-leveling", "Solo Leveling", "2024")]})
        self.resolve(SOLO, site)
        again = FakeSite()
        r = self.resolve(SOLO, again)
        self.assertEqual((r["status"], r["strategy"], r["found_by"]), ("resolved", "cache", "search"))
        self.assertEqual(again.calls, [])

    def test_provider_ids_never_collide(self):
        site = FakeSite(search_map={"Solo Leveling": [card("solo-leveling", "Solo Leveling", "2024")]})
        self.resolve(SOLO, site)
        anilist = dict(SOLO, provider="anilist")             # same number, different provider: must not hit the cache
        self.assertIsNone(wr.cache_get(anilist, self.db_path))

    def test_a_manual_choice_is_remembered(self):
        meta = {"provider": "tenrai", "provider_id": "1", "title": "Gintama", "year": 2006}
        wr.remember_choice(meta, "gintama-2006", "anime", self.db_path)
        r = self.resolve(meta, FakeSite())
        self.assertEqual((r["slug"], r["found_by"]), ("gintama-2006", "manual"))

    def test_a_vanished_cached_page_is_forgotten_and_resolved_again(self):
        wr.cache_put(SOLO, {"slug": "old-slug", "kind": "anime"}, "search", "q", 0.9, self.db_path)
        import sqlite3
        with db._write_lock:
            conn = db.get_connection(self.db_path)
            conn.execute("UPDATE wit_resolutions SET last_verified_at = 0")
            conn.commit(); conn.close()
        site = FakeSite(search_map={"Solo Leveling": [card("solo-leveling", "Solo Leveling", "2024")]})   # probe of old-slug -> None
        r = self.resolve(SOLO, site)
        self.assertEqual(r["slug"], "solo-leveling")


if __name__ == "__main__":
    unittest.main()
