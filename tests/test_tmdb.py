"""Tests for the TMDB-first workflow: TMDB client, title matching, the 111477 lookup (no network - everything is
faked) and the complete flow  TMDB search -> pick -> 111477 candidates -> pick -> existing downloader.
Run:  python -m unittest tests.test_tmdb   (or the whole suite:  python -m unittest discover -s tests)"""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
FAKE = str(ROOT / "tests" / "fake_engine.py")
os.environ.setdefault("WITDL_SETTINGS", str(Path(tempfile.mkdtemp()) / "settings.json"))
os.environ.setdefault("WITDL_ENGINE_WIT", FAKE)
os.environ.setdefault("WITDL_ENGINE_IDX", FAKE)

import index_dl  # noqa: E402
import tmdb_client as tc  # noqa: E402
import tmdb_match as tm  # noqa: E402
import app_backend as ab  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))
from isolation import isolate_api_test  # noqa: E402


# ------------------------------------------------------------------------------------------------ fakes
class Resp:
    def __init__(self, status=200, data=None, headers=None, content=b""):
        self.status_code, self._data, self.headers, self.content = status, data, headers or {}, content

    def json(self):
        return self._data


def ref(title, year, media="movie", orig="", alts=(), country=(), lang=""):
    return {"title": title, "original_title": orig or title, "year": year, "media_type": media, "titles": list(alts),
            "origin_country": list(country), "original_language": lang}


def best(r, names, cat="tvs"):
    return tm.rank_names(r, names, cat)


