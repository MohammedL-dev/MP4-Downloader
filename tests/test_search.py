"""Tests for the WitAnime search + anime page flow (wit_search.py and the two Api methods).
The fixtures in tests/fixtures are trimmed copies of the real pages
  https://witanime.site/search?q=solo   and   https://witanime.site/anime/ore-dake-level-up-na-ken-season-2-arise-from-the-shadow
"""
import os, sys, tempfile, unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
FIX = ROOT / "tests" / "fixtures"
FAKE = str(ROOT / "tests" / "fake_engine.py")
os.environ.setdefault("WITDL_SETTINGS", str(Path(tempfile.mkdtemp()) / "settings.json"))
os.environ.setdefault("WITDL_ENGINE_WIT", FAKE)
os.environ.setdefault("WITDL_ENGINE_IDX", FAKE)
import requests  # noqa: E402
import app_backend as ab  # noqa: E402
import cooldown
import wit_search as ws  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))
from isolation import isolate_api_test  # noqa: E402

SEARCH = (FIX / "search_solo.html").read_text(encoding="utf-8")
ANIME = (FIX / "anime_page.html").read_text(encoding="utf-8")
SLUG = "ore-dake-level-up-na-ken-season-2-arise-from-the-shadow"


class FakeResp:
    def __init__(self, text="", status=200):
        self.content, self.status_code = text.encode("utf-8"), status


class ParseSearch(unittest.TestCase):
    def test_cards(self):
        r = ws.parse_search(SEARCH)
        self.assertEqual(r["total"], 5)
        self.assertEqual(len(r["results"]), 5)
        first = r["results"][0]
        self.assertEqual((first["kind"], first["slug"], first["type"], first["year"], first["rating"]),
                         ("anime", SLUG, "TV", "2025", "8.9"))
        self.assertEqual(first["title"], "Ore dake Level Up na Ken Season 2 -Arise from the Shadow-")
        self.assertEqual(first["url"], "https://witanime.site/anime/" + SLUG)

    def test_movie_result_keeps_its_kind(self):
        movie = [x for x in ws.parse_search(SEARCH)["results"] if x["kind"] == "movie"]
        self.assertEqual(len(movie), 1)
        self.assertEqual(movie[0]["type"], "Movie")
        self.assertTrue(movie[0]["url"].startswith("https://witanime.site/movie/"))

    def test_local_image_paths_are_not_used(self):          # the saved copies point at local files
        self.assertTrue(all(x["poster"] == "" for x in ws.parse_search(SEARCH)["results"]))

    def test_image_urls(self):
        html = '<div data-preview-card><a href="https://witanime.site/anime/x"><img src="/p/x.jpg" alt="X"><h3>X</h3></a><div data-preview-slot>'
        self.assertEqual(ws.parse_search(html)["results"][0]["poster"], "https://witanime.site/p/x.jpg")
        html = html.replace("/p/x.jpg", "https://cdn.example/x.jpg")
        self.assertEqual(ws.parse_search(html)["results"][0]["poster"], "https://cdn.example/x.jpg")

    def test_zero_results(self):
        self.assertEqual(ws.parse_search("<h1>نتائج البحث عن zzz</h1> عدد النتائج: 0")["results"], [])

    def test_duplicates_and_bad_slugs_are_dropped(self):
        card = '<div data-preview-card><a href="https://witanime.site/anime/%s"><h3>T</h3></a><div data-preview-slot>'
        self.assertEqual(len(ws.parse_search(card % "a" + card % "a" + card % "b")["results"]), 2)
        self.assertEqual(ws.parse_search(card % "..%2F")["results"], [])


