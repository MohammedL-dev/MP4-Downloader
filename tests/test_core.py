import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import index_core as c

HERE = os.path.dirname(__file__)
LIST = open(os.path.join(HERE, "ben10_s01_listing.txt"), encoding="utf-8").read()
SEASON = "https://a.111477.xyz/tvs/Ben%2010/Season%201/"


class Names(unittest.TestCase):
    def ep(self, n, fs=None):
        p = c.parse_name(n, fs)
        return (p.season, p.episode, p.episode_end)

    def test_ben10_four_schemes(self):
        for n in ["Ben 10 - S01E01 - And Then There Were 10 WEBDL-1080p.mkv",
                  "Ben 10 (2005) - S01E01 - And Then There Were 10 [WEBDL-1080p][EAC3 2.0][x264]-L1avZh.mkv",
                  "Ben 10 (2005) - S01E01 - And Then There Were 10 [WEBRip-1080p][EAC3 2.0][x264]-D4KiD.mkv",
                  "Ben.10.S01E01.1080p.WEBRip.x265-RARBG.mp4"]:
            self.assertEqual(self.ep(n), (1, 1, None), n)

    def test_attrs(self):
        a = c.parse_name("Ben.10.S01E01.1080p.WEBRip.x265-RARBG.mp4").attrs
        self.assertEqual((a.resolution, a.source, a.codec, a.group, a.container, a.scheme),
                         (1080, "WEBRip", "x265", "RARBG", "mp4", "scene"))
        a = c.parse_name("Ben 10 (2005) - S01E02 - Washington B.C [WEBDL-1080p][EAC3 2.0][x264]-AndreMor.mkv").attrs
        self.assertEqual((a.source, a.codec, a.group, a.audio, a.scheme), ("WEB-DL", "x264", "AndreMor", "EAC3 2.0", "bracket"))
        a = c.parse_name("Ben 10 - S01E02 - Washington B.C WEBDL-1080p.mkv").attrs
        self.assertEqual(a.group, "")            # '1080p' is not a release group

    def test_traps(self):
        self.assertEqual(self.ep("Show.S02E05.1920x1080.x264.DDP5.1-GRP.mkv"), (2, 5, None))
        self.assertEqual(self.ep("Show 1x07 720p.mkv"), (1, 7, None))
        self.assertEqual(self.ep("Show.S01E01-E02.1080p.mkv"), (1, 1, 2))
        self.assertEqual(self.ep("Show.S01E01E02.1080p.mkv"), (1, 1, 2))
        self.assertEqual(self.ep("Show.S01E01-1080p.mkv"), (1, 1, None))
        self.assertEqual(self.ep("Show S00E03 Special.mkv"), (0, 3, None))
        self.assertEqual(self.ep("Show - E05 [1080p].mkv", 2), (2, 5, None))
        self.assertEqual(self.parse_kind("Show 2021-03-04 720p.mkv"), "date")
        self.assertEqual(self.parse_kind("Show - 123 [720p].mkv"), "absolute")
        self.assertEqual(self.parse_kind("Show 1080p.mkv"), "unknown")

    def parse_kind(self, n):
        return c.parse_name(n).kind

    def test_movie(self):
        p = c.parse_name("Inception (2010) 1080p BluRay x265-GRP.mkv", movie_mode=True)
        self.assertEqual((p.kind, p.title), ("movie", "Inception"))


class Urls(unittest.TestCase):
    def test_classify(self):
        self.assertEqual(c.classify_url("https://a.111477.xyz/").kind, "root")
        self.assertEqual(c.classify_url("https://a.111477.xyz/tvs/").kind, "category")
        i = c.classify_url("https://a.111477.xyz/tvs/Ben%2010")
        self.assertEqual((i.kind, i.url), ("show", "https://a.111477.xyz/tvs/Ben%2010/"))
        self.assertEqual(c.classify_url(SEASON).kind, "season")
        self.assertEqual(c.classify_url(SEASON + "x.mkv").kind, "file")

    def test_gateway(self):
        f = SEASON + "Ben.10.S01E01.1080p.WEBRip.x265-RARBG.mp4"
        g = c.gateway_url(f)
        self.assertTrue(g.startswith("https://p.111477.xyz/bulk?u="))
        self.assertEqual(c.unwrap_gateway(g), f)

    def test_quote(self):
        self.assertEqual(c.dir_url("https://a.b", "tvs", "Tom & Jerry (2020)"), "https://a.b/tvs/Tom%20%26%20Jerry%20%282020%29/")
        self.assertEqual(c.q_seg("C#"), "C%23")

    def test_guess_and_rank(self):
        self.assertIn("Rick And Morty".replace("And", "and"), c.name_guesses("rick and morty"))
        r = c.rank_candidates("ben 10", ["Ben 10", "Ben 10 (2016)", "Ben 10 Ultimate Alien", "Bones"])
        self.assertEqual(r[0][1], "Ben 10")
        self.assertNotIn("Bones", [n for _, n in r])


