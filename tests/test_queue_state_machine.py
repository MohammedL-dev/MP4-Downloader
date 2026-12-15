"""Queue: state machine (queued, running, paused, cancelled, failed, completed), payload coercion and instant failures.

Root causes pinned here:
  * The Download screen and the Library queue `servers` as a {server: enabled} dict; the engine command needs a comma
    string. The dict reached subprocess.Popen -> TypeError -> the job "failed" within a second, no browser opened.
  * Cancel wrote 'stopped', which the UI did not know, so the row had no buttons and could not be removed.
  * A process that died instantly could clear active_proc BEFORE it was assigned, leaving the queue blocked.
"""
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import db
import queue_manager as qm_mod
from queue_manager import PayloadError, QueueManager, wit_engine_options, wit_servers_csv


class Payload(unittest.TestCase):
    def test_ui_dict_plus_priority_becomes_an_ordered_comma_list(self):
        csv = wit_servers_csv({"servers": {"mediafire": True, "gofile": False, "workupload": True},
                               "priority": ["workupload", "gofile", "mediafire"]})
        self.assertEqual(csv, "workupload,mediafire")

    def test_watchlist_string_and_list_are_accepted(self):
        self.assertEqual(wit_servers_csv({"servers": "mediafire,gofile"}), "mediafire,gofile")
        self.assertEqual(wit_servers_csv({"servers": ["mediafire", "gofile"]}), "mediafire,gofile")

    def test_missing_servers_use_the_defaults(self):
        self.assertEqual(wit_servers_csv({}), "mediafire,workupload,gofile,wahmi")

    def test_all_servers_off_is_a_clear_error_not_a_crash(self):
        with self.assertRaises(PayloadError) as ctx:
            wit_servers_csv({"servers": {"mediafire": False}, "priority": ["mediafire"]})
        self.assertIn("No download server", str(ctx.exception))

    def test_odd_server_names_are_dropped(self):
        self.assertEqual(wit_servers_csv({"servers": "good-one,bad name;rm"}), "good-one")

    def test_engine_options_are_typed(self):
        opt = wit_engine_options({"url": "https://witanime.site/watch/x/1", "start": "2", "end": 5, "parallel": "9",
                                  "episodes": ["3", 1, 3], "servers": {"gofile": True}, "priority": ["gofile"]})
        self.assertEqual((opt["start"], opt["end"], opt["parallel"], opt["episodes"], opt["servers"]), (2, 5, 8, [1, 3], "gofile"))
        self.assertIsInstance(opt["servers"], str)

    def test_missing_url_and_bad_numbers_explain_themselves(self):
        with self.assertRaises(PayloadError):
            wit_engine_options({"servers": "gofile"})
        with self.assertRaises(PayloadError):
            wit_engine_options({"url": "https://x/watch/a/1", "start": "abc"})


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="witdl_q_sm_")
        self.db_path = Path(self.tmp) / "q.db"
        db.init_db(self.db_path)
        self.qm = QueueManager(db_path=self.db_path, autostart=False)

    def tearDown(self):
        self.qm.stop_scheduler()

    def add(self, title="Show", status=None, **payload):
        item_id = self.qm.add({"source": "wit", "title": title, "dest_dir": self.tmp,
                               "payload": {"url": "https://witanime.site/watch/show/1", **payload}})
        if status:
            self.qm._update_status(item_id, status)
        return item_id

    def status(self, item_id):
        return self.qm.get_item(item_id)["status"]