class ParseAnime(unittest.TestCase):
    def test_details_and_episodes(self):
        a = ws.parse_anime(ANIME, SLUG)
        self.assertEqual(a["title"], "Ore dake Level Up na Ken Season 2 -Arise from the Shadow-")
        self.assertEqual(a["alt_title"], "Solo Leveling Season 2 -Arise from the Shadow-")
        self.assertEqual(a["episodes"], list(range(1, 14)))
        self.assertEqual((a["first"], a["last"], a["count"], a["declared"]), (1, 13, 13, 13))
        self.assertEqual(a["watch_url"], f"https://witanime.site/watch/{SLUG}/1")
        self.assertEqual((a["type"], a["rating"], a["genres"]), ("TV", "8.90", ["أكشن", "مغامرة", "خيال"]))
        self.assertEqual(a["info"]["studio"], "A-1 Pictures")

    def test_watch_url_matches_what_the_downloader_accepts(self):
        from witanime_gui import URL_RE
        m = URL_RE.search(ws.parse_anime(ANIME, SLUG)["watch_url"])
        self.assertEqual((m.group(1), m.group(2)), (SLUG, "1"))

    def test_episodes_may_not_start_at_one(self):
        html = '<h1>X</h1><a href="https://witanime.site/watch/x/0">a</a><a href="https://witanime.site/watch/x/5">b</a>'
        a = ws.parse_anime(html, "x")
        self.assertEqual((a["first"], a["last"], a["watch_url"]), (0, 5, "https://witanime.site/watch/x/0"))

    def test_links_of_other_titles_are_ignored(self):
        html = ('<h1>X</h1><a href="/watch/other/9">o</a><a href="https://witanime.site/watch/x/1">a</a>'
                '<a href="https://witanime.site/watch/other/10">o</a>')
        self.assertEqual(ws.parse_anime(html, "x")["episodes"], [1])

    def test_no_episodes(self):
        with self.assertRaises(ws.SiteError) as cm:
            ws.parse_anime("<h1>X</h1><p>soon</p>", "x")
        self.assertEqual(cm.exception.code, "no_episodes")


class Fetch(unittest.TestCase):
    def setUp(self):
        cooldown.clear_cooldown("witanime.site")

    def tearDown(self):
        cooldown.clear_cooldown("witanime.site")

    def run_get(self, resp=None, exc=None):
        cooldown.clear_cooldown("witanime.site")
        with mock.patch.object(ws.requests, "get", side_effect=exc, return_value=resp):
            return ws.fetch_html("https://witanime.site/x")

    def code(self, **kw):
        with self.assertRaises(ws.SiteError) as cm:
            self.run_get(**kw)
        return cm.exception.code

    def test_ok(self):
        self.assertEqual(self.run_get(FakeResp("hello")), "hello")

    def test_errors_are_friendly(self):
        self.assertEqual(self.code(exc=requests.exceptions.ConnectionError()), "offline")
        self.assertEqual(self.code(exc=requests.exceptions.Timeout()), "timeout")
        self.assertEqual(self.code(resp=FakeResp("", 404)), "notfound")
        self.assertEqual(self.code(resp=FakeResp("", 429)), "ratelimit")
        self.assertEqual(self.code(resp=FakeResp("", 500)), "http")

    def test_robot_check_uses_the_browser_fallback(self):
        with mock.patch.object(ws, "_fetch_with_browser", return_value="real page") as fb:
            self.assertEqual(self.run_get(FakeResp("<title>Just a moment...</title>", 403)), "real page")
            fb.assert_called_once()


