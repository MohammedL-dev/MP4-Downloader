import os
import tempfile
import time
import unittest
from pathlib import Path

import db
from queue_manager import QueueManager


class TestQueueManager(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="witdl_test_queue_")
        self.db_path = Path(self.tmp_dir) / "test_media.db"
        db.init_db(self.db_path)
        # Create queue manager with autostart=False to test CRUD deterministically
        self.qm = QueueManager(db_path=self.db_path, autostart=False)

    def tearDown(self):
        self.qm.stop_scheduler()

    def test_add_and_get_queue(self):
        item_id = self.qm.add({
            "source": "wit",
            "title": "Solo Leveling",
            "dest_dir": self.tmp_dir,
            "payload": {"url": "https://witanime.site/watch/solo-leveling/1"}
        })
        self.assertGreater(item_id, 0)
        items = self.qm.get_all()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["title"], "Solo Leveling")
        self.assertEqual(items[0]["status"], "pending")
        self.assertEqual(items[0]["payload"]["url"], "https://witanime.site/watch/solo-leveling/1")

    def test_reorder_and_priority(self):
        id1 = self.qm.add({"source": "wit", "title": "Show 1", "dest_dir": self.tmp_dir, "payload": {}})
        id2 = self.qm.add({"source": "wit", "title": "Show 2", "dest_dir": self.tmp_dir, "payload": {}})
        id3 = self.qm.add({"source": "wit", "title": "Show 3", "dest_dir": self.tmp_dir, "payload": {}})

        # Initially order is Show 1, Show 2, Show 3
        items = self.qm.get_all()
        self.assertEqual([i["id"] for i in items], [id1, id2, id3])

        # Move Show 2 up
        self.assertTrue(self.qm.move(id2, "up"))
        items = self.qm.get_all()
        self.assertEqual([i["id"] for i in items], [id2, id1, id3])

        # Move Show 2 down
        self.assertTrue(self.qm.move(id2, "down"))
        items = self.qm.get_all()
        self.assertEqual([i["id"] for i in items], [id1, id2, id3])

        # Set priority on Show 3
        self.assertTrue(self.qm.set_priority(id3, 10))
        items = self.qm.get_all()
        # High priority comes first!
        self.assertEqual(items[0]["id"], id3)

    def test_pause_and_resume(self):
        id1 = self.qm.add({"source": "wit", "title": "Show 1", "dest_dir": self.tmp_dir, "payload": {}})
        self.assertTrue(self.qm.pause(id1))
        item = self.qm.get_item(id1)
        self.assertEqual(item["status"], "paused")

        self.assertTrue(self.qm.resume(id1))
        item = self.qm.get_item(id1)
        self.assertEqual(item["status"], "pending")

    def test_remove_preserves_files(self):
        # Create a dummy media file in dest_dir
        test_file = Path(self.tmp_dir) / "test_ep1.mkv"
        test_file.write_text("dummy video")
        id1 = self.qm.add({"source": "wit", "title": "Show 1", "dest_dir": self.tmp_dir, "payload": {}})

        self.assertTrue(self.qm.remove(id1))
        self.assertIsNone(self.qm.get_item(id1))
        # Ensure file still exists!
        self.assertTrue(test_file.exists())

    def test_retry_and_clear_completed(self):
        id1 = self.qm.add({"source": "wit", "title": "Show 1", "dest_dir": self.tmp_dir, "payload": {}})
        id2 = self.qm.add({"source": "wit", "title": "Show 2", "dest_dir": self.tmp_dir, "payload": {}})

        # Mark id1 failed and id2 completed
        self.qm._update_status(id1, "failed", "Network error")
        self.qm._update_status(id2, "completed")

        # Retry id1
        self.assertTrue(self.qm.retry(id1))
        item = self.qm.get_item(id1)
        self.assertEqual(item["status"], "pending")
        self.assertEqual(item["retry_count"], 1)

        # Clear completed
        cleared = self.qm.clear_completed()
        self.assertEqual(cleared, 1)
        self.assertIsNone(self.qm.get_item(id2))
        self.assertIsNotNone(self.qm.get_item(id1))

    def test_interrupted_recovery(self):
        # Insert a job in 'running' state directly into DB as if crashed
        now = time.time()
        conn = db.get_connection(self.db_path)
        conn.execute(
            "INSERT INTO queue_items (source, title, dest_dir, status, payload_json, created_at, updated_at) "
            "VALUES ('wit', 'Crashed Job', 'C:\\Downloads', 'running', '{}', ?, ?);",
            (now, now)
        )
        conn.commit()
        conn.close()

        # Create new QueueManager instance, which runs _recover_interrupted()
        qm2 = QueueManager(db_path=self.db_path)
        qm2.stop_scheduler()

        items = qm2.get_all()
        recovered = [i for i in items if i["title"] == "Crashed Job"][0]
        self.assertEqual(recovered["status"], "stopped")
        self.assertIn("Interrupted", recovered["error_text"])


if __name__ == "__main__":
    unittest.main()
