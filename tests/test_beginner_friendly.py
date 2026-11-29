"""
Unit tests for Priority 2, 4, 5: First-Run Wizard, Human-Friendly Error Handling,
and Trust & Safety features in app_backend.py.
"""
import os
import tempfile
import unittest
from pathlib import Path

from app_backend import (
    Api,
    JobTracker,
    Settings,
    _episode_keys_from_filename,
    explain_error,
    find_episode_file,
    friendly_failure,
)


class TestBeginnerFriendlyErrors(unittest.TestCase):
    """Priority 4: Human-Friendly Error Handling."""

    def test_explain_error_categories(self):
        cases = [
            ("Failed: HTTP 429 Too Many Requests", "Slow Down"),
            ("Failed: Cloudflare Turnstile verification challenge", "Verification"),
            ("Failed: [Errno 28] No space left on device", "Drive Out of Space"),
            ("Failed: Connection reset by peer / timeout", "Internet Connection"),
            ("Failed: Permission denied C:\\Downloads", "Permission"),
            ("Failed: 404 Not Found stream vanished", "File Not Found"),
            ("Failed: Requested quality 1080p is unavailable", "Quality"),
            ("Failed: Something totally mysterious", "Download Issue"),
        ]
        for raw, expected_title_part in cases:
            res = explain_error("failed", raw, raw)
            self.assertIn("title", res)
            self.assertIn("what_happened", res)
            self.assertIn("safety", res)
            self.assertIn("action", res)
            self.assertIn("can_retry", res)
            self.assertIn("technical", res)
            self.assertIn(expected_title_part.lower(), res["title"].lower())
            # Trust & Safety: every explanation must reassure the user about file safety
            self.assertTrue(len(res["safety"]) > 5)
            self.assertIn("safe", res["safety"].lower())

    def test_friendly_failure_backward_compatibility(self):
        msg = friendly_failure(
            "failed",
            "Failed: Cloudflare Turnstile challenge encountered",
        )
        self.assertTrue(isinstance(msg, str))
        self.assertTrue(len(msg) > 5)

    def test_job_tracker_error_info_enrichment(self):
        with tempfile.TemporaryDirectory() as tmp:
            tracker = JobTracker("wit", "Solo Leveling", "1080p", str(tmp))
            tracker.add_episode("1", "Episode 1", None, "Solo Leveling 1")
            tracker.feed_line("[EP 1] -> FAILED: Cloudflare challenge")
            ep1 = tracker.eps.get("1")
            self.assertIsNotNone(ep1)
            self.assertEqual(ep1.get("status"), "failed")
            self.assertIn("error_info", ep1)
            self.assertEqual(ep1["error_info"]["can_retry"], True)
            self.assertIn("challenge", ep1["error_info"]["technical"].lower())

            snap = tracker.snapshot()
            self.assertIn("error_info", snap["episodes"][0])


class TestTrustAndSafetyFileOperations(unittest.TestCase):
    """Priority 5: Trust and Safety, File Finding, Playback."""

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.dest = Path(self.tmp_dir.name)

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_find_episode_file_found(self):
        # Create an episode file
        ep_file = self.dest / "Solo Leveling - 01 [1080p].mp4"
        ep_file.write_text("dummy video content")

        found = find_episode_file(str(self.dest), "1", "Solo Leveling")
        self.assertIsNotNone(found)
        self.assertEqual(Path(found).resolve(), ep_file.resolve())

    def test_find_episode_file_in_subfolder(self):
        series_folder = self.dest / "Solo Leveling"
        series_folder.mkdir()
        ep_file = series_folder / "Episode 05.mkv"
        ep_file.write_text("dummy")

        found = find_episode_file(str(self.dest), "5", "Solo Leveling")
        self.assertIsNotNone(found)
        self.assertEqual(Path(found).resolve(), ep_file.resolve())

    def test_find_episode_file_not_found(self):
        found = find_episode_file(str(self.dest), "99", "NonExistent")
        self.assertIsNone(found)

    def test_open_file_missing_validation(self):
        api = Api()
        res = api.open_file(str(self.dest / "does_not_exist.mp4"))
        self.assertFalse(res["ok"])
        self.assertIn("does not exist", res["error"].lower())

        res_empty = api.open_file("")
        self.assertFalse(res_empty["ok"])


