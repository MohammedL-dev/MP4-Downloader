import unittest
from unittest.mock import patch
from unified_search import UnifiedSearch


class TestUnifiedSearch(unittest.TestCase):
    def setUp(self):
        self.searcher = UnifiedSearch()

    @patch.object(UnifiedSearch, "_search_tmdb")
    @patch.object(UnifiedSearch, "_search_wit")
    def test_unified_search_merge(self, mock_wit, mock_tmdb):
        mock_tmdb.return_value = {
            "ok": True,
            "results": [
                {
                    "id": 1001,
                    "title": "Solo Leveling",
                    "original_title": "Ore dake Level Up na Ken",
                    "year": 2024,
                    "media_type": "tv",
                    "poster_url": "https://image.tmdb.org/t/p/w500/poster1.jpg",
                    "overview": "They call him the weakest hunter..."
                }
            ]
        }
        mock_wit.return_value = {
            "ok": True,
            "results": [
                {
                    "name": "Solo Leveling",
                    "slug": "solo-leveling",
                    "kind": "anime",
                    "year": 2024,
                    "poster_url": "https://witanime.site/poster2.jpg",
                    "story": "Arabic story description"
                }
            ]
        }

        res = self.searcher.search("Solo Leveling")
        self.assertTrue(res["ok"])
        self.assertEqual(len(res["results"]), 1)
        card = res["results"][0]
        self.assertEqual(card["title"], "Solo Leveling")
        # Should have both sources!
        self.assertIn("wit", card["sources"])
        self.assertIn("idx", card["sources"])
        self.assertEqual(card["sources_detail"]["wit"]["slug"], "solo-leveling")

    @patch.object(UnifiedSearch, "_search_tmdb")
    @patch.object(UnifiedSearch, "_search_wit")
    def test_wit_failure_resilience(self, mock_wit, mock_tmdb):
        mock_tmdb.return_value = {
            "ok": True,
            "results": [
                {
                    "id": 2002,
                    "title": "Breaking Bad",
                    "year": 2008,
                    "media_type": "tv"
                }
            ]
        }
        mock_wit.return_value = {"ok": False, "error": "Site cooldown"}

        res = self.searcher.search("Breaking Bad")
        self.assertTrue(res["ok"])
        self.assertEqual(len(res["results"]), 1)
        self.assertEqual(res["results"][0]["title"], "Breaking Bad")
        self.assertEqual(res["results"][0]["sources"], ["idx"])
        self.assertGreater(len(res["errors"]), 0)


if __name__ == "__main__":
    unittest.main()
