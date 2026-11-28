"""T-IDX-BROWSER-001, T-IDX-SEARCH-001, T-IDX-CLI-001: regression tests (no browser, no network)."""
import os, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import index_core as ic  # noqa: E402
import index_dl as I  # noqa: E402
import witanime_dl as W  # noqa: E402
from playwright.sync_api import Error as PWError  # noqa: E402
from playwright._impl._errors import TargetClosedError  # noqa: E402


class FakeDownload:
    def __init__(self, exc=None, data=b"x" * 2000, write_partial=False):
        self.exc, self.data, self.partial = exc, data, write_partial
    def save_as(self, path):
        if self.partial: Path(path).write_bytes(b"half")
        if self.exc: raise self.exc
        Path(path).write_bytes(self.data)


class BrowserSave(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="witdl_br_")); self.addCleanup(shutil.rmtree, str(self.tmp), True)
        self.dest = self.tmp / "S01E01.mkv"; self.part = self.tmp / "S01E01.mkv.part"

    def test_successful_save(self):
        I.save_browser_download(FakeDownload(), self.dest, 2000); self.assertEqual(self.dest.stat().st_size, 2000); self.assertFalse(self.part.exists())

    def test_cancelled_download_is_a_clean_per_episode_failure(self):
        with self.assertRaisesRegex(I.NonRetryable, "cancelled"):
            I.save_browser_download(FakeDownload(PWError("Download.save_as: canceled"), write_partial=True), self.dest, 2000)
        self.assertFalse(self.part.exists()); self.assertFalse(self.dest.exists())

    def test_closed_context_maps_to_browser_closed_recovery(self):
        for exc in (TargetClosedError(), PWError("Target page, context or browser has been closed")):
            with self.assertRaises(W.BrowserClosed):
                I.save_browser_download(FakeDownload(exc, write_partial=True), self.dest, 0)
            self.assertFalse(self.part.exists())

    def test_unrelated_errors_are_not_swallowed(self):
        with self.assertRaises(ValueError): I.save_browser_download(FakeDownload(ValueError("bug")), self.dest, 0)
        with self.assertRaises(PWError): I.save_browser_download(FakeDownload(PWError("something else entirely")), self.dest, 0)

    def test_empty_and_truncated_saves_rejected_and_existing_file_kept(self):
        self.dest.write_bytes(b"good old file")
        with self.assertRaises(I.NonRetryable): I.save_browser_download(FakeDownload(data=b""), self.dest, 0)
        with self.assertRaises(I.NonRetryable): I.save_browser_download(FakeDownload(data=b"x" * 100), self.dest, 2000)
        self.assertEqual(self.dest.read_bytes(), b"good old file"); self.assertFalse(self.part.exists())


class Search(unittest.TestCase):
    def test_empty_title_has_no_guesses(self):
        for t in ("", "   ", None, "\t\n"): self.assertEqual(ic.name_guesses(t), [], repr(t))

    def test_ordinary_titles_unchanged(self):
        g = ic.name_guesses("the office")
        self.assertEqual(g[0], "the office"); self.assertIn("The Office", g); self.assertIn("office", g)
        self.assertIn("Dune (2021)", ic.name_guesses("dune", 2021))
        self.assertIn("The Dune", ic.name_guesses("Dune")); self.assertIn("Tom and Jerry", ic.name_guesses("Tom & Jerry"))


class Cli(unittest.TestCase):
    def go(self, *a):
        r = subprocess.run([sys.executable, str(ROOT / "index_dl.py"), *a], capture_output=True, text=True, timeout=60,
                           cwd=tempfile.mkdtemp(prefix="witdl_icli_"), env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        return r.returncode, r.stdout + r.stderr

    def test_blank_mode_values_are_rejected(self):
        for flag in ("--list", "--find", "--auto", "--probe", "--download", "--tmdb-match", "--langs"):
            for blank in ("", "   "):
                code, out = self.go(flag, blank)
                self.assertNotEqual(code, 0, (flag, out)); self.assertIn("needs a value", out); self.assertNotIn("Traceback", out)

    def test_missing_mode_still_an_argparse_error(self):
        self.assertNotEqual(self.go()[0], 0)


if __name__ == "__main__":
    unittest.main()
