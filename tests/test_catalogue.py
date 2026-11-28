"""Tests for catalogue-first 111477 search and multi-tier matching (Improvements 3 & 5).
Verifies:
- Cache-first local search avoids guessed-folder network requests when show is in cached index
- Fallback to exact-name guesses when cache has no match
- Multi-tier matching (exact, punctuation-normalized, prefix, substring, token-overlap)
- Ambiguous candidates returned for user selection rather than silently picked
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import index_core as ic  # noqa: E402
import index_dl as idl  # noqa: E402


class FakeSite:
    """Mock site that tracks which URLs were requested."""
    def __init__(self, existing_dirs=None):
        self.requested_urls = []
        self.list_dir_calls = []
        self.existing_dirs = existing_dirs or {}
        self.ua = "test-ua"

    def list_dir(self, url):
        self.list_dir_calls.append(url)
        return self.existing_dirs.get(url, None)

    def throttle(self):
        pass


class TestCatalogueFirstSearch(unittest.TestCase):
    def test_cached_show_avoids_guessed_folder_requests(self):
        site = FakeSite()
        # Mock cached_index to return a catalogue containing "Frieren"
        cached_catalogues = {
            (ic.DEFAULT_ORIGIN, "tvs"): [
                "Sousou no Frieren",
                "Attack on Titan",
                "Fullmetal Alchemist",
            ]
        }

        with mock.patch("index_dl.cached_index", side_effect=lambda origin, cat: cached_catalogues.get((origin, cat))):
            hits = idl.find_show(site, "Sousou no Frieren", category="tvs")

        # Must find the show from cache
        self.assertTrue(hits)
        self.assertEqual(hits[0]["name"], "Sousou no Frieren")
        self.assertEqual(hits[0]["how"], "catalogue match")
        self.assertGreaterEqual(hits[0]["score"], 95)
        # Improvement 3: NO network requests to site.list_dir for guessed folders!
        self.assertEqual(site.list_dir_calls, [], "Guessed folder requests were made despite cache hit!")

    def test_uncached_show_falls_back_to_guesses(self):
        # When show is NOT in cache, it should try guesses via site.list_dir
        expected_url = ic.dir_url(ic.DEFAULT_ORIGIN, "tvs", "My.Unique.Show.2024")
        site = FakeSite(existing_dirs={expected_url: ["Season 01"]})

        with mock.patch("index_dl.cached_index", return_value=None):
            with mock.patch("index_core.name_guesses", return_value=["My.Unique.Show.2024"]):
                hits = idl.find_show(site, "My Unique Show", category="tvs")

        self.assertTrue(hits)
        self.assertEqual(hits[0]["name"], "My.Unique.Show.2024")
        self.assertEqual(hits[0]["how"], "exact name")
        # site.list_dir was called for the guess
        self.assertIn(expected_url, site.list_dir_calls)


class TestMultiTierMatcher(unittest.TestCase):
    def test_tier1_exact_normalized_match(self):
        names = ["Breaking Bad", "Better Call Saul", "The Wire"]
        ranks = ic.rank_candidates("breaking bad", names)
        self.assertEqual(ranks[0][1], "Breaking Bad")
        self.assertEqual(ranks[0][0], 100.0)

    def test_tier2_punctuation_normalized_match(self):
        names = ["Avatar - The Last Airbender", "Stranger Things"]
        # Query with different punctuation (colons instead of hyphens)
        ranks = ic.rank_candidates("Avatar: The Last Airbender", names)
        self.assertTrue(ranks)
        self.assertEqual(ranks[0][1], "Avatar - The Last Airbender")
        self.assertGreaterEqual(ranks[0][0], 95.0)

    def test_tier3_prefix_or_word_match(self):
        names = ["Naruto Shippuden", "Boruto", "Bleach"]
        ranks = ic.rank_candidates("naruto", names)
        self.assertTrue(ranks)
        self.assertEqual(ranks[0][1], "Naruto Shippuden")
        self.assertGreaterEqual(ranks[0][0], 90.0)

    def test_tier4_substring_match(self):
        names = ["Marvels.Daredevil.Complete", "Jessica.Jones"]
        ranks = ic.rank_candidates("daredevil", names)
        self.assertTrue(ranks)
        self.assertEqual(ranks[0][1], "Marvels.Daredevil.Complete")
        self.assertGreaterEqual(ranks[0][0], 82.0)

    def test_tier5_token_overlap(self):
        names = ["Game of Thrones S01-S08", "Boardwalk Empire"]
        ranks = ic.rank_candidates("thrones game", names)
        self.assertTrue(ranks)
        self.assertEqual(ranks[0][1], "Game of Thrones S01-S08")
        self.assertGreaterEqual(ranks[0][0], 78.0)

    def test_ambiguous_matches_ranked_best_first(self):
        names = [
            "Frieren Beyond Journeys End",
            "Sousou no Frieren",
            "Frieren Special",
        ]
        ranks = ic.rank_candidates("frieren", names)
        # Multiple candidates returned, not automatically reduced to 1
        self.assertGreater(len(ranks), 1)
        # All candidates have scores >= 55
        for score, name in ranks:
            self.assertGreaterEqual(score, 55.0)


if __name__ == "__main__":
    unittest.main()
