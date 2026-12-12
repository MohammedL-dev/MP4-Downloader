"""The download history must remember every episode, whatever way the show is named, and survive deleted files."""
import sqlite3
import tempfile
import unittest
from pathlib import Path

import db
import history_sync

URL = "https://a.111477.xyz/tvs/Ben%2010%20-%20Alien%20Force/"
TITLE = "Ben 10 - Alien Force"


class HistoryIdentity(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.path = self.tmp / "h.sqlite3"

    def rec(self, show_id, ep, **kw):
        return db.record_download("idx", show_id, TITLE, 2, ep, f"2:{ep}", "x", db_path=self.path, **kw)

    def test_title_link_and_mirror_are_the_same_show(self):
        self.rec(TITLE, 1); self.rec(URL, 2); self.rec("https://d.111477.xyz/tvs/Ben 10 - Alien Force", 3)
        for sid in (TITLE, URL, "ben 10: alien force"):
            self.assertEqual(len(db.get_download_history("idx", sid, db_path=self.path)), 3, sid)
        self.assertEqual(len({r["show_id"] for r in db.get_all_download_history(db_path=self.path)}), 1)

    def test_old_split_history_is_merged_without_losing_rows(self):
        db.get_history_connection(self.path).close()
        c = sqlite3.connect(self.path)
        c.execute("DROP INDEX IF EXISTS uq_dl_history_show_key"); c.execute("DELETE FROM history_schema WHERE version=2")
        for sid, ep in ((TITLE, 1), (URL, 2), (URL, 1)):       # episode 1 exists under both names
            c.execute("INSERT INTO download_history(source,show_id,show_title,season,episode,episode_key,downloaded_at,show_key)"
                      " VALUES('idx',?,?,2,?,?,1.0,'')", (sid, TITLE, ep, f"2:{ep}"))
        c.commit(); c.close()
        rows = db.get_download_history("idx", TITLE, db_path=self.path)
        self.assertEqual(sorted(r["episode_key"] for r in rows), ["2:1", "2:2"])

    def test_wit_title_alias_is_adopted_by_the_slug(self):
        db.record_download("wit", "Some Anime", "Some Anime", 1, 1, "1", db_path=self.path)
        db.record_download("wit", "some-anime-slug", "Some Anime", 1, 2, "2", db_path=self.path)
        self.assertEqual(db.merge_history_aliases("wit", "some-anime-slug", ["Some Anime"], db_path=self.path), 1)
        rows = db.get_download_history("wit", "some-anime-slug", db_path=self.path)
        self.assertEqual([r["episode_key"] for r in rows], ["1", "2"])


class DiskSync(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.path = self.tmp / "h.sqlite3"
        self.show = self.tmp / "Show"
        (self.show / "Season 02").mkdir(parents=True)

    def touch(self, rel, size=10):
        f = self.show / rel
        f.write_bytes(b"x" * size)
        return f

    def test_files_on_disk_are_recorded_and_deleted_files_stay_remembered(self):
        f1 = self.touch("Season 02/Show - S02E01.mkv"); self.touch("Season 02/Show - S02E02.mkv")
        self.touch("Season 02/Show - S02E03.mkv.part"); self.touch("Season 02/Show - S02E04.mkv", size=0)
        found = history_sync.scan_show_folder("idx", self.show)
        self.assertEqual([i["episode"] for i in found], [1, 2])
        self.assertEqual(db.sync_disk_episodes("idx", "Show", "Show", found, db_path=self.path), 2)
        self.assertEqual(db.sync_disk_episodes("idx", "Show", "Show", found, db_path=self.path), 0)   # no duplicates
        f1.unlink()                                                                                  # user deletes it
        self.assertEqual(db.sync_disk_episodes("idx", "Show", "Show", history_sync.scan_show_folder("idx", self.show),
                                               db_path=self.path), 0)
        keys = {r["episode_key"] for r in db.get_download_history("idx", "Show", db_path=self.path)}
        self.assertEqual(keys, {"2:1", "2:2"})
        row = [r for r in db.get_download_history("idx", "Show", db_path=self.path) if r["episode_key"] == "2:2"][0]
        self.assertTrue(row["file_path"].endswith("S02E02.mkv") and row["origin"] == "disk-scan")

    def test_wit_names_use_the_leading_episode_number(self):
        self.touch("E10 - Ben 10 Alien Force S01E01.mp4")
        self.assertEqual(history_sync.parse_episode_span("E10 - Ben 10 Alien Force S01E01", "wit"), (1, 10, 10))
        self.assertEqual([i["episode"] for i in history_sync.scan_show_folder("wit", self.show)], [10])

    def test_unmarked_episode_is_not_brought_back_until_downloaded_again(self):
        self.touch("Season 02/Show - S02E01.mkv")
        found = history_sync.scan_show_folder("idx", self.show)
        db.sync_disk_episodes("idx", "Show", "Show", found, db_path=self.path)
        db.unmark_download_history_episodes("idx", "Show", ["2:1"], db_path=self.path)
        self.assertEqual(db.sync_disk_episodes("idx", "Show", "Show", found, db_path=self.path), 0)
        self.assertEqual(db.get_download_history("idx", "Show", db_path=self.path), [])
        db.record_download("idx", "Show", "Show", 2, 1, "2:1", "p", db_path=self.path)
        self.assertEqual(len(db.get_download_history("idx", "Show", db_path=self.path)), 1)

    def test_removed_show_stays_removed_until_a_new_download(self):
        self.touch("Season 02/Show - S02E01.mkv")
        found = history_sync.scan_show_folder("idx", self.show)
        db.sync_disk_episodes("idx", "Show", "Show", found, db_path=self.path)
        db.clear_download_history("idx", "Show", db_path=self.path)
        self.assertEqual(db.sync_disk_episodes("idx", "Show", "Show", found, db_path=self.path), 0)
        db.record_download("idx", "Show", "Show", 2, 5, "2:5", "p", db_path=self.path)
        self.assertEqual(db.sync_disk_episodes("idx", "Show", "Show", found, db_path=self.path), 1)

    def test_download_folder_itself_is_never_scanned_as_a_show(self):
        base = self.tmp
        folders = history_sync.candidate_folders(str(base), ["Show"], hint=str(base))
        self.assertEqual([p.name for p in folders], ["Show"])


if __name__ == "__main__":
    unittest.main()
