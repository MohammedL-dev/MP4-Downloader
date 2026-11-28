import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

from subtitle_manager import SubtitleManager, normalize_lang, build_subtitle_path


class TestSubtitleManager(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="witdl_test_subs_")
        self.video_file = Path(self.tmp_dir) / "Solo Leveling - S01E01.mkv"
        self.video_file.write_text("fake video data")
        self.sm = SubtitleManager(api_key="test_key", provider="opensubtitles")

    def test_normalize_lang(self):
        self.assertEqual(normalize_lang("eng"), "en")
        self.assertEqual(normalize_lang("English"), "en")
        self.assertEqual(normalize_lang("ara"), "ar")
        self.assertEqual(normalize_lang("Arabic"), "ar")
        self.assertEqual(normalize_lang("Japanese"), "ja")

    def test_build_subtitle_path(self):
        sub_path = build_subtitle_path(str(self.video_file), "en", "srt")
        expected = Path(self.tmp_dir) / "Solo Leveling - S01E01.en.srt"
        self.assertEqual(sub_path, expected)

        sub_ar = build_subtitle_path(str(self.video_file), "ar", "ass")
        self.assertEqual(sub_ar, Path(self.tmp_dir) / "Solo Leveling - S01E01.ar.ass")

    def test_do_not_overwrite_existing_subtitle(self):
        existing_sub = Path(self.tmp_dir) / "Solo Leveling - S01E01.en.srt"
        existing_sub.write_text("Existing Subtitle Content")

        res = self.sm.download_subtitle_for_video(
            video_path=str(self.video_file),
            show_title="Solo Leveling",
            season=1,
            episode=1,
            languages=["en"],
            overwrite=False
        )
        self.assertTrue(res["ok"])
        self.assertEqual(len(res["subtitles"]), 1)
        self.assertEqual(res["subtitles"][0]["status"], "exists")
        # Verify content was NOT overwritten
        self.assertEqual(existing_sub.read_text(), "Existing Subtitle Content")

    @patch.object(SubtitleManager, "search_external_subtitles")
    @patch.object(SubtitleManager, "_fetch_subtitle_content")
    def test_download_mocked_subtitle(self, mock_fetch, mock_search):
        mock_search.return_value = [{"id": "123", "file_id": "456", "language": "en"}]
        mock_fetch.return_value = "1\n00:00:01,000 --> 00:00:04,000\nHello World\n"

        res = self.sm.download_subtitle_for_video(
            video_path=str(self.video_file),
            show_title="Solo Leveling",
            season=1,
            episode=1,
            languages=["en"],
            overwrite=True
        )
        self.assertTrue(res["ok"])
        sub_path = Path(self.tmp_dir) / "Solo Leveling - S01E01.en.srt"
        self.assertTrue(sub_path.exists())
        self.assertIn("Hello World", sub_path.read_text())


if __name__ == "__main__":
    unittest.main()
