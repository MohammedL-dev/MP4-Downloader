"""Ratings are shown and stored on a 10-point scale; provider scores are normalised and old data is converted safely."""
import tempfile
import time
import unittest
from pathlib import Path

import db
import ratings


class Normalisation(unittest.TestCase):
    def test_every_provider_lands_on_ten(self):
        self.assertEqual(ratings.normalize_provider_score("anilist", 84), 8.4)      # 0-100
        self.assertEqual(ratings.normalize_provider_score("tmdb", 7.6), 7.6)        # 0-10
        self.assertEqual(ratings.normalize_provider_score("tenrai", 6.7), 6.7)      # show score 0-10
        self.assertEqual(ratings.normalize_provider_score("tenrai_episode", 4.5), 9.0)   # episode poll 0-5

    def test_half_step_precision_is_kept(self):
        self.assertEqual(ratings.to_ten_point(4.5, 5), 9.0)
        self.assertEqual(ratings.to_ten_point(4.3, 5), 8.6)
        self.assertEqual(ratings.to_ten_point(0.5, 5), 1.0)

    def test_bad_values_give_nothing_and_never_exceed_ten(self):
        for bad in (None, "", "abc", 0, -1, float("nan"), True):
            self.assertIsNone(ratings.to_ten_point(bad, 10), bad)
        self.assertEqual(ratings.to_ten_point(11, 10), 10.0)

    def test_episode_meta_is_converted_and_keeps_the_original(self):
        out = ratings.normalize_episode_meta({"title": "A", "rating": 4.4, "rating_scale": 5})
        self.assertEqual((out["rating"], out["rating_scale"], out["rating_raw"], out["rating_scale_raw"]), (8.8, 10, 4.4, 5.0))

    def test_an_already_ten_point_meta_is_unchanged_and_conversion_is_not_repeated(self):
        once = ratings.normalize_episode_meta({"rating": 4.4, "rating_scale": 5})
        twice = ratings.normalize_episode_meta(once)
        self.assertEqual(twice["rating"], 8.8)

    def test_display(self):
        self.assertEqual(ratings.display_ten_point(4.5, 5), "9.0")
        self.assertEqual(ratings.display_ten_point(None), "")


class Migration(unittest.TestCase):
    def setUp(self):
        self.path = Path(tempfile.mkdtemp(prefix="witdl_rating_")) / "r.db"
        db.init_db(self.path)
        self.conn = db.get_connection(self.path)
        self.conn.execute("PRAGMA foreign_keys=OFF")

    def tearDown(self):
        self.conn.close()

    def put(self, ep, rating, scale, source):
        self.conn.execute(
            "INSERT INTO library_episode_metadata (item_id, season, episode, title, rating, rating_scale, source, updated_at) "
            "VALUES (1, 1, ?, 'T', ?, ?, ?, ?)", (ep, rating, scale, source, time.time()))

    def row(self, ep):
        return dict(self.conn.execute("SELECT * FROM library_episode_metadata WHERE episode = ?", (ep,)).fetchone())

    def test_five_point_rows_are_doubled_and_the_original_is_kept(self):
        self.put(1, 4.5, 5, "tenrai")
        self.assertEqual(db._migrate_ratings_to_ten_point(self.conn), 1)
        r = self.row(1)
        self.assertEqual((r["rating"], r["rating_scale"], r["rating_orig"], r["rating_scale_orig"]), (9.0, 10.0, 4.5, 5.0))

    def test_ten_point_sources_are_left_alone(self):
        self.put(2, 7.6, 10, "tmdb")
        self.put(3, 8.2, 10, "tenrai")           # above 5.0, so it cannot be a Tenrai episode poll: untouched
        self.assertEqual(db._migrate_ratings_to_ten_point(self.conn), 0)
        self.assertEqual((self.row(2)["rating"], self.row(3)["rating"]), (7.6, 8.2))
        self.assertEqual(self.row(2)["rating_orig"], 7.6)

    def test_legacy_tenrai_rows_mislabelled_as_ten_are_detected(self):
        self.put(4, 3.8, 10, "tenrai")           # written before the scale column existed: back-filled with 10
        self.assertEqual(db._migrate_ratings_to_ten_point(self.conn), 1)
        self.assertEqual(self.row(4)["rating"], 7.6)

    def test_rows_without_a_rating_are_untouched(self):
        self.put(5, None, 5, "tenrai")
        self.assertEqual(db._migrate_ratings_to_ten_point(self.conn), 0)

    def test_running_it_twice_never_doubles_again(self):
        self.put(6, 2.0, 5, "tenrai")
        db._migrate_ratings_to_ten_point(self.conn)
        db._migrate_ratings_to_ten_point(self.conn)
        self.assertEqual(self.row(6)["rating"], 4.0)

    def test_init_db_records_the_migration_marker(self):
        row = self.conn.execute("SELECT version FROM schema_migrations WHERE version = 7").fetchone()
        self.assertIsNotNone(row)


if __name__ == "__main__":
    unittest.main()
