"""A WitAnime search with no match must answer at once, and a stuck search must give up on its own."""
import time
import unittest
from unittest.mock import patch

import wit_search

NO_MATCH = "<html><body>عذرًا، لم يتم العثور على محتوى</body></html>"


class FakeResponse:
    def __init__(self, status, text):
        self.status_code, self.content, self.headers = status, text.encode("utf-8"), {}


class NoMatchSearch(unittest.TestCase):
    def setUp(self):
        wit_search._search_cache.clear() if hasattr(wit_search, "_search_cache") else None

    def test_no_match_page_with_error_status_is_answered_without_a_browser(self):
        for status in (200, 403, 404, 503):
            with patch("wit_search.requests.get", return_value=FakeResponse(status, NO_MATCH)), \
                 patch("wit_search._fetch_with_browser", side_effect=AssertionError("browser must not open")):
                started = time.time()
                result = wit_search.search("zzzz-no-such-anime-%d" % status)
            self.assertTrue(result["zero_confirmed"], status)
            self.assertEqual(result["results"], [])
            self.assertLess(time.time() - started, 2)

    def test_robot_check_gives_up_at_the_deadline(self):
        challenge = "<html>just a moment cf-chl</html>"
        calls = []

        def slow_browser(url, _deadline=None):
            calls.append(_deadline)
            raise wit_search.SiteError("The search took too long and was stopped.", "timeout")

        with patch("wit_search.requests.get", return_value=FakeResponse(503, challenge)), \
             patch("wit_search._fetch_with_browser", side_effect=slow_browser):
            with self.assertRaises(wit_search.SiteError):
                wit_search.search("blocked query")
        self.assertTrue(calls and calls[0] is not None and calls[0] > time.time())


if __name__ == "__main__":
    unittest.main()
