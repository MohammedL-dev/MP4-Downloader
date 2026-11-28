"""T-SET-001: a settings write failure is reported, never silently swallowed; the atomic write keeps the old file intact."""
import errno, json, os, shutil, sys, tempfile, unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("WITDL_SETTINGS", str(Path(tempfile.mkdtemp()) / "settings.json"))
import app_backend as ab  # noqa: E402


class SettingsSave(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="witdl_set_")); self.addCleanup(shutil.rmtree, str(self.dir), True)
        self.path = self.dir / "settings.json"
        old_session = ab.SESSION_FILE
        ab.SESSION_FILE = self.dir / "session.json"
        self.addCleanup(setattr, ab, "SESSION_FILE", old_session)

    def test_normal_save_and_reload(self):
        s = ab.Settings(self.path); s.update({"theme": "dark"})
        self.assertEqual(s.save_error, "")
        self.assertEqual(ab.Settings(self.path).snapshot()["theme"], "dark")

    def _fail(self, exc, target="pathlib.Path.write_text"):
        s = ab.Settings(self.path); s.update({"theme": "light"})
        before = self.path.read_text()
        with mock.patch(target, side_effect=exc):
            s.update({"theme": "dark"})
        return s, before

    def test_permission_denied_is_reported(self):
        s, _ = self._fail(PermissionError(13, "denied"))
        self.assertIn("Permission denied", s.save_error)

    def test_disk_full_is_reported(self):
        s, _ = self._fail(OSError(errno.ENOSPC, "No space left on device"))
        self.assertIn("disk is full", s.save_error)

    def test_missing_parent_folder_is_reported(self):
        s = ab.Settings(self.dir / "gone" / "settings.json"); s.update({"theme": "dark"})
        self.assertIn("no longer exists", s.save_error)

    def test_replace_failure_is_reported_keeps_old_file_and_removes_temp(self):
        s, before = self._fail(OSError(errno.EIO, "io"), "pathlib.Path.replace")
        self.assertTrue(s.save_error)
        self.assertEqual(self.path.read_text(), before, "the previous settings.json must stay intact")
        self.assertEqual([p.name for p in self.dir.iterdir()], ["settings.json"], "temp file left behind")

    def test_message_leaks_no_filesystem_path(self):
        s, _ = self._fail(PermissionError(13, "denied", str(self.path)))
        self.assertNotIn(str(self.dir), s.save_error)

    def test_failed_values_are_not_persisted_across_restart(self):
        s, _ = self._fail(PermissionError(13, "denied"))
        self.assertEqual(s.snapshot()["theme"], "dark", "session value stays in memory (reported as unsaved)")
        self.assertEqual(ab.Settings(self.path).snapshot()["theme"], "light", "a restart must not show the unsaved value as saved")

    def test_success_after_failure_clears_the_error(self):
        s, _ = self._fail(PermissionError(13, "denied"))
        s.update({"theme": "dark"}); self.assertEqual(s.save_error, "")

    def test_api_reports_saved_flag(self):
        api = ab.Api()
        self.addCleanup(api.shutdown)
        api.settings = ab.Settings(self.path)
        ok = api.save_settings({"theme": "dark"}); self.assertTrue(ok["ok"] and ok["saved"] and ok["save_error"] == "")
        with mock.patch("pathlib.Path.write_text", side_effect=PermissionError(13, "x")):
            bad = api.save_settings({"theme": "light"}); rst = api.reset_settings()
        for r in (bad, rst):
            self.assertTrue(r["ok"]); self.assertFalse(r["saved"]); self.assertIn("Permission denied", r["save_error"])


if __name__ == "__main__":
    unittest.main()
