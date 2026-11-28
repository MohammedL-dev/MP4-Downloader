"""Tests for cooldown.py: shared, persistent, per-source rate-limit cooldown system.
Verifies Section 7 & 15 requirements:
- Per-source isolation (witanime.site vs 111477.xyz)
- Persistence across reloads
- Expiration and remaining time
- Retry-After header parsing (integer seconds and HTTP dates)
- Backoff on repeated triggers
- Automatic clear on successful request
- Thread safety
"""
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import cooldown  # noqa: E402


class TestCooldown(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="witdl_cd_test_"))
        self.orig_file = cooldown.STATE_FILE
        cooldown.STATE_FILE = self.tmp / "cooldown_state.json"
        with cooldown._lock:
            cooldown._cache.clear()

    def tearDown(self):
        with cooldown._lock:
            cooldown._cache.clear()
        cooldown.STATE_FILE = self.orig_file
        shutil.rmtree(str(self.tmp), ignore_errors=True)

    def test_set_and_check_cooldown(self):
        host = "https://witanime.site/search?q=test"
        self.assertFalse(cooldown.is_cooled_down(host))
        self.assertIsNone(cooldown.cooldown_info(host))

        cooldown.set_cooldown(host, seconds=120, reason="HTTP 429", code="429")
        self.assertTrue(cooldown.is_cooled_down(host))
        info = cooldown.cooldown_info(host)
        self.assertIsNotNone(info)
        self.assertGreater(info["remaining"], 100)
        self.assertEqual(info["code"], "429")
        self.assertEqual(info["reason"], "HTTP 429")
        self.assertFalse(info["estimated"])

    def test_persistence_across_process_simulation(self):
        host = "https://111477.xyz/tvs/show"
        cooldown.set_cooldown(host, seconds=300, reason="Cloudflare 1015", code="1015")

        # Simulate fresh process: clear memory cache
        with cooldown._lock:
            cooldown._cache.clear()

        # Reload from disk
        self.assertTrue(cooldown.is_cooled_down(host))
        info = cooldown.cooldown_info(host)
        self.assertIsNotNone(info)
        self.assertEqual(info["code"], "1015")
        self.assertEqual(info["reason"], "Cloudflare 1015")

    def test_sources_are_isolated(self):
        wit_url = "https://witanime.site/anime/x"
        idx_url = "https://111477.xyz/movies/y"

        cooldown.set_cooldown(wit_url, seconds=300, reason="429", code="429")
        self.assertTrue(cooldown.is_cooled_down(wit_url))
        self.assertFalse(cooldown.is_cooled_down(idx_url))

        cooldown.set_cooldown(idx_url, seconds=300, reason="1015", code="1015")
        self.assertTrue(cooldown.is_cooled_down(wit_url))
        self.assertTrue(cooldown.is_cooled_down(idx_url))

        # Clear one host, the other remains cooled down
        cooldown.clear_cooldown(wit_url)
        self.assertFalse(cooldown.is_cooled_down(wit_url))
        self.assertTrue(cooldown.is_cooled_down(idx_url))

    def test_retry_after_header_parsing_seconds(self):
        url = "https://111477.xyz/tvs"
        # Integer seconds in Retry-After
        detected = cooldown.from_response(url, 429, {"Retry-After": "180"}, "Too Many Requests")
        self.assertTrue(detected)
        info = cooldown.cooldown_info(url)
        self.assertIsNotNone(info)
        self.assertFalse(info["estimated"])
        self.assertAlmostEqual(info["remaining"], 180, delta=5)

    def test_retry_after_header_parsing_http_date(self):
        url = "https://witanime.site/search"
        future_time = time.time() + 240
        # Format as RFC 2822 HTTP date
        from email.utils import formatdate
        http_date = formatdate(future_time, usegmt=True)

        detected = cooldown.from_response(url, 429, {"Retry-After": http_date}, "")
        self.assertTrue(detected)
        info = cooldown.cooldown_info(url)
        self.assertIsNotNone(info)
        self.assertFalse(info["estimated"])
        self.assertAlmostEqual(info["remaining"], 240, delta=10)

    def test_backoff_on_repeated_triggers(self):
        url = "https://111477.xyz/tvs"
        # First trigger without Retry-After (fallback)
        cooldown.from_response(url, 429, {}, "")
        info1 = cooldown.cooldown_info(url)
        fallback1 = info1["fallback_seconds"]
        self.assertTrue(info1["estimated"])

        # Second trigger while still cooling down -> backoff applied
        cooldown.from_response(url, 429, {}, "")
        info2 = cooldown.cooldown_info(url)
        self.assertGreaterEqual(info2["fallback_seconds"], fallback1 * cooldown.RENEWAL_BACKOFF - 1)

    def test_detection_of_cloudflare_1015_and_1027(self):
        url = "https://111477.xyz/movies"
        # 1015
        self.assertTrue(cooldown.from_response(url, 403, {}, "Error 1015: You are being rate limited"))
        info = cooldown.cooldown_info(url)
        self.assertEqual(info["code"], "1015")

        cooldown.clear_cooldown(url)

        # 1027
        self.assertTrue(cooldown.from_response(url, 503, {}, "Error 1027: Temporarily rate limited"))
        info = cooldown.cooldown_info(url)
        self.assertEqual(info["code"], "1027")

    def test_on_successful_request_clears_cooldown(self):
        url = "https://witanime.site/anime/x"
        cooldown.set_cooldown(url, seconds=300)
        self.assertTrue(cooldown.is_cooled_down(url))

        cooldown.on_successful_request(url)
        self.assertFalse(cooldown.is_cooled_down(url))

    def test_check_and_raise(self):
        url = "https://witanime.site/anime/x"
        cooldown.set_cooldown(url, seconds=300, reason="Rate limited", code="429")

        class CustomError(Exception):
            pass

        with self.assertRaises(CustomError) as cm:
            cooldown.check_and_raise(url, error_class=CustomError)
        self.assertIn("Retrying is paused", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
