"""Full-screen ad windows: fullscreen is refused, and ad windows are closed during any wait."""
import shutil
import subprocess
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import witanime_dl as w


class FakePage:
    def __init__(self, url):
        self.url, self.closed = url, False

    def is_closed(self):
        return self.closed

    def close(self):
        self.closed = True


class ReapAdWindows(unittest.TestCase):
    def setUp(self):
        self.main = FakePage("https://witanime.site/watch/x/1")
        self.ctx = SimpleNamespace(pages=[self.main])
        w.G.ctx, w.G.main, w.G.popups, w.G.parked = self.ctx, self.main, {}, []

    def tearDown(self):
        w.G.ctx = w.G.main = None

    def add(self, url, age):
        p = FakePage(url)
        self.ctx.pages.append(p)
        w.G.popups[p] = time.time() - age
        return p

    def test_ad_window_is_closed_after_grace_and_real_pages_are_kept(self):
        ad = self.add("https://some-casino.example/fullscreen", 10)
        fresh_ad = self.add("https://some-casino.example/new", 0.5)      # may still be redirecting
        blank = self.add("about:blank", 10)
        host = self.add("https://www.mediafire.com/file/abc", 10)
        cdn = self.add("https://store3.gofile.io/download/x", 10)
        with patch.object(w, "focus_page"):
            self.assertEqual(w.reap_ad_popups(), 1)
        self.assertTrue(ad.closed)
        self.assertFalse(any(p.closed for p in (self.main, fresh_ad, blank, host, cdn)))

    def test_pause_closes_ad_windows(self):
        ad = self.add("https://ads.example/x", 10)
        with patch.object(w, "focus_page"), patch.object(w, "process_cmds"):
            self.main.wait_for_timeout = lambda ms: None
            w.pause(0.01, self.main)
        self.assertTrue(ad.closed)


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class FullscreenBlocked(unittest.TestCase):
    def test_request_fullscreen_is_refused(self):
        js = ("function Element(){}; function Document(){};" + w.NO_FULLSCREEN_JS +
              "; new Element().requestFullscreen().then(()=>{console.log('ALLOWED');process.exit(1)},"
              "()=>console.log('BLOCKED'));"
              "console.log(Object.getOwnPropertyDescriptor(Document.prototype,'fullscreenEnabled').get());")
        out = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=20)
        self.assertEqual(out.stdout.split(), ["false", "BLOCKED"], out.stderr)


if __name__ == "__main__":
    unittest.main()
