import os
import tempfile
import unittest
from pathlib import Path

import db
from library_manager import LibraryManager, parse_video_filename


class TestLibraryManager(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="witdl_test_lib_")
        self.db_path = Path(self.tmp_dir) / "test_lib.db"
        db.init_db(self.db_path)
        self.lm = LibraryManager(db_path=self.db_path)

    def test_parse_filename_patterns(self):
        # S01E01 standard
        p1 = parse_video_filename("Attack.on.Titan.S01E05.1080p.mkv")
        self.assertEqual(p1["title"], "Attack on Titan")
        self.assertEqual(p1["season"], 1)
        self.assertEqual(p1["episode"], 5)
        self.assertIsNone(p1["episode_end"])

        # Multi-episode
        p2 = parse_video_filename("Demon Slayer - S02E01-E02.mp4")
        self.assertEqual(p2["season"], 2)
        self.assertEqual(p2["episode"], 1)
        self.assertEqual(p2["episode_end"], 2)

        # Season X Episode Y
        p3 = parse_video_filename("Breaking Bad Season 2 Episode 7.mkv")
        self.assertEqual(p3["title"], "Breaking Bad")
        self.assertEqual(p3["season"], 2)
        self.assertEqual(p3["episode"], 7)

        # Anime style
        p4 = parse_video_filename("[SubsPlease] Solo Leveling - 08 [1080p].mkv")
        self.assertEqual(p4["title"], "Solo Leveling")
        self.assertEqual(p4["episode"], 8)

    def test_scan_and_missing_episodes(self):
        # Create a mock folder structure with episodes 1, 2, and 4 (missing 3!)
        show_dir = Path(self.tmp_dir) / "Jujutsu Kaisen" / "Season 1"
        show_dir.mkdir(parents=True, exist_ok=True)
        (show_dir / "Jujutsu Kaisen - S01E01.mkv").write_text("v1")
        (show_dir / "Jujutsu Kaisen - S01E02.mkv").write_text("v2")
        (show_dir / "Jujutsu Kaisen - S01E04.mkv").write_text("v4")

        # Synchronously run scan
        self.lm._run_scan([str(self.tmp_dir)], category="anime", on_progress=None)

        items = self.lm.get_items(category="anime")
        self.assertEqual(len(items), 1)
        show = items[0]
        self.assertEqual(show["title"], "Jujutsu Kaisen")
        self.assertEqual(show["downloaded_episodes"], 3)

        # Verify missing episode 3 is detected!
        missing = show["missing_episodes"]
        self.assertIn("Season 1", missing)
        self.assertEqual(missing["Season 1"], [3])

    def test_search_and_category_filter(self):
        # Add two dummy shows
        dir_a = Path(self.tmp_dir) / "AnimeShow"
        dir_b = Path(self.tmp_dir) / "TVShow"
        dir_a.mkdir()
        dir_b.mkdir()
        (dir_a / "AnimeShow - S01E01.mkv").write_text("a")
        (dir_b / "TVShow - S01E01.mp4").write_text("b")

        self.lm._run_scan([str(dir_a)], category="anime", on_progress=None)
        self.lm._run_scan([str(dir_b)], category="tv", on_progress=None)

        # Filter category
        anime_items = self.lm.get_items(category="anime")
        self.assertEqual(len(anime_items), 1)
        self.assertEqual(anime_items[0]["title"], "AnimeShow")

        # Search query
        search_res = self.lm.get_items(search_query="TV")
        self.assertEqual(len(search_res), 1)
        self.assertEqual(search_res[0]["title"], "TVShow")


if __name__ == "__main__":
    unittest.main()


def test_legacy_demo_rows_are_hidden_without_deleting_database_data(tmp_path):
    import db
    from library_manager import LibraryManager

    library_db = tmp_path / 'library.sqlite3'
    db.init_db(library_db)
    manager = LibraryManager(db_path=library_db, history_db_path=tmp_path / 'history.sqlite3')
    conn = db.get_connection(library_db)
    try:
        conn.execute("INSERT INTO library_items (category,title,folder_path,is_demo,last_scanned) VALUES ('anime','Old sample','demo://library/old',1,1)")
        conn.execute("INSERT INTO library_items (category,title,folder_path,is_demo,last_scanned) VALUES ('anime','Real title','/downloads/real',0,1)")
        conn.commit()
    finally:
        conn.close()
    assert [item['title'] for item in manager.get_items()] == ['Real title']
    conn = db.get_connection(library_db)
    try:
        assert conn.execute("SELECT COUNT(*) FROM library_items WHERE is_demo=1").fetchone()[0] == 1
    finally:
        conn.close()