# ------------------------------------------------------------------------------------------------ TMDB client
class ClientTests(unittest.TestCase):
    def setUp(self):
        tc._cache.clear()
        self.env = mock.patch.dict(os.environ, {"TMDB_TOKEN": "tok"})
        self.env.start()

    def tearDown(self):
        self.env.stop()

    def test_search_keeps_movies_and_tv_only_and_builds_cards(self):
        data = {"results": [
            {"id": 1, "media_type": "movie", "title": "Parasite", "original_title": "기생충", "release_date": "2019-05-30",
             "overview": "x " * 300, "poster_path": "/p.jpg", "vote_average": 8.49, "origin_country": []},
            {"id": 2, "media_type": "person", "name": "Someone"},
            {"id": 3, "media_type": "tv", "name": "Ben 10", "original_name": "Ben 10", "first_air_date": "2005-12-27", "poster_path": None},
            {"id": 1, "media_type": "movie", "title": "Parasite"}]}
        with mock.patch("requests.get", return_value=Resp(200, data)) as g:
            r = tc.search("parasite")
        self.assertEqual([c["media_type"] for c in r["results"]], ["movie", "tv"])        # person dropped, duplicate dropped
        m, t = r["results"]
        self.assertEqual((m["title"], m["original_title"], m["year"], m["type_label"]), ("Parasite", "기생충", 2019, "Movie"))
        self.assertTrue(m["poster"].startswith("https://image.tmdb.org/t/p/w500/p.jpg"))
        self.assertLessEqual(len(m["overview"]), 241)
        self.assertEqual((t["original_title"], t["poster"], t["year"]), ("", "", 2005))     # same original title -> not repeated
        self.assertEqual(g.call_args.kwargs["headers"]["Authorization"], "Bearer tok")

    def test_short_query_makes_no_request(self):
        with mock.patch("requests.get") as g:
            self.assertEqual(tc.search(" a ")["results"], [])
        g.assert_not_called()

    def test_empty_results(self):
        with mock.patch("requests.get", return_value=Resp(200, {"results": []})):
            self.assertEqual(tc.search("zzzzqqq"), {"results": [], "total": 0})

    def test_credentials_load_from_per_user_config_path(self):
        with tempfile.TemporaryDirectory() as temp:
            config = Path(temp) / "tmdb_config.json"
            config.write_text(json.dumps({"token": "per-user-token"}), encoding="utf-8")
            with mock.patch.dict(os.environ, {"TMDB_TOKEN": "", "TMDB_API_KEY": "",
                                             "WITDL_TMDB_CONFIG": str(config)}):
                self.assertEqual(tc.credentials(), ("per-user-token", ""))

    def test_auth_error_and_missing_key(self):
        with mock.patch("requests.get", return_value=Resp(401, {})):
            with self.assertRaises(tc.TmdbError) as cm:
                tc.search("ben 10")
        self.assertEqual(cm.exception.code, "auth")
        with mock.patch.dict(os.environ, {"TMDB_TOKEN": "", "TMDB_API_KEY": ""}), \
                mock.patch.object(tc, "APP_DIR", Path(tempfile.mkdtemp())):
            with self.assertRaises(tc.TmdbError) as cm:
                tc.search("ben 10")
        self.assertEqual(cm.exception.code, "no_key")

    def test_rate_limit_is_backed_off_using_retry_after_and_then_succeeds(self):
        seq = [Resp(429, {}, {"Retry-After": "2"}), Resp(200, {"results": []})]
        slept = []
        with mock.patch("requests.get", side_effect=seq), mock.patch("time.sleep", side_effect=slept.append):
            self.assertEqual(tc.search("ben 10")["total"], 0)
        self.assertIn(2.0, slept)

    def test_gives_up_politely_after_repeated_429_and_network_errors(self):
        import requests
        with mock.patch("requests.get", return_value=Resp(429, {})), mock.patch("time.sleep"):
            with self.assertRaises(tc.TmdbError) as cm:
                tc.search("ben 10")
        self.assertEqual(cm.exception.code, "busy")
        tc._cache.clear()
        with mock.patch("requests.get", side_effect=requests.ConnectionError("x")), mock.patch("time.sleep"):
            with self.assertRaises(tc.TmdbError) as cm:
                tc.search("ben 10")
        self.assertEqual(cm.exception.code, "network")

    def test_same_search_is_served_from_cache(self):
        with mock.patch("requests.get", return_value=Resp(200, {"results": []})) as g:
            tc.search("ben 10"); tc.search("ben 10")
        self.assertEqual(g.call_count, 1)

    def test_reference_movie_and_tv_alternative_titles(self):
        movie = {"id": 496243, "title": "Parasite", "original_title": "기생충", "release_date": "2019-05-30", "original_language": "ko",
                 "production_countries": [{"iso_3166_1": "KR"}],
                 "alternative_titles": {"titles": [{"title": "Gisaengchung"}, {"title": "Parasite"}]},
                 "translations": {"translations": [{"data": {"title": "寄生蟲"}}, {"data": {"title": ""}}]}}
        with mock.patch("requests.get", return_value=Resp(200, movie)):
            r = tc.reference("movie", 496243)
        self.assertEqual((r["title"], r["original_title"], r["year"], r["origin_country"]), ("Parasite", "기생충", 2019, ["KR"]))
        self.assertEqual(r["titles"], ["Gisaengchung", "Parasite", "寄生蟲"])
        tv = {"id": 5, "name": "Ben 10", "original_name": "Ben 10", "first_air_date": "2005-12-27", "origin_country": ["US"],
              "alternative_titles": {"results": [{"title": "Ben 10: Classic"}]}}
        with mock.patch("requests.get", return_value=Resp(200, tv)):
            r = tc.reference("tv", 5)
        self.assertEqual((r["media_type"], r["year"], r["titles"]), ("tv", 2005, ["Ben 10: Classic"]))
        with self.assertRaises(tc.TmdbError):
            tc.reference("person", 1)

    def test_collection_returns_movie_parts(self):
        payload = {"id": 9, "name": "Example Collection", "parts": [
            {"id": 2, "title": "Part Two", "release_date": "2002-01-01", "poster_path": "/b.jpg"},
            {"id": 1, "title": "Part One", "release_date": "2001-01-01", "poster_path": "/a.jpg"},
        ]}
        with mock.patch.object(tc, "_get", return_value=payload):
            r = tc.collection(9)
        self.assertEqual(r["name"], "Example Collection")
        self.assertEqual([x["title"] for x in r["movies"]], ["Part One", "Part Two"])

    def test_tv_recommendations_are_limited_to_four_and_typed(self):
        payload = {"results": [{"id": i, "name": f"Show {i}", "first_air_date": "2020-01-01"} for i in range(1, 8)]}
        with mock.patch.object(tc, "_get", return_value=payload):
            r = tc.recommendations("tv", 99)
        self.assertEqual(len(r), 4)
        self.assertTrue(all(x["media_type"] == "tv" for x in r))

    def test_poster_only_from_tmdb_host(self):
        with self.assertRaises(tc.TmdbError):
            tc.fetch_poster("https://evil.example/x.jpg")
        with mock.patch("requests.get", return_value=Resp(200, content=b"\xff\xd8abc", headers={"Content-Type": "image/jpeg"})):
            self.assertTrue(tc.fetch_poster("https://image.tmdb.org/t/p/w185/a.jpg").startswith("data:image/jpeg;base64,"))