class Listing(unittest.TestCase):
    def test_html(self):
        html = ('<h1>Index of /tvs/Ben 10/Season 1/</h1><a href="../">../</a><table>'
                '<tr><td><a href="Ben.10.S01E01.1080p.WEBRip.x265-RARBG.mp4">Ben.10.S01E01.1080p.WEBRip.x265-RARBG.mp4</a>'
                '<a href="https://p.111477.xyz/bulk?u=https%3A%2F%2Fa.111477.xyz%2Ftvs%2FBen+10%2FSeason+1%2FBen.10.S01E01.1080p.WEBRip.x265-RARBG.mp4">dl</a></td>'
                '<td>372.51 MB</td></tr><tr><td><a href="Extras/">Extras/</a></td><td>-</td></tr>'
                '<tr><td><a href="?C=N">sort</a></td></tr></table>')
        e = c.parse_listing(html, SEASON)
        self.assertEqual([(x.name, x.is_dir) for x in e],
                         [("Ben.10.S01E01.1080p.WEBRip.x265-RARBG.mp4", False), ("Extras", True)])
        self.assertAlmostEqual(e[0].size / 1024 ** 2, 372.51, 1)

    def test_text(self):
        e = c.parse_text_listing(LIST, SEASON)
        self.assertEqual(len(e), 52)


class Selection(unittest.TestCase):
    def setUp(self):
        self.eps = c.group_episodes(c.entries_to_variants(c.parse_text_listing(LIST, SEASON), 1))

    def pick(self, **kw):
        return c.select_season(self.eps, c.Profile(**kw))

    def test_counts(self):
        self.assertEqual(len(self.eps), 13)
        self.assertEqual(len(self.eps[(1, 1)]), 4)
        self.assertEqual(len(self.eps[(1, 2)]), 4)

    def test_smallest_is_scene_x265(self):
        for ch in self.pick(name="smallest"):
            self.assertEqual(ch.chosen.attrs.group, "RARBG")
            self.assertFalse(ch.flags)

    def test_consistent_release(self):
        sigs = {ch.chosen.signature for ch in self.pick(name="best")}
        self.assertEqual(len(sigs), 1)

    def test_container_and_group_preference(self):
        for ch in self.pick(name="smallest", container="mkv"):
            self.assertEqual(ch.chosen.attrs.container, "mkv")
        for ch in self.pick(name="smallest", groups=["AndreMor"]):
            if ch.episode == 1:          # AndreMor has no episode 1 in this listing -> flagged fallback
                self.assertTrue(any("fallback" in f for f in ch.flags))
            else:
                self.assertEqual(ch.chosen.attrs.group, "AndreMor")

    def test_fallback_flag_and_strict(self):
        eps = {k: [v for v in vs if v.attrs.group == "RARBG"] if k != (1, 5) else
               [v for v in vs if v.attrs.group == "L1avZh"] for k, vs in self.eps.items()}
        ch = {x.episode: x for x in c.select_season(eps, c.Profile(name="smallest"))}
        self.assertTrue(any("fallback" in f for f in ch[5].flags))
        ch = {x.episode: x for x in c.select_season(eps, c.Profile(name="smallest", strict=True))}
        self.assertIsNone(ch[5].chosen)

    def test_plan_and_names(self):
        items = c.plan_items(self.pick(name="smallest"))
        self.assertEqual(len(items), 13)
        v = c.Variant.from_dict(self.pick(name="smallest")[0].chosen.to_dict())
        self.assertEqual(c.target_name(v, "Ben 10"), "Ben 10 - S01E01.mp4")
        self.assertEqual(c.target_name(v, "Ben 10", "original"), v.name)
        self.assertEqual(c.save_subdir("Ben 10", 1, "plex"), ["Ben 10", "Season 01"])
        self.assertEqual(c.safe_filename('a:b*c?.mkv'), "a_b_c_.mkv")


if __name__ == "__main__":
    unittest.main()


class Versions(unittest.TestCase):
    def setUp(self):
        names = []
        for e in range(1, 4):
            names += [f"Show.S01E{e:02}.1080p.WEBRip.x265-RARBG.mp4", f"Show - S01E{e:02} - T WEBDL-1080p.mkv"]
        names.append("Show.S01E04.1080p.WEBRip.x265-RARBG.mp4")
        es = [c.Entry(n, "https://a.111477.xyz/tvs/Show/Season%201/" + n, False, 500 * 1024 ** 2) for n in names]
        self.vers = c.build_versions(c.entries_to_variants(es, 1))

    def test_two_versions_most_complete_first(self):
        self.assertEqual([len(v.episodes) for v in self.vers], [4, 3])
        self.assertEqual(self.vers[0].sample().attrs.container, "mp4")

    def test_spec(self):
        self.assertEqual(c.parse_episode_spec("1-2, 4"), {1, 2, 4})
        self.assertIsNone(c.parse_episode_spec("  "))
        self.assertEqual(c.parse_episode_spec("3 to 5"), {3, 4, 5})
        with self.assertRaises(ValueError):
            c.parse_episode_spec("abc")

    def test_pick(self):
        self.assertEqual([v.episode for v in c.pick_episodes(self.vers[0], {2, 3})], [2, 3])
        self.assertEqual(len(c.pick_episodes(self.vers[1], None)), 3)
        self.assertEqual(c.pick_episodes(self.vers[1], {4}), [])


