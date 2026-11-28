"""T-WIT-INPUT-001: invalid episode numbers are refused before any browser/network work (non-zero exit, readable message)."""
import os, subprocess, sys, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
URL = "https://witanime.site/watch/demo/5"


def run(*extra, url=URL):
    cwd = tempfile.mkdtemp(prefix="witdl_cli_")
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    r = subprocess.run([sys.executable, str(ROOT / "witanime_dl.py"), url, *extra, "--out", os.path.join(cwd, "o")],
                       cwd=cwd, env=env, capture_output=True, text=True, timeout=60)
    return r.returncode, r.stdout + r.stderr, cwd


class Ranges(unittest.TestCase):
    def refused(self, *args, url=URL):
        code, out, cwd = run(*args, url=url)
        self.assertNotEqual(code, 0, out)
        self.assertNotIn("All episodes done", out)
        self.assertNotIn("Traceback", out); self.assertNotIn("UNEXPECTED ERROR", out)
        self.assertFalse(os.path.exists(os.path.join(cwd, "crash.log")))
        return out

    def test_reversed_range(self):
        self.assertIn("must not be smaller", self.refused("--start", "5", "--end", "2"))

    def test_end_before_episode_in_url(self):
        self.assertIn("must not be smaller", self.refused("--end", "2"))            # url episode is 5

    def test_zero_and_negative_values(self):
        for a in (("--start", "0"), ("--end", "0"), ("--start", "-3")):
            self.assertIn("must be 1 or higher", self.refused(*a))


if __name__ == "__main__":
    unittest.main()