# ------------------------------------------------------------------------------------------------ name parsing
class NameParsing(unittest.TestCase):
    def test_folder_styles(self):
        cases = {
            "Ben 10 - Secret of the Omnitrix (2007)": ("Ben 10 - Secret of the Omnitrix", 2007),
            "Ben.10.Secret.of.the.Omnitrix.2007.720p.WEB-DL.AAC2.0.H.264-SA89": ("Ben 10 Secret of the Omnitrix", 2007),
            "1.Night.2.Days.2020.BATCH.S04E01-S04E55.1080p.WEB-DL.H264.AAC-MMR": ("1 Night 2 Days", 2020),
            "19th.Floor.S01.2024.1080p.LINETV.WEB-DL.AAC.H.264-ANDY": ("19th Floor", 0),
            "Blade.Runner.2049.2017.1080p.BluRay.x264": ("Blade Runner 2049", 2017),
            "Spider-Man: No Way Home (2021)": ("Spider-Man: No Way Home", 2021),
            "Ben 10 - Alien Force": ("Ben 10 - Alien Force", 0),
            "#blackAF": ("#blackAF", 0),
        }
        for name, (title, year) in cases.items():
            t, y, _ = tm.clean_release_name(name)
            self.assertEqual((t, y), (title, year), name)

    def test_title_that_ends_with_a_year_is_still_found(self):
        r = ref("Wonder Woman 1984", 2020)
        hits = best(r, ["Wonder Woman 1984", "Wonder Woman (2017)"], "movies")
        self.assertEqual(hits[0]["name"], "Wonder Woman 1984")

    def test_normalization(self):
        self.assertEqual(tm.norm("Spider-Man: No Way Home"), "spider man no way home")
        self.assertEqual(tm.norm("Tom & Jerry"), tm.norm("Tom and Jerry"))
        self.assertEqual(tm.norm("Amélie"), "amelie")
        self.assertEqual(tm.norm("The Office"), "office")
        self.assertEqual(tm.norm("Don't Look Up"), "dont look up")


