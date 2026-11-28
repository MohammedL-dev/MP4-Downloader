"""Regression tests for T-IDX-DL-001 / T-WIT-DL-001: the shared HTTP helper (witanime_dl.http_download) and 111477's fetch_file.
Deterministic: a throw-away local HTTP server, per-test temp folders, nothing outside them is written."""
import shutil, sys, tempfile, threading, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import witanime_dl as W  # noqa: E402
import index_dl as I  # noqa: E402

FULL = bytes(range(256)) * 400            # 102,400 bytes


class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def do_GET(self):
        mode = self.path.strip("/")
        if mode == "empty":                                   # 200, Content-Length: 0
            self.send_response(200); self.send_header("Content-Type", "video/mp4"); self.send_header("Content-Length", "0"); self.end_headers()
        elif mode == "empty_chunked":                         # 200, no Content-Length, zero bytes
            self.send_response(200); self.send_header("Content-Type", "video/mp4"); self.send_header("Connection", "close"); self.end_headers()
        elif mode == "chunked":                               # 200, no Content-Length, real bytes
            self.send_response(200); self.send_header("Content-Type", "video/mp4"); self.send_header("Connection", "close"); self.end_headers()
            self.wfile.write(FULL)
        elif mode == "short":                                 # complete response, but only 10 KB
            body = FULL[:10240]
            self.send_response(200); self.send_header("Content-Type", "video/mp4"); self.send_header("Content-Length", str(len(body))); self.end_headers()
            self.wfile.write(body)
        elif mode == "range":                                 # honours Range
            rng = self.headers.get("Range")
            start = int(rng.split("=")[1].rstrip("-")) if rng else 0
            if start >= len(FULL):
                self.send_response(416); self.send_header("Content-Length", "0"); self.end_headers(); return
            body = FULL[start:]
            self.send_response(206 if rng else 200); self.send_header("Content-Type", "video/mp4"); self.send_header("Content-Length", str(len(body))); self.end_headers()
            self.wfile.write(body)
        else:                                                 # full file
            self.send_response(200); self.send_header("Content-Type", "video/mp4"); self.send_header("Content-Length", str(len(FULL))); self.end_headers()
            self.wfile.write(FULL)


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        cls.base = f"http://127.0.0.1:{cls.srv.server_port}/"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown(); cls.srv.server_close()

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="witdl_dl_")); self.addCleanup(shutil.rmtree, str(self.tmp), True)
        self.dest = self.tmp / "Demo Show - S01E01.mkv"; self.part = self.tmp / (self.dest.name + ".part")

    def dl(self, mode, **kw):
        W.http_download(self.base + mode, self.dest, self.base, "ua", retries=1, **kw)

    def assert_nothing_final(self):
        self.assertFalse(self.dest.exists(), "a final file exists")
        self.assertFalse(self.part.exists(), ".part left behind")


