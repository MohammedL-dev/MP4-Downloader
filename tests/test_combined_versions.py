import unittest

import index_core as ic


class CombinedReleaseTests(unittest.TestCase):
    def variant(self, episode, group, resolution=1080):
        return ic.Variant(
            name=f"Example - S01E{episode:02d} [{group}] [{resolution}p].mkv",
            url=f"https://example.test/{group}/{episode}.mkv",
            size=1000 * 1024 * 1024,
            season=1,
            episode=episode,
            attrs=ic.Attrs(resolution=resolution, source="WEBRip", codec="x265",
                           container="mkv", group=group),
        )

    def test_combines_existing_episodes_from_multiple_releases(self):
        variants = ([self.variant(n, "X") for n in (1, 2, 3)] +
                    [self.variant(n, "Y") for n in (5, 6, 7)])
        mixed = ic.build_combined_version(variants, ic.Profile(name="balanced", target_res=1080))
        self.assertIsNotNone(mixed)
        self.assertTrue(mixed._is_combined)
        self.assertEqual(sorted(k[1] for k in mixed.episodes), [1, 2, 3, 5, 6, 7])
        self.assertNotIn((1, 4), mixed.episodes)
        self.assertEqual(len(ic.pick_selection(mixed, set(mixed.episodes))), 6)

    def test_does_not_offer_combine_when_one_release_is_complete(self):
        complete = [self.variant(n, "X") for n in (1, 2, 3)]
        partial = [self.variant(1, "Y"), self.variant(3, "Y")]
        self.assertIsNone(ic.build_combined_version(complete + partial))

    def test_missing_episode_in_every_release_is_not_invented(self):
        variants = [self.variant(n, "X") for n in (1, 2)] + [self.variant(n, "Y") for n in (4, 5)]
        mixed = ic.build_combined_version(variants)
        self.assertIsNotNone(mixed)
        self.assertEqual(set(mixed.episodes), {(1, 1), (1, 2), (1, 4), (1, 5)})


if __name__ == "__main__":
    unittest.main()