# ------------------------------------------------------------------------------------------------ matching
class Matching(unittest.TestCase):
    def test_movie_exact_with_year_beats_remake(self):
        names = ["Dune (1984)", "Dune (2021)", "Dune Part Two (2024)", "Dune.Prophecy.S01.1080p.WEB-DL"]
        h = best(ref("Dune", 2021), names, "movies")
        self.assertEqual(h[0]["name"], "Dune (2021)")
        self.assertGreater(h[0]["score"], h[1]["score"] if len(h) > 1 else 0)
        h = best(ref("Dune", 1984), names, "movies")
        self.assertEqual(h[0]["name"], "Dune (1984)")

    def test_tv_show_prefers_exact_over_spinoffs(self):
        names = ["Ben 10", "Ben 10 (2016)", "Ben 10 - Alien Force", "Ben 10 - Omniverse", "Elite Force"]
        h = best(ref("Ben 10: Alien Force", 2008, "tv", alts=["Ben 10 Alien Force"]), names)
        self.assertEqual(h[0]["name"], "Ben 10 - Alien Force")
        self.assertNotIn("Elite Force", [x["name"] for x in h][:2])
        self.assertLess(h[1]["score"], h[0]["score"])             # the parent show is a weaker, separate choice

    def test_punctuation_and_dotted_release_names(self):
        names = ["Spider.Man.No.Way.Home.2021.1080p.BluRay.x264-GRP", "Spider-Man (2002)"]
        h = best(ref("Spider-Man: No Way Home", 2021), names, "movies")
        self.assertEqual(h[0]["name"], names[0])
        self.assertGreaterEqual(h[0]["score"], 95)
        h = best(ref("Tom & Jerry", 2021), ["Tom and Jerry (2021)"], "movies")
        self.assertGreaterEqual(h[0]["score"], 95)

    def test_original_and_alternative_titles_are_used(self):
        r = ref("Parasite", 2019, orig="기생충", alts=["Gisaengchung"])
        h = best(r, ["Gisaengchung (2019)"], "movies")
        self.assertEqual(h[0]["how"], "original / alternative title")
        r = ref("My Mister", 2018, "tv", orig="나의 아저씨", alts=["My Ajusshi"], country=["KR"])
        h = best(r, ["My.Ajusshi.S01.1080p.WEB-DL.AAC2.0.H.264-GRP"], "kdrama")
        self.assertGreaterEqual(h[0]["score"], 90)

    def test_keyword_fallback_stage(self):
        r = ref("The Glorious Resurrection of Hyperborean Dynasty", 2021, "tv")
        kws = tm.keywords(r)
        self.assertEqual(sorted(kws), ["glorious", "hyperborean", "resurrection"])      # rare words only, no "the"/"of"
        # all distinctive words present in any order -> a (weaker) candidate; missing words -> nothing
        self.assertGreaterEqual(tm.keyword_score(r, "Resurrection Hyperborean S01 Glorious", kws), tm.SHOW_MIN)
        self.assertEqual(tm.keyword_score(r, "Hyperborean Dynasty", kws), 0.0)
        # one keyword alone is never enough ("avoid generic single-word searches")
        self.assertEqual(tm.keyword_score(ref("Hyperborean", 2021), "Hyperborean Wars", tm.keywords(ref("Hyperborean", 2021))), 0.0)
        # it never outranks a real title match
        h = best(r, ["The Glorious Resurrection of Hyperborean Dynasty (2021)", "Resurrection Hyperborean Glorious"], "tvs")
        self.assertEqual(h[0]["name"], "The Glorious Resurrection of Hyperborean Dynasty (2021)")

    def test_generic_single_word_titles_do_not_match_everything(self):
        r = ref("Love", 2015)
        h = best(r, ["Love Is Blind", "Love Actually (2003)", "Lovecraft Country", "Love (2015)"], "movies")
        self.assertEqual([x["name"] for x in h], ["Love (2015)"])
        self.assertEqual(tm.keywords(ref("The Last Day", 2000)), [])            # nothing distinctive -> no keyword search

    def test_empty_and_unrelated_results(self):
        self.assertEqual(best(ref("Completely Unknown Title Xyz", 2024), ["Ben 10", "Dune (2021)", "#blackAF"]), [])
        self.assertEqual(best(ref("Anything", 2020), []), [])
        self.assertEqual(best(ref("", 0), ["Ben 10"]), [])

    def test_duplicate_urls_are_merged_and_sorted(self):
        a = {"name": "X", "category": "tvs", "score": 80, "url": "u"}
        b = {"name": "X", "category": "tvs", "score": 95, "url": "u"}
        c = {"name": "Y", "category": "movies", "score": 90, "url": "v"}
        m = tm.merge_hits([a, b, c])
        self.assertEqual([(h["name"], h["score"]) for h in m], [("X", 95), ("Y", 90)])

    def test_directory_priority_uses_type_but_keeps_every_directory(self):
        self.assertEqual(tm.directory_priority(ref("Dune", 2021))[0], "movies")
        self.assertEqual(tm.directory_priority(ref("Ben 10", 2005, "tv"))[0], "tvs")
        kr = tm.directory_priority(ref("Squid Game", 2021, "tv", country=["KR"], lang="ko"))
        self.assertEqual(kr[:2], ["kdrama", "tvs"])
        jp = tm.directory_priority(ref("Shoplifters", 2018, "movie", country=["JP"], lang="ja"))
        self.assertEqual(jp[:2], ["movies", "asiandrama"])
        for r in (ref("Dune", 2021), kr and ref("x", 1, "tv", country=["KR"])):
            self.assertEqual(sorted(tm.directory_priority(r)), sorted(["tvs", "kdrama", "asiandrama", "movies", "misc"]))
        self.assertEqual(tm.directory_priority(ref("Dune", 2021), ["kdrama"]), ["kdrama"])

    def test_probe_names_are_few_and_shaped_like_the_site(self):
        p = tm.probe_names(ref("Dune", 2021))
        self.assertLessEqual(len(p), 3)
        self.assertEqual(p[0], "Dune (2021)")                       # movies/ folders are "Title (Year)"
        self.assertIn("Ben 10", tm.probe_names(ref("Ben 10", 2005, "tv")))

    def test_real_cached_lists_if_present(self):
        f = ROOT / "index_cache" / "a.111477.xyz_tvs.json"
        if not f.exists():
            self.skipTest("no cached list")
        names = json.loads(f.read_text(encoding="utf-8"))["names"]
        t0 = time.time()
        h = best(ref("Ben 10: Alien Force", 2008, "tv"), names)
        self.assertEqual(h[0]["name"], "Ben 10 - Alien Force")
        self.assertLess(time.time() - t0, 3)                       # ~10 000 names are ranked in well under a second or two