class SearchFunctions(unittest.TestCase):
    def test_query_is_url_encoded(self):
        self.assertEqual(ws.search_url("solo leveling & more"), "https://witanime.site/search?q=solo%20leveling%20%26%20more")

    def test_empty_and_long_queries(self):
        for q in ("", "   ", "x" * 101):
            with self.assertRaises(ws.SiteError):
                ws.search(q)

    def test_unexpected_page_is_reported(self):
        with mock.patch.object(ws, "fetch_html", return_value="<html><body>Maintenance</body></html>"):
            with self.assertRaises(ws.SiteError) as cm:
                ws.search("solo")
        self.assertEqual(cm.exception.code, "layout")

    def test_complete_zero_results_fixture(self):
        zero_fixture = (FIX / "search_zero_results.html").read_text(encoding="utf-8")
        with mock.patch.object(ws, "fetch_html", return_value=zero_fixture):
            r = ws.search("nonexistent anime xyz")
        self.assertEqual(r["total"], 0)
        self.assertEqual(r["results"], [])
        self.assertTrue(r.get("zero_confirmed"))

    def test_invalid_slug_or_kind_never_reaches_the_network(self):
        with mock.patch.object(ws, "fetch_html") as f:
            for kind, slug in (("anime", "../etc"), ("anime", ""), ("watch", "x"), ("anime", "a/b"), ("anime", "a b")):
                with self.assertRaises(ws.SiteError):
                    ws.load_anime(kind, slug)
            f.assert_not_called()


class ApiFlow(unittest.TestCase):
    def setUp(self):
        cooldown.clear_cooldown('witanime.site')
        tmp, self.set_scenario = isolate_api_test(self, ab, "ok")
        self.api = ab.Api()
        self.dir = str(tmp / "downloads"); os.makedirs(self.dir)

    def tearDown(self):
        self.api.shutdown()

    def test_search_then_open_then_download(self):
        pages = {"/search": SEARCH, "/anime/" + SLUG: ANIME}
        with mock.patch.object(ws, "fetch_html", side_effect=lambda u, **k: next(v for p, v in pages.items() if p in u)):
            r = self.api.wit_search("  solo   leveling ")
            self.assertTrue(r["ok"])
            self.assertEqual((r["query"], len(r["results"])), ("solo leveling", 5))
            self.assertEqual(self.api.settings.snapshot()["wit_query"], "solo leveling")
            c = r["results"][0]
            o = self.api.wit_open(c["kind"], c["slug"])
        self.assertTrue(o["ok"])
        a = o["anime"]
        # the chosen anime feeds the EXISTING download path unchanged
        s = self.api.wit_start(dict(url=a["watch_url"], mode="onward", quality="FHD", servers={"mediafire": True},
                                    priority=ab.DEFAULT_PRIORITY, dir=self.dir, title=a["title"]))
        self.assertTrue(s["ok"], s)
        self.assertEqual(self.api.job.title, a["title"])
        self.api.stop()

    def test_title_falls_back_to_the_slug(self):
        s = self.api.wit_start(dict(url="https://witanime.site/watch/some-show/1", mode="onward", quality="FHD",
                                    servers={"mediafire": True}, priority=ab.DEFAULT_PRIORITY, dir=self.dir))
        self.assertTrue(s["ok"], s)
        self.assertEqual(self.api.job.title, "Some Show")
        self.api.stop()

    def test_empty_query(self):
        r = self.api.wit_search("   ")
        self.assertFalse(r["ok"]); self.assertEqual(r["field"], "query")

    def test_site_errors_become_messages_not_exceptions(self):
        with mock.patch.object(ws, "fetch_html", side_effect=ws.SiteError("Could not reach WitAnime.", "offline")):
            r = self.api.wit_search("solo")
            self.assertEqual((r["ok"], r["code"]), (False, "offline"))
            self.assertFalse(self.api.wit_open("anime", SLUG)["ok"])

    def test_no_results_is_ok_and_empty(self):
        with mock.patch.object(ws, "fetch_html", return_value="<h1>نتائج البحث عن zzz</h1> عدد النتائج: 0"):
            r = self.api.wit_search("zzz")
        self.assertTrue(r["ok"]); self.assertEqual(r["results"], [])

    def test_bad_input_never_raises(self):
        self.assertFalse(self.api.wit_open("anime", "../../x")["ok"])
        self.assertFalse(self.api.wit_open(None, None)["ok"])


if __name__ == "__main__":
    unittest.main()