class SharedHelper(Base):
    def test_valid_full_download(self):
        self.dl("full", expect_size=len(FULL)); self.assertEqual(self.dest.read_bytes(), FULL); self.assertFalse(self.part.exists())

    def test_empty_content_length_zero_rejected(self):
        with self.assertRaisesRegex(W.NonRetryable, "empty"): self.dl("empty")
        self.assert_nothing_final()

    def test_empty_body_without_content_length_rejected(self):
        with self.assertRaisesRegex(W.NonRetryable, "empty"): self.dl("empty_chunked")
        self.assert_nothing_final()

    def test_empty_rejected_even_when_expected_size_unknown_or_zero(self):
        for kw in ({}, {"expect_size": 0}):
            with self.assertRaises(W.NonRetryable): self.dl("empty_chunked", **kw)
            self.assert_nothing_final()

    def test_nonempty_without_content_length_still_downloads(self):
        self.dl("chunked"); self.assertEqual(self.dest.read_bytes(), FULL)

    def test_truncated_vs_expected_size_never_gets_final_name(self):
        with self.assertRaisesRegex(W.NonRetryable, "smaller"): self.dl("short", expect_size=len(FULL))
        self.assert_nothing_final()

    def test_size_check_keeps_90_percent_tolerance(self):
        self.dl("short", expect_size=int(10240 / 0.9) + 1 - 2)      # 10240 >= 0.9*expected -> accepted
        self.assertEqual(self.dest.stat().st_size, 10240)

    def test_failed_attempt_never_deletes_existing_valid_destination(self):
        self.dest.write_bytes(b"valid old copy")
        for mode, kw in (("short", {"expect_size": len(FULL)}), ("empty", {})):
            with self.assertRaises(W.NonRetryable): self.dl(mode, **kw)
        self.assertEqual(self.dest.read_bytes(), b"valid old copy")

    def test_interrupted_part_still_resumes_and_completes(self):
        self.part.write_bytes(FULL[:5000])
        self.dl("range", expect_size=len(FULL)); self.assertEqual(self.dest.read_bytes(), FULL); self.assertFalse(self.part.exists())

    def test_complete_part_via_416_is_validated_too(self):
        self.part.write_bytes(FULL)                                   # already complete -> server answers 416 -> promoted
        self.dl("range", expect_size=len(FULL)); self.assertEqual(self.dest.read_bytes(), FULL)
        self.dest.unlink(); self.part.write_bytes(FULL)               # but a 'complete' part that is too small for the listing is NOT promoted
        with self.assertRaises(W.NonRetryable): self.dl("range", expect_size=len(FULL) * 3)
        self.assert_nothing_final()


class Index111477(Base):
    def site(self):
        return SimpleNamespace(tier="", cookies=None, ua="ua")

    def fetch(self, mode, size):
        I.fetch_file(self.site(), {"url": self.base + mode, "size": size}, self.dest)

    def test_truncated_file_fails_and_is_not_skipped_on_rerun(self):
        with self.assertRaises(I.NonRetryable): self.fetch("short", len(FULL))
        self.assert_nothing_final()
        folder = self.dest.parent
        self.assertFalse(I.already_have(folder, {"season": 1, "episode": 1}, self.dest), "duplicate detection would skip a corrupt file")
        self.fetch("full", len(FULL))                                   # rerun with a complete response completes
        self.assertEqual(self.dest.read_bytes(), FULL)

    def test_empty_body_with_unknown_or_zero_listing_size_is_rejected(self):
        for size in (0, None):
            with self.assertRaises(I.NonRetryable): self.fetch("empty_chunked", size)
            self.assert_nothing_final()




class TestBrowserDownloadValidation(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="witdl_val_"))
        self.addCleanup(shutil.rmtree, str(self.tmp), True)
        self.dest = self.tmp / "E01 - video.mp4"

    class FakeDl:
        def __init__(self, data=b""):
            self.data = data
            self.suggested_filename = "video.mp4"

        def save_as(self, path):
            Path(path).write_bytes(self.data)

    def test_save_download_zero_byte_rejected(self):
        dl = self.FakeDl(b"")
        with self.assertRaisesRegex(W.NonRetryable, "empty file"):
            W.save_download(dl, self.dest)
        self.assertFalse(self.dest.exists())
        self.assertFalse((self.tmp / "E01 - video.mp4.part").exists())

    def test_save_download_html_error_page_rejected(self):
        html_page = b"<!DOCTYPE html><html><head><title>Error 404</title></head><body>Not found</body></html>"
        dl = self.FakeDl(html_page)
        with self.assertRaisesRegex(W.NonRetryable, "web page"):
            W.save_download(dl, self.dest)
        self.assertFalse(self.dest.exists())
        self.assertFalse((self.tmp / "E01 - video.mp4.part").exists())

    def test_save_download_valid_file_promoted(self):
        valid_video = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 2000
        dl = self.FakeDl(valid_video)
        W.save_download(dl, self.dest)
        self.assertTrue(self.dest.exists())
        self.assertEqual(self.dest.read_bytes(), valid_video)
        self.assertFalse((self.tmp / "E01 - video.mp4.part").exists())


if __name__ == "__main__":

    unittest.main()
