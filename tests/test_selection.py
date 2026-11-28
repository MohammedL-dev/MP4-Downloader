"""T-IDX-SEL-001: season anchor selection is driven by the profile's preference; coverage only decides between near-equals."""
import sys, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import index_core as ic  # noqa: E402

MB = 1024 ** 2


def season(mid_eps=(1, 2, 3, 4), big_eps=(1, 2, 3, 4), low_eps=(1, 2, 3, 4), n=4, mid_group="MID", mid_ext="mkv"):
    ents = []
    for e in range(1, n + 1):
        if e in big_eps: ents.append(ic.Entry(f"Show.S01E{e:02}.2160p.BluRay.x265-BIG.mkv", f"https://h/big{e}.mkv", False, 4000 * MB))
        if e in mid_eps: ents.append(ic.Entry(f"Show.S01E{e:02}.1080p.WEB-DL.x265-{mid_group}.{mid_ext}", f"https://h/mid{e}.{mid_ext}", False, 800 * MB))
        if e in low_eps: ents.append(ic.Entry(f"Show.S01E{e:02}.720p.WEBRip.x264-LOW.mp4", f"https://h/low{e}.mp4", False, 250 * MB))
    return ic.group_episodes(ic.entries_to_variants(ents, 1))


def pick(eps, **kw):
    return ic.select_season(eps, ic.Profile(**kw))


def groups(ch):
    return [c.chosen.attrs.group if c.chosen else None for c in ch]


class Balanced(unittest.TestCase):
    def test_full_coverage_picks_1080p(self):
        self.assertEqual(groups(pick(season(), name="balanced")), ["MID"] * 4)

    def test_three_of_four_keeps_1080p_anchor_with_fallback_flag(self):
        ch = pick(season(mid_eps=(1, 2, 4)), name="balanced")
        self.assertEqual(groups(ch)[:2] + groups(ch)[3:], ["MID", "MID", "MID"])
        self.assertTrue(any("fallback" in f for f in ch[2].flags), ch[2].flags)
        self.assertFalse(any("fallback" in f for f in ch[0].flags))
        self.assertNotEqual(ch[2].chosen.attrs.group, "MID")          # the best remaining alternative, not a crash / None

    def test_half_coverage_is_still_meaningful(self):
        self.assertEqual(groups(pick(season(mid_eps=(1, 2)), name="balanced"))[:2], ["MID", "MID"])

    def test_one_of_four_is_too_patchy_to_anchor(self):
        ch = pick(season(mid_eps=(1,)), name="balanced")
        self.assertEqual(groups(ch), ["BIG"] * 4)                       # the complete release anchors the season; one MID file is not forced on it
        self.assertFalse(any("fallback" in f for c in ch for f in c.flags))

    def test_every_episode_gets_a_choice(self):
        for mid in ((), (1,), (1, 2), (1, 2, 4), (1, 2, 3, 4)):
            self.assertTrue(all(c.chosen for c in pick(season(mid_eps=mid), name="balanced")), mid)

    def test_tie_is_deterministic(self):
        a = groups(pick(season(big_eps=(), low_eps=(), mid_eps=(1, 2, 3, 4)), name="balanced"))
        b = groups(pick(season(big_eps=(), low_eps=(), mid_eps=(1, 2, 3, 4)), name="balanced"))
        self.assertEqual(a, b)


class OtherProfilesUnchanged(unittest.TestCase):
    def test_best_and_smallest(self):
        eps = lambda: season(mid_eps=(1, 2, 4))
        self.assertEqual(groups(pick(eps(), name="best")), ["BIG"] * 4)
        self.assertEqual(groups(pick(eps(), name="smallest")), ["LOW"] * 4)

    def test_strict_marks_missing_instead_of_mixing(self):
        ch = pick(season(mid_eps=(1, 2, 4)), name="balanced", strict=True)
        self.assertIsNone(ch[2].chosen)
        self.assertTrue(any("missing" in f for f in ch[2].flags), ch[2].flags)
        self.assertEqual(groups(ch)[:2] + groups(ch)[3:], ["MID"] * 3)

    def test_preferred_group_still_wins(self):
        self.assertEqual(groups(pick(season(mid_eps=(1, 2, 4)), name="balanced", groups=["BIG"])), ["BIG"] * 4)
        self.assertEqual(groups(pick(season(), name="balanced", groups=["LOW"])), ["LOW"] * 4)

    def test_container_preference_still_applies(self):
        ch = pick(season(mid_ext="mp4"), name="smallest", container="mkv", min_res=480)
        self.assertEqual(ch[0].chosen.attrs.container, "mkv")

    def test_min_resolution_flag_still_set(self):
        ch = pick(season(), name="smallest", min_res=1080)
        self.assertTrue(any("below" in f for f in ch[0].flags) or ch[0].chosen.attrs.resolution >= 1080)


class EqualTierCompleteness(unittest.TestCase):
    """Two releases in the same quality tier: a (marginally better) incomplete one must not beat a complete one."""
    def eps(self, n=4, miss=3):
        ents = []
        for e in range(1, n + 1):
            ents.append(ic.Entry(f"Show.S01E{e:02}.1080p.WEB-DL.x264-FULL.mkv", f"https://h/full{e}.mkv", False, 900 * MB))
            if e != miss:
                ents.append(ic.Entry(f"Show.S01E{e:02}.1080p.WEB-DL.x265-BETTER.mkv", f"https://h/better{e}.mkv", False, 1500 * MB))
        return ic.group_episodes(ic.entries_to_variants(ents, 1))

    def test_complete_release_wins_in_same_tier(self):
        for prof in ("best", "balanced"):
            ch = ic.select_season(self.eps(), ic.Profile(name=prof))
            self.assertEqual({c.chosen.attrs.group for c in ch}, {"FULL"}, prof)
            self.assertFalse(any("fallback" in f for c in ch for f in c.flags), prof)


if __name__ == "__main__":
    unittest.main()
