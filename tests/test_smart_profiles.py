import unittest
from profiles import UserPreferences, select_best_version, evaluate_version


class TestSmartProfiles(unittest.TestCase):
    def setUp(self):
        self.versions = [
            {
                "id": "1080p|WEB-DL|x265|MKV|groupA",
                "resolution": 1080,
                "source": "WEB-DL",
                "codec": "x265",
                "container": "mkv",
                "group": "groupA",
                "avg_size": 400 * 1024 * 1024,
                "complete": True,
            },
            {
                "id": "2160p|BluRay|x265|MKV|groupB",
                "resolution": 2160,
                "source": "BluRay",
                "codec": "x265",
                "container": "mkv",
                "group": "groupB",
                "avg_size": 4000 * 1024 * 1024,
                "complete": True,
            },
            {
                "id": "720p|WEB-DL|x264|MP4|groupC",
                "resolution": 720,
                "source": "WEB-DL",
                "codec": "x264",
                "container": "mp4",
                "group": "groupC",
                "avg_size": 150 * 1024 * 1024,
                "complete": True,
            },
            {
                "id": "480p|WEBRip|x264|MP4|groupD",
                "resolution": 480,
                "source": "WEBRip",
                "codec": "x264",
                "container": "mp4",
                "group": "groupD",
                "avg_size": 80 * 1024 * 1024,
                "complete": True,
            },
        ]

    def test_balanced_profile(self):
        prefs = UserPreferences(profile="balanced", target_res=1080)
        res = select_best_version(self.versions, prefs)
        self.assertIsNotNone(res)
        self.assertEqual(res.chosen_id, "1080p|WEB-DL|x265|MKV|groupA")
        self.assertIn("Balanced", res.reason)
        self.assertIn("1080p", res.chosen_label)
        self.assertGreater(len(res.alternatives), 0)

    def test_best_quality_profile(self):
        prefs = UserPreferences(profile="best")
        res = select_best_version(self.versions, prefs)
        self.assertIsNotNone(res)
        self.assertEqual(res.chosen_id, "2160p|BluRay|x265|MKV|groupB")
        self.assertIn("Best Quality", res.reason)
        self.assertIn("2160p", res.chosen_label)

    def test_smallest_size_profile(self):
        prefs = UserPreferences(profile="smallest", min_res=720)
        res = select_best_version(self.versions, prefs)
        self.assertIsNotNone(res)
        # 480p is smaller but below min_res of 720p, so 720p must be selected!
        self.assertEqual(res.chosen_id, "720p|WEB-DL|x264|MP4|groupC")
        self.assertIn("Smallest", res.reason)

    def test_custom_release_group_and_audio(self):
        audio_map = {
            "1080p|WEB-DL|x265|MKV|groupA": {"langs": ["Japanese"], "text": "Japanese", "state": "known"},
            "2160p|BluRay|x265|MKV|groupB": {"langs": ["English"], "text": "English", "state": "known"},
        }
        prefs = UserPreferences(profile="best", preferred_audio="Japanese")
        res = select_best_version(self.versions, prefs, audio_map)
        self.assertIsNotNone(res)
        # Because Japanese audio is preferred and groupA has Japanese audio, it boosts score
        self.assertIn("Japanese", res.reason)


if __name__ == "__main__":
    unittest.main()