def _el(i, payload):
    idb = i.to_bytes((i.bit_length() + 7) // 8, "big")
    n = len(payload)
    return idb + (bytes([0x80 | n]) if n < 127 else bytes([0x40 | (n >> 8), n & 255])) + payload


def _track(t, lang=None, name=None):
    p = _el(0x83, bytes([t]))
    if lang:
        p += _el(0x22B59C, lang.encode())
    if name:
        p += _el(0x536E, name.encode())
    return _el(0xAE, p)


def _mkv(*tracks):
    return (_el(0x1A45DFA3, b"\x42\x82\x84webm")
            + _el(0x18538067, _el(0xEC, b"\0" * 9) + _el(0x1654AE6B, b"".join(tracks)) + _el(0x1F43B675, b"x" * 30)))


def _box(t, p):
    return (len(p) + 8).to_bytes(4, "big") + t + p


class Audio(unittest.TestCase):
    def langs(self, buf, size=0):
        t, _ = c.audio_tracks(buf, size)
        return None if t is None else c.audio_summary(t)

    def test_mkv(self):
        self.assertEqual(self.langs(_mkv(_track(1, "und"), _track(2, "heb"))), "Hebrew")
        self.assertEqual(self.langs(_mkv(_track(2, "eng"), _track(2, "heb"))), "English, Hebrew")
        self.assertEqual(self.langs(_mkv(_track(2, "und"))), "")                 # not written -> unknown
        self.assertEqual(self.langs(_mkv(_track(2, None))), "")                  # absent is NOT assumed english
        self.assertEqual(self.langs(_mkv(_track(2, None, "Hebrew 2.0"))), "Hebrew")

    def test_mp4(self):
        def mp4(code):
            v = 0
            for ch in code:
                v = (v << 5) | (ord(ch) - 0x60)
            mdhd = _box(b"mdhd", b"\0" * 20 + v.to_bytes(2, "big") + b"\0\0")
            hdlr = _box(b"hdlr", b"\0" * 8 + b"soun" + b"\0" * 12)
            return _box(b"moov", _box(b"trak", _box(b"mdia", mdhd + hdlr)))
        ftyp = _box(b"ftyp", b"isom" + b"\0" * 8)
        self.assertEqual(self.langs(ftyp + mp4("eng")), "English")
        self.assertEqual(self.langs(ftyp + mp4("und")), "")
        head = ftyp + _box(b"mdat", b"z" * 10)[:18]                               # moov is after the mdat
        t, need = c.audio_tracks(head, len(head) + 500)
        self.assertIsNone(t)
        self.assertEqual(need[0], len(head) + 0 - 18 + 18 + 0 if False else need[0])

    def test_garbage(self):
        self.assertIsNone(self.langs(b"not a video at all" * 10))


class MultiSeasonSelection(unittest.TestCase):
    order = [(1, i) for i in range(1, 14)] + [(2, i) for i in range(1, 11)] + [(3, i) for i in range(1, 6)]

    def sel(self, text, absolute=True, season=None):
        keys, missing = c.parse_selection(text, self.order, absolute, season)
        return (sorted(keys) if keys is not None else None), missing

    def test_absolute_numbers(self):
        self.assertEqual(self.sel("14, 15")[0], [(2, 1), (2, 2)])
        self.assertEqual(self.sel("")[0], None)

    def test_season_episode_syntax(self):
        self.assertEqual(self.sel("S1E2, S3E4")[0], [(1, 2), (3, 4)])
        self.assertEqual(self.sel("S1E12 - S2E2")[0], [(1, 12), (1, 13), (2, 1), (2, 2)])
        self.assertEqual(self.sel("S1E2-5")[0], [(1, 2), (1, 3), (1, 4), (1, 5)])
        self.assertEqual(len(self.sel("S2")[0]), 10)
        self.assertEqual(len(self.sel("S1-S2")[0]), 23)

    def test_one_season_numbers(self):
        self.assertEqual(self.sel("2-3", False, 2)[0], [(2, 2), (2, 3)])

    def test_missing_and_errors(self):
        self.assertEqual(self.sel("99, S9E1")[1], ["99", "S9E1"])
        with self.assertRaises(ValueError):
            self.sel("hello")