# ------------------------------------------------------------------------------------------------ site lookup
class FakeEntry:
    def __init__(self, name, is_dir=False):
        self.name, self.is_dir = name, is_dir


class FakeSite:
    """list_dir answers from a dict {url: [entries]}; counts every request."""

    def __init__(self, folders=None, categories=None, error=None):
        self.folders, self.categories, self.error = folders or {}, categories or {}, error
        self.requests = []

    def list_dir(self, url):
        self.requests.append(url)
        if self.error:
            raise self.error() if callable(self.error) else self.error
        if url in self.folders:
            return self.folders[url]
        for cat, names in self.categories.items():
            if url.rstrip("/").endswith("/" + cat):
                return [FakeEntry(n, True) for n in names]
        return None


class SiteLookup(unittest.TestCase):
    def setUp(self):
        self.cache = Path(tempfile.mkdtemp())
        self.p = mock.patch.object(index_dl, "CACHE_DIR", self.cache)
        self.p.start()
        self.say = lambda *_: None

    def tearDown(self):
        self.p.stop()

    def save(self, cat, names, age=0):
        (self.cache / f"a.111477.xyz_{cat}.json").write_text(
            json.dumps({"time": time.time() - age, "names": names}), encoding="utf-8")

    def test_saved_lists_cost_zero_requests(self):
        for cat in ("tvs", "kdrama", "asiandrama", "movies", "misc"):
            self.save(cat, [])
        self.save("tvs", ["Ben 10", "Ben 10 - Alien Force"])
        site = FakeSite()
        r = index_dl.match_tmdb(site, ref("Ben 10: Alien Force", 2008, "tv"), say=self.say)
        self.assertEqual(site.requests, [])
        self.assertEqual(r["hits"][0]["name"], "Ben 10 - Alien Force")
        self.assertEqual(r["hits"][0]["url"], "https://a.111477.xyz/tvs/Ben%2010%20-%20Alien%20Force/")
        self.assertEqual(r["skipped"], [])
        self.assertEqual(r["searched"][0], "tvs")

    def test_exact_probe_hit_skips_big_downloads_unless_deep(self):
        url = "https://a.111477.xyz/movies/Dune%20%282021%29/"
        site = FakeSite(folders={url: [FakeEntry("Dune.2021.1080p.mkv")]})
        r = index_dl.match_tmdb(site, ref("Dune", 2021), say=self.say)
        self.assertEqual([h["name"] for h in r["hits"]], ["Dune (2021)"])
        self.assertEqual(r["hits"][0]["how"], "exact folder name")
        self.assertEqual(r["hits"][0]["files"], 1)
        self.assertEqual(r["searched"], ["movies"])
        self.assertEqual(r["skipped"], ["misc", "tvs", "kdrama", "asiandrama"])
        self.assertFalse(any(u.endswith("/tvs/") or u.endswith("/misc/") for u in site.requests))   # nothing was downloaded
        site2 = FakeSite(folders={url: [FakeEntry("x.mkv")]},
                         categories={"movies": ["Dune (2021)", "Dune (1984)"], "misc": [], "tvs": ["Dune Prophecy"], "kdrama": [], "asiandrama": []})
        r2 = index_dl.match_tmdb(site2, ref("Dune", 2021), deep=True, say=self.say)
        self.assertEqual(r2["skipped"], [])
        self.assertEqual(r2["hits"][0]["name"], "Dune (2021)")
        self.assertIn("Dune (1984)", [h["name"] for h in r2["hits"]])

    def test_category_narrows_the_search(self):
        site = FakeSite(categories={"kdrama": ["Squid.Game.S01.1080p.NF.WEB-DL"]})
        r = index_dl.match_tmdb(site, ref("Squid Game", 2021, "tv", country=["KR"]), category="kdrama", say=self.say)
        self.assertEqual(r["searched"], ["kdrama"])
        self.assertTrue(all("/kdrama/" in u for u in site.requests))
        self.assertEqual(r["hits"][0]["category"], "kdrama")

    def test_list_is_downloaded_once_then_reused(self):
        site = FakeSite(categories={"tvs": ["Ben 10 - Alien Force"]})
        r = ref("Ben 10: Alien Force", 2008, "tv")
        index_dl.match_tmdb(site, r, category="tvs", say=self.say)
        n = len(site.requests)
        index_dl.match_tmdb(site, r, category="tvs", say=self.say)
        self.assertEqual(len(site.requests), n)                    # second search: saved list, zero requests

    def test_expired_list_is_refreshed(self):
        self.save("tvs", ["Old"], age=index_dl.CACHE_TTL + 5)
        site = FakeSite(categories={"tvs": ["Ben 10 - Alien Force"]})
        r = index_dl.match_tmdb(site, ref("Ben 10: Alien Force", 2008, "tv"), category="tvs", say=self.say)
        self.assertEqual(r["hits"][0]["name"], "Ben 10 - Alien Force")

    def test_empty_when_nothing_matches(self):
        site = FakeSite(categories={"tvs": ["Something Else"]})
        r = index_dl.match_tmdb(site, ref("Ben 10: Alien Force", 2008, "tv"), category="tvs", say=self.say)
        self.assertEqual(r["hits"], [])

    def test_a_ban_is_never_retried(self):
        site = FakeSite(error=index_dl.RateLimited("banned"))
        with mock.patch("time.sleep") as sl:
            with self.assertRaises(index_dl.RateLimited):
                index_dl.match_tmdb(site, ref("Dune", 2021), category="movies", say=self.say)
        self.assertEqual(len(site.requests), 1)
        sl.assert_not_called()

    def test_transient_errors_are_retried_with_growing_pauses(self):
        calls = []

        def flaky():
            calls.append(1)
            if len(calls) < 3:
                raise index_dl.SiteError("timeout")
            return "ok"
        slept = []
        self.assertEqual(index_dl.with_backoff(flaky, sleep=slept.append), "ok")
        self.assertEqual(slept, [2.0, 4.0])
        calls.clear()
        with self.assertRaises(index_dl.SiteError):
            index_dl.with_backoff(lambda: (_ for _ in ()).throw(index_dl.SiteError("down")), tries=2, sleep=lambda s: None)

    def test_cli_accepts_the_new_mode(self):
        a = index_dl.build_parser().parse_args(["--tmdb-match", "ref.json", "--category", "movies", "--deep", "--json-out", "o.json"])
        self.assertEqual((a.tmdb_match, a.category, a.deep), ("ref.json", "movies", True))
        with self.assertRaises(SystemExit):                        # still exactly one mode at a time
            index_dl.build_parser().parse_args(["--tmdb-match", "r.json", "--find", "x"])