class TestFirstRunWizard(unittest.TestCase):
    """Priority 2: First-Run Wizard and Settings Persistence."""

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.settings_file = Path(self.tmp_dir.name) / "test_settings.json"

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_wizard_completion_flow(self):
        api = Api()
        api.settings = Settings(self.settings_file)

        # Default settings: wizard is not completed
        self.assertFalse(api.is_wizard_completed()["completed"])

        # Complete wizard with preferences
        prefs = {
            "dir": str(self.tmp_dir.name),
            "quality": "FHD",
            "allow_lower": True,
            "pref_audio": "original",
            "sub_auto": True,
            "sub_langs": ["ar"],
            "idx_layout": "plex",
            "idx_naming": "original",
            "batch_size": 5,
        }
        res = api.complete_wizard(prefs)
        self.assertTrue(res["ok"])
        self.assertTrue(api.is_wizard_completed()["completed"])

        # Verify saved settings via snapshot
        loaded = api.settings.snapshot()
        self.assertTrue(loaded["wizard_completed"])
        self.assertEqual(loaded["dir"], str(self.tmp_dir.name))
        self.assertEqual(loaded["quality"], "FHD")
        self.assertTrue(loaded["allow_lower"])
        self.assertEqual(loaded["pref_audio"], "original")
        self.assertEqual(loaded["sub_langs"], ["ar"])
        self.assertEqual(loaded["idx_layout"], "plex")
        self.assertEqual(loaded["idx_naming"], "original")
        self.assertEqual(loaded["batch_size"], 5)
        self.assertTrue(str(loaded.get("dir_idx", "")).endswith("Series"))

        # Reset wizard
        reset_res = api.reset_wizard()
        self.assertTrue(reset_res["ok"])
        self.assertFalse(api.is_wizard_completed()["completed"])
        reloaded = api.settings.snapshot()
        self.assertFalse(reloaded["wizard_completed"])


class TestWitUiSimplification(unittest.TestCase):
    """Verifies removal of 'Already have an episode link?' and unified search/URL input."""

    def setUp(self):
        root = Path(__file__).resolve().parent.parent
        self.html = (root / "ui" / "index.html").read_text(encoding="utf-8")
        self.js = (root / "ui" / "app.js").read_text(encoding="utf-8")

    def test_link_box_removed_from_html(self):
        self.assertNotIn("Already have an episode link?", self.html)
        self.assertNotIn('id="witLinkBox"', self.html)
        self.assertNotIn('id="witUrlFb"', self.html)
        self.assertNotIn('id="witUrlIcon"', self.html)

    def test_unified_download_ui_present(self):
        self.assertIn('id="mainQuery"', self.html)
        self.assertIn('id="mainPaste"', self.html)
        self.assertIn('id="mainSearchBtn"', self.html)
        self.assertIn('id="showWorkflow"', self.html)
        self.assertIn('id="episodesContainer"', self.html)
        self.assertIn('id="episodesCount"', self.html)
        self.assertIn('id="subDiscoveryBox"', self.html)
        self.assertIn('id="storageStatusBar"', self.html)
        self.assertIn('data-source="wit"', self.html)
        self.assertIn('data-source="idx"', self.html)
        self.assertNotIn('id="unifQuery"', self.html)
        self.assertNotIn("Global Search", self.html)
        self.assertIn('id="wizStep5"', self.html)
        self.assertIn("Limited storage: episodes per batch", self.html)

    def test_url_detection_in_app_js(self):
        self.assertIn("function parseWitUrl(", self.js)
        self.assertIn("WIT_RE = /https?:\\/\\/[^\\/\\s]+\\/(?:watch|episode)\\/", self.js)
        self.assertIn("parseWitUrl(q)", self.js)
        self.assertIn("wit_open", self.js)
        self.assertIn("function runSubtitleDiscovery", self.js)
        self.assertIn("function selectNextBatch", self.js)
        self.assertIn("get_show_history", self.js)
        self.assertIn("WIZ_TOTAL_STEPS = 5", self.js)


class TestDownloadHistoryKeys(unittest.TestCase):
    def test_episode_keys_from_filename(self):
        self.assertEqual(_episode_keys_from_filename("Show Name - S01E07", "idx"), {"1:7", "7"})
        self.assertEqual(_episode_keys_from_filename("Show Name - S02E03", "wit"), {"3"})
        self.assertEqual(_episode_keys_from_filename("Solo Leveling - 12", "wit"), {"12"})
        self.assertEqual(_episode_keys_from_filename("Demo E05", "idx"), {"1:5", "5"})


if __name__ == "__main__":
    unittest.main()
