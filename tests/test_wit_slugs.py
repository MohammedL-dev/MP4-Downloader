"""Slug guessing for WitAnime pages (no universal rule exists: see wit_search.slug_variants)."""
import unittest

import wit_search as w


class SlugRules(unittest.TestCase):
    def test_punctuation_is_dropped_not_hyphenated(self):
        self.assertEqual(w.slugify("Fate/Grand Order: Shuukyoku Tokuiten - Kani Jikan Shinden Solomon"),
                         "fategrand-order-shuukyoku-tokuiten-kani-jikan-shinden-solomon")

    def test_hyphen_mode(self):
        self.assertEqual(w.slugify("Re:Zero", "hyphen"), "re-zero")
        self.assertEqual(w.slugify("Re:Zero", "drop"), "rezero")

    def test_split_season(self):
        self.assertEqual(w.split_season("Re:Zero 2nd Season Part 2"), ("Re:Zero", 2, 2))
        self.assertEqual(w.split_season("Mushoku Tensei Season 2"), ("Mushoku Tensei", 2, None))
        self.assertEqual(w.split_season("Overlord Third Season"), ("Overlord", 3, None))
        self.assertEqual(w.split_season("Naruto"), ("Naruto", None, None))

    def test_season_stays_before_the_subtitle_like_the_real_site(self):
        slugs = w.slug_variants("Ore dake Level Up na Ken Season 2 -Arise from the Shadow-")
        self.assertIn("ore-dake-level-up-na-ken-season-2-arise-from-the-shadow", slugs)

    def test_all_season_spellings_are_generated(self):
        slugs = w.slug_variants("Kono Subarashii Sekai ni Shukufuku wo! 2nd Season")
        for tail in ("season-2", "2nd-season", "second-season"):
            self.assertIn(f"kono-subarashii-sekai-ni-shukufuku-wo-{tail}", slugs)

    def test_season_and_part(self):
        slugs = w.slug_variants("Shingeki no Kyojin Season 3 Part 2")
        self.assertIn("shingeki-no-kyojin-season-3-part-2", slugs)

    def test_slugs_are_valid_and_unique_and_capped(self):
        slugs = w.slug_variants("The Eminence in Shadow 2nd Season Part 2", limit=10)
        self.assertLessEqual(len(slugs), 10)
        self.assertEqual(len(slugs), len(set(slugs)))
        self.assertTrue(all(w.SLUG_RE.match(s) for s in slugs))

    def test_non_latin_titles_do_not_produce_garbage(self):
        self.assertEqual(w.slug_variants("進撃の巨人"), [])

    def test_browse_url_skips_empty_values(self):
        url = w.browse_url({"type": "tv", "year": "2024", "studio": ""})
        self.assertTrue(url.startswith("https://") and "/browse?" in url)
        self.assertIn("year=2024", url)
        self.assertNotIn("studio", url)


if __name__ == "__main__":
    unittest.main()
