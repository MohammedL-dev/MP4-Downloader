"""Regression tests for the remaining progress_handover integration points."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import app_backend as ab


class _Settings:
    def snapshot(self):
        return {"sub_api_key_enc": "", "sub_provider": "opensubtitles",
                "sub_auto": False, "ms_auto_refresh": False}


class _Response:
    status_code = 200
    content = b"1\n00:00:01,000 --> 00:00:02,000\nNative subtitle\n"


class TestNativeSubtitleHandover(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="witdl_handover_subs_"))
        self.root = self.tmp / "Demo Show"
        self.season = self.root / "Season 02"
        self.season.mkdir(parents=True)
        self.video = self.season / "Episode 01.mkv"
        self.video.write_bytes(b"video")
        self.api = object.__new__(ab.Api)
        self.api.settings = _Settings()

    def _plan(self):
        return {
            "show": "Demo Show",
            "template": "original",
            "layout": "plex",
            "items": [{
                "name": "Episode 01.mkv", "season": 2, "episode": 1,
                "episode_end": None, "url": "https://index.example/video", "size": 10,
                "attrs": {}, "title": "Demo Show"
            }]
        }

    def _manager_mock(self):
        manager = MagicMock()
        manager.return_value.api_key = ""
        manager.return_value.session.get.return_value = _Response()
        return manager

    def test_selected_native_sidecar_is_copied_to_matching_season_episode(self):
        native = [
            {"name": "Demo.S02E01.en.srt", "url": "https://index.example/s2e1-en.srt",
             "season": 2, "episode": 1, "language": "en", "format": "srt"},
            {"name": "Demo.S02E02.en.srt", "url": "https://index.example/s2e2-en.srt",
             "season": 2, "episode": 2, "language": "en", "format": "srt"},
            {"name": "Demo.S01E01.ar.srt", "url": "https://index.example/s1e1-ar.srt",
             "season": 1, "episode": 1, "language": "ar", "format": "srt"},
        ]
        with patch("app_backend.SubtitleManager", self._manager_mock()) as manager:
            self.api._download_selected_subtitles("Demo Show", self.root, ["English"], native, self._plan())

        saved = self.season / "Episode 01.en.srt"
        self.assertTrue(saved.is_file())
        self.assertEqual(saved.read_bytes(), _Response.content)
        manager.return_value.session.get.assert_called_once_with("https://index.example/s2e1-en.srt", timeout=15)

    def test_existing_subtitle_is_never_overwritten_or_downloaded_again(self):
        existing = self.season / "Episode 01.en.ass"
        existing.write_text("keep this subtitle", encoding="utf-8")
        native = [{"name": "Demo.S02E01.en.srt", "url": "https://index.example/s2e1-en.srt",
                   "season": 2, "episode": 1, "language": "en", "format": "srt"}]
        manager_mock = self._manager_mock()
        with patch("app_backend.SubtitleManager", manager_mock):
            self.api._download_selected_subtitles("Demo Show", self.root, ["en"], native, self._plan())
        self.assertEqual(existing.read_text(encoding="utf-8"), "keep this subtitle")
        manager_mock.return_value.session.get.assert_not_called()

    def test_queued_job_uses_its_selected_languages_even_when_auto_setting_is_off(self):
        self.api._record_queue_item_history = MagicMock()
        self.api._download_selected_subtitles = MagicMock()
        item = {
            "source": "idx", "title": "Demo Show", "dest_dir": str(self.root),
            "payload_json": json.dumps({"sub_langs": ["ja"], "native_subtitles": [{"name": "a.ja.srt"}],
                                         "plan": self._plan()})
        }
        self.api._on_download_complete(item)
        self.api._download_selected_subtitles.assert_called_once_with(
            "Demo Show", str(self.root), ["ja"], [{"name": "a.ja.srt"}], self._plan()
        )


    def test_history_expands_multiepisode_files_and_preserves_disk_status(self):
        on_disk = self.season / "Episode 04.mkv"
        on_disk.write_bytes(b"video")
        history = [{"episode_key": "2:1", "season": 2, "episode": 1, "episode_end": 3}]
        with patch("app_backend.db.get_download_history", return_value=history):
            result = self.api.get_show_history("idx", "Demo Show", str(self.root))
        self.assertEqual(set(result["downloaded_keys"]), {"2:1", "2:2", "2:3"})
        self.assertIn("2:4", result["on_disk_keys"])
        self.assertIn("4", result["on_disk_keys"])

    def test_queue_history_reads_items_from_saved_plan(self):
        item = {
            "source": "idx", "title": "Demo Show", "dest_dir": str(self.root),
            "payload_json": json.dumps({"plan": {"items": [
                {"season": 2, "episode": 3, "episode_end": 4}
            ]}})
        }
        with patch("app_backend.db.record_download") as record:
            self.api._record_queue_item_history(item)
        record.assert_called_once_with("idx", "Demo Show", "Demo Show", 2, 3, "2:3", str(self.root), 4,
                                       poster_url="", media_type="tv")


if __name__ == "__main__":
    unittest.main()
