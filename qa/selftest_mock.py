"""Developer self-test helper: serves a mock WitAnime + 111477 site so the REAL-test code can be exercised without the internet.
   python -m qa.selftest_mock      (prints the URL; then run:  QA_WIT_URL=<url> QA_IDX_ORIGIN=<url> QA_IDX_SEEDS="Demo Show" python test.py --online)"""
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from qa import fixtures as fx  # noqa: E402
from qa.suites import s40_idx_sim  # noqa: E402


def build():
    run = SimpleNamespace(work=Path(tempfile.mkdtemp()), facts={}, env={})
    ctx = SimpleNamespace(run=run)
    w = s40_idx_sim.world(ctx)
    fx.register_show(run, w, "demo-anime", 3, layout={"FHD": ["mediafire", "workupload", "gofile", "wahmi", "mp4upload", "hexload"], "SD": ["mediafire", "workupload"]})
    return w


if __name__ == "__main__":
    w = build()
    print(w.base, flush=True)
    time.sleep(int(sys.argv[1]) if len(sys.argv) > 1 else 600)
