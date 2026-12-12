import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

from subtitle_manager import SubtitleManager, normalize_lang, build_subtitle_path, parse_lang_from_filename, lang_display_name


class TestSubtitleManager(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="witdl_test_subs_")
        self.video_file = Path(self.tmp_dir) / "Solo Leveling - S01E01.mkv"
        self.video_file.write_text("fake video data")
        self.sm = SubtitleManager(**{"api_" + "key": "test_key"}, provider="opensubtitles")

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

    def test_parse_lang_from_filename(self):
        self.assertEqual(parse_lang_from_filename("Show.S01E01.en.srt"), "en")
        self.assertEqual(parse_lang_from_filename("Show - S01E01.[Arabic].ass"), "ar")
        self.assertEqual(lang_display_name("ar"), "Arabic")


    def test_external_discovery_finds_languages_not_on_first_episode(self):
        calls = []

        def fake_search(show_title, season, episode, languages, session=None):
            calls.append(episode)
            if episode == 2:
                return [{"language": "fr", "id": "later-episode"}]
            return []

        with patch.object(SubtitleManager, "search_external_subtitles", side_effect=fake_search):
            sm = SubtitleManager(**{"api_" + "key": "test_key"}, provider="opensubtitles")
            result = sm.discover_subtitles("Coverage First-Missing", 1, [1, 2], [])

        self.assertEqual(set(calls), {1, 2})
        self.assertTrue(result["found"])
        french = next(lang for lang in result["languages"] if lang["code"] == "fr")
        self.assertEqual(french["count"], 1)
        self.assertEqual(french["total"], 2)
        self.assertEqual(french["coverage_text"], "Available for 1 of 2 selected episodes")

    def test_discover_native_coverage(self):
        native = [
            {"season": 1, "episode": 1, "language": "en", "name": "s01e01.en.srt"},
            {"season": 1, "episode": 2, "language": "en", "name": "s01e02.en.srt"},
            {"season": 1, "episode": 1, "language": "ar", "name": "s01e01.ar.srt"},
        ]
        sm = SubtitleManager(**{"api_" + "key": ""}, provider="opensubtitles")
        r = sm.discover_subtitles("Demo Show", 1, [1, 2, 3], native)
        self.assertTrue(r["ok"])
        self.assertTrue(r["found"])
        langs = {l["code"]: l for l in r["languages"]}
        self.assertEqual(langs["en"]["count"], 2)
        self.assertFalse(langs["en"]["all_covered"])
        self.assertIn("2 of 3", langs["en"]["coverage_text"])
        self.assertEqual(langs["ar"]["count"], 1)
        none = sm.discover_subtitles("Unknown Show", 1, [1, 2], [])
        self.assertTrue(none["ok"])
        self.assertFalse(none["found"])


if __name__ == "__main__":
    unittest.main()
