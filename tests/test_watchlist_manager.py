import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import db
from queue_manager import QueueManager
from watchlist_manager import WatchlistManager


class TestWatchlistManager(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="witdl_test_wl_")
        self.db_path = Path(self.tmp_dir) / "test_wl.db"
        db.init_db(self.db_path)
        self.qm = QueueManager(db_path=self.db_path)
        self.qm.stop_scheduler()
        self.wm = WatchlistManager(queue_mgr=self.qm, db_path=self.db_path)

    def tearDown(self):
        self.qm.stop_scheduler()
        self.wm.stop_auto_checker()

    def test_add_and_get_watchlist(self):
        show_id = self.wm.add_show({
            "source": "wit",
            "source_id": "attack-on-titan",
            "title": "Attack on Titan",
            "known_episodes": [1, 2, 3]
        })
        self.assertGreater(show_id, 0)

        shows = self.wm.get_all()
        self.assertEqual(len(shows), 1)
        self.assertEqual(shows[0]["title"], "Attack on Titan")
        self.assertEqual(shows[0]["known_episodes"], [1, 2, 3])
        self.assertEqual(shows[0]["last_episode"], "3")
        self.assertFalse(shows[0]["has_new"])
        self.assertEqual(shows[0]["url"], "https://witanime.site/anime/attack-on-titan")

    def test_watchlist_add_accepts_ui_watch_url_and_exposes_notification_episodes(self):
        show_id = self.wm.add_show({
            "source": "wit",
            "title": "Sample Anime",
            "url": "https://witanime.site/watch/sample-anime/7",
            "latest_episode": 7,
        })
        show = self.wm.get_show(show_id)
        self.assertEqual(show["source_id"], "sample-anime")
        self.assertEqual(show["known_episodes"], [str(n) for n in range(1, 8)])
        self.assertEqual(show["url"], "https://witanime.site/anime/sample-anime")
        conn = db.get_connection(self.db_path)
        try:
            conn.execute("UPDATE watchlist SET new_episodes_json = '[\"8\",\"9\"]' WHERE id = ?", (show_id,))
            conn.commit()
        finally:
            conn.close()
        refreshed = self.wm.get_show(show_id)
        self.assertTrue(refreshed["has_new"])
        self.assertEqual(refreshed["new_episodes"], ["8", "9"])
        self.assertEqual(refreshed["latest_episode"], "9")

    def test_remove_show(self):
        show_id = self.wm.add_show({
            "source": "wit",
            "source_id": "naruto",
            "title": "Naruto",
        })
        self.assertTrue(self.wm.remove_show(show_id))
        self.assertIsNone(self.wm.get_show(show_id))

    @patch.object(WatchlistManager, "_fetch_source_episodes")
    def test_detect_new_episodes_and_notify(self, mock_fetch):
        # Known episodes are 1, 2. Source now returns 1, 2, 3, 4!
        mock_fetch.return_value = ["1", "2", "3", "4"]
        show_id = self.wm.add_show({
            "source": "wit",
            "source_id": "demon-slayer",
            "title": "Demon Slayer",
            "known_episodes": ["1", "2"],
            "auto_queue": False
        })

        res = self.wm.check_show(show_id)
        self.assertTrue(res["ok"])
        self.assertEqual(res["new_count"], 2)
        self.assertEqual(res["new_episodes"], ["3", "4"])
        self.assertTrue(res["has_new"])
        show = self.wm.get_show(show_id)
        self.assertEqual(show["new_episodes"], ["3", "4"])
        self.assertTrue(show["has_new"])

        # Check that notifications table received a notification
        conn = db.get_connection(self.db_path)
        cur = conn.execute("SELECT title, message FROM notifications;")
        rows = cur.fetchall()
        self.assertEqual(len(rows), 1)
        self.assertIn("Demon Slayer", rows[0]["title"])
        self.assertIn("3, 4", rows[0]["message"])
        conn.close()

    @patch.object(WatchlistManager, "_fetch_source_episodes")
    def test_auto_queue_integration(self, mock_fetch):
        mock_fetch.return_value = ["1", "2", "3"]
        show_id = self.wm.add_show({
            "source": "wit",
            "source_id": "frieren",
            "title": "Frieren",
            "known_episodes": ["1", "2"],
            "auto_queue": True
        })

        res = self.wm.check_show(show_id)
        self.assertTrue(res["ok"])

        # Check queue table: episode 3 should be automatically queued!
        q_items = self.qm.get_all()
        self.assertEqual(len(q_items), 1)
        self.assertIn("Frieren - Ep 3", q_items[0]["title"])

    @patch("cooldown.cooldown_info")
    def test_rate_limit_cooldown_respect(self, mock_cd):
        mock_cd.return_value = {"remaining": 450, "reason": "Rate limited"}
        show_id = self.wm.add_show({
            "source": "wit",
            "source_id": "jujutsu-kaisen",
            "title": "Jujutsu Kaisen",
        })

        res = self.wm.check_show(show_id)
        self.assertFalse(res["ok"])
        self.assertTrue(res.get("cooldown"))
        show = self.wm.get_show(show_id)
        self.assertEqual(show["check_status"], "cooldown")


if __name__ == "__main__":
    unittest.main()