# ------------------------------------------------------------------------------------------------ whole workflow
def wait(api, cond, t=30):
    end = time.time() + t
    while time.time() < end:
        p = api.poll()
        if cond(p):
            return p
        time.sleep(0.15)
    raise AssertionError("timeout")


class FullWorkflow(unittest.TestCase):
    """TMDB search -> pick a card -> candidates on 111477 -> pick one -> the EXISTING list/versions/download path."""

    def setUp(self):
        tmp, self.set_scenario = isolate_api_test(self, ab, "ok")
        self.api = ab.Api()
        self.dir = str(tmp / "downloads"); os.makedirs(self.dir)
        tc._cache.clear()
        self.cards = {"results": [{"id": 5, "media_type": "tv", "name": "Ben 10: Alien Force", "original_name": "Ben 10: Alien Force",
                                   "first_air_date": "2008-04-18", "overview": "Ben is back.", "poster_path": "/a.jpg"},
                                  {"id": 9, "media_type": "movie", "title": "Ben 10: Secret of the Omnitrix", "release_date": "2007-08-10"}]}
        self.detail = {"id": 5, "name": "Ben 10: Alien Force", "original_name": "Ben 10: Alien Force", "first_air_date": "2008-04-18",
                       "origin_country": ["US"], "alternative_titles": {"results": []}}

    def tearDown(self):
        self.api.shutdown()

    def fake_get(self, url, **kw):
        if "/search/multi" in url:
            return Resp(200, self.cards)
        if "/tv/5" in url:
            return Resp(200, self.detail)
        return Resp(404, {})

    def test_complete_flow_reaches_the_existing_downloader(self):
        with mock.patch.dict(os.environ, {"TMDB_TOKEN": "t"}), mock.patch("requests.get", side_effect=self.fake_get):
            s = self.api.tmdb_search("ben 10")
            self.assertTrue(s["ok"], s)
            self.assertEqual([c["media_type"] for c in s["results"]], ["tv", "movie"])
            self.assertEqual(s["results"][0]["year"], 2008)
            r = self.api.tmdb_pick("tv", 5, "auto")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["ref"]["title"], "Ben 10: Alien Force")
        res = wait(self.api, lambda p: p["helper"]["done"])["helper"]["result"]
        self.assertEqual(res["kind"], "match")
        c = res["candidates"]
        self.assertEqual([x["name"] for x in c], ["Ben 10 - Alien Force", "Ben 10"])
        self.assertEqual((c[0]["category_label"], c[0]["kind"], c[0]["score"]), ("TV series", "Folder", 100.0))
        self.assertEqual(res["skipped_labels"], ["Movie"])           # offered, not silently searched
        # the user picks one -> its URL goes to the unchanged list/versions/download path
        self.api.idx_load(c[0]["url"])
        lst = wait(self.api, lambda p: p["helper"]["done"] and p["helper"]["result"]["kind"] == "list")["helper"]["result"]
        self.assertEqual([x["label"] for x in lst["seasons"]], ["Season 1", "Season 2"])
        v = self.api.idx_versions(1)
        vid = v["versions"][0]["id"]
        keys = [e["key"] for e in self.api.idx_episodes(vid)["episodes"] if e["available"]][:2]
        st = self.api.idx_start(dict(version_id=vid, keys=keys, dir=self.dir, naming=ab.NAMING["clean"], layout="flat"))
        self.assertTrue(st["ok"], st)
        p = wait(self.api, lambda p: p["job"]["status"] != "running")
        self.assertEqual(p["job"]["counts"]["completed"], 2)

    def test_deep_search_flag_reaches_the_engine(self):
        with mock.patch.dict(os.environ, {"TMDB_TOKEN": "t"}), mock.patch("requests.get", side_effect=self.fake_get):
            self.assertTrue(self.api.tmdb_pick("tv", 5, "auto", True)["ok"])
        res = wait(self.api, lambda p: p["helper"]["done"])["helper"]["result"]
        self.assertEqual(res["skipped_labels"], [])

    def test_no_candidates_is_reported_not_guessed(self):
        self.set_scenario("none")
        with mock.patch.dict(os.environ, {"TMDB_TOKEN": "t"}), mock.patch("requests.get", side_effect=self.fake_get):
            self.assertTrue(self.api.tmdb_pick("tv", 5)["ok"])
        res = wait(self.api, lambda p: p["helper"]["done"])["helper"]["result"]
        self.assertEqual(res["candidates"], [])

    def test_tmdb_errors_reach_the_ui_as_messages(self):
        with mock.patch.dict(os.environ, {"TMDB_TOKEN": "t"}), mock.patch("requests.get", return_value=Resp(401, {})):
            r = self.api.tmdb_search("ben 10")
            self.assertEqual((r["ok"], r["code"]), (False, "auth"))
            self.assertFalse(self.api.tmdb_pick("tv", 5)["ok"])
        self.assertEqual(self.api.tmdb_search("b")["field"], "query")
        self.assertFalse(self.api.tmdb_image("https://evil.example/x.jpg")["ok"])

    def test_old_folder_name_search_and_pasted_links_still_work(self):
        self.assertTrue(self.api.idx_find("ben 10", "auto")["ok"])
        r = wait(self.api, lambda p: p["helper"]["done"])["helper"]["result"]
        self.assertEqual((r["kind"], len(r["candidates"])), ("find", 3))
        self.assertTrue(self.api.idx_find("https://a.111477.xyz/tvs/Ben%2010/", "auto")["ok"])
        r = wait(self.api, lambda p: p["helper"]["done"] and p["helper"]["result"]["kind"] == "list")["helper"]["result"]
        self.assertEqual(r["show"], "Ben 10")


if __name__ == "__main__":
    unittest.main()
