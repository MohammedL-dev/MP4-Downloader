"""Regression: no WitAnime search may hang, and a normal page must never be mistaken for a robot check.

Root cause: looks_like_challenge() treated "challenge-platform" as a robot-check marker on any page under 60 000
characters. Cloudflare's JavaScript Detections injects that script into ordinary pages, so small result pages (few
matches) went to a hidden browser that could never pass; large pages (short prefixes) did not. These tests pin the fix.
"""
import time
import unittest
from unittest.mock import patch

import wit_search

JSD = '<script>(function(){var s=document.createElement("script");s.src="/cdn-cgi/challenge-platform/scripts/jsd/main.js";})()</script>'
CARD = ('<div data-preview-card><a href="https://witanime.site/anime/{slug}"><h3>{title}</h3></a></div>')

# Queries of the kinds reported as failing (spelling variants, punctuation, subtitles, Arabic). The exact failing
# keywords of the reporter are not known to this suite; add them here when available.
KEYWORDS = ["Kimi no Na wa", "Re:Zero", "Fate/Grand Order", "Ore dake Level Up na Ken",
            "Ore dake Level Up na Ken Season 2 -Arise from the Shadow-", "حرب العمالقة", "Dr. Stone", "Sousou no Frieren"]


def small_results_page(n=2):
    cards = "".join(CARD.format(slug=f"show-{i}", title=f"Show {i}") for i in range(n))
    return f"<html><head>{JSD}</head><body>{cards}</body></html>"


class FakeResponse:
    def __init__(self, status, text, headers=None):
        self.status_code, self.content, self.headers = status, text.encode("utf-8"), headers or {}


class ChallengeDetection(unittest.TestCase):
    def test_injected_cloudflare_script_on_a_normal_page_is_not_a_challenge(self):
        self.assertFalse(wit_search.looks_like_challenge(small_results_page()))

    def test_marker_alone_without_a_challenge_message_is_not_a_challenge(self):
        self.assertFalse(wit_search.looks_like_challenge(f"<html>{JSD}<body>hello</body></html>"))

    def test_real_challenge_pages_are_still_detected(self):
        self.assertTrue(wit_search.looks_like_challenge("<html><title>Just a moment...</title></html>"))
        self.assertTrue(wit_search.looks_like_challenge("<html>cf-browser-verification</html>"))

    def test_cf_mitigated_header_is_a_challenge(self):
        self.assertTrue(wit_search.looks_like_challenge("<html></html>", {"cf-mitigated": "challenge"}))
        self.assertTrue(wit_search.looks_like_challenge("<html></html>", {"CF-Mitigated": "Challenge"}))

    def test_site_content_always_beats_a_marker(self):
        page = small_results_page() + "<title>Just a moment</title>"
        self.assertFalse(wit_search.looks_like_challenge(page))


class SmallPagesNeverOpenABrowser(unittest.TestCase):
    def setUp(self):
        if hasattr(wit_search, "_search_cache"):
            wit_search._search_cache.clear()

    def test_every_reported_style_of_keyword_returns_results_without_the_browser(self):
        for q in KEYWORDS:
            with self.subTest(q=q):
                with patch("wit_search.requests.get", return_value=FakeResponse(200, small_results_page())), \
                     patch("wit_search._fetch_with_browser", side_effect=AssertionError("browser must not open")):
                    result = wit_search.search(q)
                self.assertEqual(len(result["results"]), 2)

    def test_query_with_invisible_direction_marks_is_cleaned(self):
        self.assertEqual(wit_search.clean_query("Kimi\u200f no\u200e  Na\u2066 wa\u2069"), "Kimi no Na wa")
        self.assertEqual(wit_search.clean_query("Re\u2019Zero"), "Re'Zero")


class HardDeadline(unittest.TestCase):
    def test_a_server_that_never_answers_is_abandoned_at_the_deadline(self):
        def never(*a, **k):
            time.sleep(5)

        started = time.time()
        with patch("wit_search.requests.get", side_effect=never):
            with self.assertRaises(wit_search.SiteError) as ctx:
                wit_search.fetch_html("https://witanime.site/search?q=x", _deadline=time.time() + 0.4)
        self.assertEqual(ctx.exception.code, "timeout")
        self.assertLess(time.time() - started, 2.0)

    def test_a_stuck_browser_fallback_is_abandoned_at_the_deadline(self):
        def stuck(url, _deadline=None):
            time.sleep(5)

        started = time.time()
        with patch("wit_search.requests.get", return_value=FakeResponse(503, "<html>just a moment</html>")), \
             patch("wit_search._fetch_with_browser", side_effect=stuck):
            with self.assertRaises(wit_search.SiteError) as ctx:
                wit_search.fetch_html("https://witanime.site/search?q=x", _deadline=time.time() + 0.4)
        self.assertEqual(ctx.exception.code, "timeout")
        self.assertLess(time.time() - started, 2.0)

    def test_load_anime_accepts_a_deadline(self):
        with patch("wit_search.fetch_html", side_effect=wit_search.SiteError("x", "timeout")) as fetch:
            with self.assertRaises(wit_search.SiteError):
                wit_search.load_anime("anime", "some-show", _deadline=time.time() + 1)
        self.assertIn("_deadline", fetch.call_args.kwargs)

    def test_one_retry_for_a_dropped_connection(self):
        import requests
        calls = []

        def flaky(*a, **k):
            calls.append(1)
            if len(calls) == 1:
                raise requests.exceptions.ConnectionError("reset")
            return FakeResponse(200, small_results_page(1))

        with patch("wit_search.requests.get", side_effect=flaky), patch("wit_search.time.sleep"):
            text = wit_search.fetch_html("https://witanime.site/search?q=ok", _deadline=time.time() + 20)
        self.assertEqual(len(calls), 2)
        self.assertIn("data-preview-card", text)


if __name__ == "__main__":
    unittest.main()