class Transitions(Base):
    def test_cancel_keeps_the_entry_as_cancelled_and_it_can_be_retried_or_removed(self):
        i = self.add()
        self.assertTrue(self.qm.cancel(i))
        self.assertEqual(self.status(i), "cancelled")
        self.assertTrue(self.qm.retry(i))
        self.assertEqual(self.status(i), "pending")
        self.assertTrue(self.qm.cancel(i))
        self.assertTrue(self.qm.remove(i))
        self.assertIsNone(self.qm.get_item(i))

    def test_invalid_transitions_are_refused_with_a_reason(self):
        done = self.add("Done", "completed")
        self.assertFalse(self.qm.cancel(done))
        ok, why = self.qm.can("cancel", done)
        self.assertFalse(ok)
        self.assertIn("finished", why)
        self.assertFalse(self.qm.pause(done))
        failed = self.add("Failed", "failed")
        self.assertFalse(self.qm.resume(failed))
        pending = self.add("Pending")
        self.assertFalse(self.qm.retry(pending))

    def test_pause_and_resume(self):
        i = self.add()
        self.assertTrue(self.qm.pause(i))
        self.assertEqual(self.status(i), "paused")
        self.assertFalse(self.qm.pause(i))
        self.assertTrue(self.qm.resume(i))
        self.assertEqual(self.status(i), "pending")

    def test_retry_clears_the_old_error(self):
        i = self.add()
        self.qm._update_status(i, "failed", "boom")
        self.assertEqual(self.qm.get_item(i)["error_text"], "boom")
        self.assertTrue(self.qm.retry(i))
        self.assertEqual(self.qm.get_item(i)["error_text"], "")

    def test_interrupted_items_can_resume_cancel_or_retry(self):
        i = self.add("Interrupted", "stopped")
        self.assertTrue(self.qm.can("resume", i)[0] and self.qm.can("cancel", i)[0] and self.qm.can("retry", i)[0])

    def test_clear_finished_removes_completed_and_cancelled_only(self):
        a, b, c, d = self.add("A", "completed"), self.add("B", "cancelled"), self.add("C", "failed"), self.add("D")
        self.assertEqual(self.qm.clear_finished(), 2)
        self.assertIsNone(self.qm.get_item(a))
        self.assertIsNone(self.qm.get_item(b))
        self.assertIsNotNone(self.qm.get_item(c))
        self.assertIsNotNone(self.qm.get_item(d))
        self.assertEqual(self.qm.clear_finished(include_failed=True), 1)

    def test_remove_never_touches_files(self):
        f = Path(self.tmp) / "episode.mkv"
        f.write_bytes(b"data")
        i = self.add("Has file", "completed")
        self.qm.remove(i)
        self.assertTrue(f.exists())

    def test_cancelled_is_ordered_before_completed_in_the_list(self):
        done, cancelled = self.add("Done", "completed"), self.add("Cancelled", "cancelled")
        ids = [x["id"] for x in self.qm.get_all()]
        self.assertLess(ids.index(cancelled), ids.index(done))


class InstantFailure(Base):
    """Drive _execute_job with a stand-in engine so no browser or download starts."""

    def run_job(self, i, engine):
        with patch("app_backend.EngineProc", engine):
            self.qm._execute_job(self.qm.get_item(i))

    def wait_for(self, i, final, timeout=3.0):
        end = time.time() + timeout
        while time.time() < end and self.status(i) not in final:
            time.sleep(0.02)
        return self.status(i)

    def test_ui_style_payload_reaches_the_engine_as_strings(self):
        seen = {}

        class Engine:
            def __init__(self, cmd, on_line, on_progress, on_exit, env_extra=None):
                seen["cmd"] = cmd
                threading.Thread(target=lambda: on_exit(0, False), daemon=True).start()

        i = self.add(servers={"mediafire": True, "gofile": False}, priority=["gofile", "mediafire"], start=1, end=3)
        self.run_job(i, Engine)
        self.assertIn(self.wait_for(i, ("completed", "failed")), ("completed", "failed"))
        self.assertTrue(all(isinstance(part, str) for part in seen["cmd"]), seen["cmd"])
        self.assertIn("mediafire", seen["cmd"])

    def test_bad_payload_fails_with_a_readable_message(self):
        i = self.add(servers={"mediafire": False}, priority=["mediafire"])
        self.run_job(i, lambda *a, **k: self.fail("engine must not start"))
        item = self.qm.get_item(i)
        self.assertEqual(item["status"], "failed")
        self.assertIn("No download server", item["error_text"])

    def test_engine_that_cannot_start_reports_why(self):
        def broken(*a, **k):
            raise OSError("python.exe not found")

        i = self.add()
        self.run_job(i, broken)
        item = self.qm.get_item(i)
        self.assertEqual(item["status"], "failed")
        self.assertIn("python.exe not found", item["error_text"])
        self.assertIsNone(self.qm.active_proc)

    def test_a_process_that_dies_instantly_does_not_leave_the_queue_blocked(self):
        class Engine:
            def __init__(self, cmd, on_line, on_progress, on_exit, env_extra=None):
                threading.Thread(target=lambda: on_exit(1, False), daemon=True).start()   # exits before __init__ returns

        i = self.add()
        self.run_job(i, Engine)
        self.assertEqual(self.wait_for(i, ("failed",)), "failed")
        deadline = time.time() + 2
        while self.qm.active_proc is not None and time.time() < deadline:
            time.sleep(0.02)
        self.assertIsNone(self.qm.active_proc)
        self.assertTrue(self.qm.get_item(i)["error_text"])

    def test_user_cancel_wins_over_what_the_dying_process_reports(self):
        released = threading.Event()
        holder = {}

        class Engine:
            def __init__(self, cmd, on_line, on_progress, on_exit, env_extra=None):
                holder["on_exit"] = on_exit

            def kill(self):
                threading.Thread(target=lambda: holder["on_exit"](1, True), daemon=True).start()

        i = self.add()
        self.run_job(i, Engine)
        self.assertEqual(self.status(i), "running")
        self.assertTrue(self.qm.cancel(i))
        self.assertEqual(self.wait_for(i, ("cancelled", "failed", "stopped")), "cancelled")


if __name__ == "__main__":
    unittest.main()
