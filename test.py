#!/usr/bin/env python3
"""WitAnime Downloader - automated QA program.     Usage:  python test.py [options]

  python test.py                full suite (offline + simulated + real-world + GUI + performance)
  python test.py --quick        fast checks only (no browser / GUI / real websites)
  python test.py --offline      everything except real-world tests
  python test.py --online       only real-world tests against the live websites
  python test.py --gui          GUI automation only
  python test.py --performance  performance / stress tests only
  python test.py --report       rebuild the reports of the most recent run
  python test.py --list         list all tests
  python test.py --only ID      run tests whose id / category contains ID (repeatable)

Results go to test_results/<timestamp>/ (never overwritten).  Nothing outside test_data/ and test_results/ is modified."""
import argparse
import hashlib
import importlib
import json
import os
import pkgutil
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")
sys.dont_write_bytecode = True

from qa import core, fixtures  # noqa: E402


def env_facts():
    import platform
    from qa import media
    f = dict(python=sys.version.split()[0], platform=platform.platform(), cwd=str(ROOT), ffmpeg=bool(media.FFMPEG), ffprobe=bool(media.FFPROBE))
    for m in ("playwright", "requests", "psutil", "reportlab", "flask", "webview"):
        f[m] = importlib.util.find_spec(m) is not None
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            exe = p.chromium.executable_path
            f["playwright_chromium"] = bool(exe and Path(exe).exists())
    except Exception:
        f["playwright_chromium"] = False
    f["display_available"] = os.name == "nt" or bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
    return f


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def repo_snapshot():
    """{relative path: {"size", "sha256", "mtime"}} for every tracked file. Generated output folders are excluded by rule
    (test_results/, test_data/, .git/, __pycache__). Compare with snapshot_changed(), which looks at content only."""
    snap = {}
    for p in ROOT.rglob("*"):
        rel = p.relative_to(ROOT).as_posix()
        if p.is_file() and not rel.startswith(("test_results/", "test_data/", ".git/")) and "__pycache__" not in rel:
            st = p.stat()
            snap[rel] = {"size": st.st_size, "sha256": _sha256(p), "mtime": st.st_mtime}
    return snap


def snapshot_changed(before, after):
    """Sorted list of paths that were added, removed or whose CONTENT (size/SHA-256) differs. mtime alone never counts."""
    key = lambda e: None if e is None else (e["size"], e["sha256"])
    return sorted(k for k in set(before) | set(after) if key(before.get(k)) != key(after.get(k)))


def load_suites():
    pkg = importlib.import_module("qa.suites")
    for m in sorted(pkgutil.iter_modules(pkg.__path__), key=lambda x: x.name):
        importlib.import_module(f"qa.suites.{m.name}")


def main():
    ap = argparse.ArgumentParser(description="WitAnime Downloader automated QA", formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    g = ap.add_mutually_exclusive_group()
    for m in ("quick", "offline", "online", "gui", "performance", "report", "list"):
        g.add_argument(f"--{m}", action="store_true")
    ap.add_argument("--only", action="append", help="run only tests whose id or category contains this text")
    ap.add_argument("--max-real-mb", type=int, default=1500, help="never let a REAL download grow beyond this many MB (default 1500)")
    ap.add_argument("--no-pdf", action="store_true")
    ap.add_argument("--keep-data", action="store_true", help="keep test_data/ temp files after the run")
    a = ap.parse_args()
    mode = next((m for m in ("quick", "offline", "online", "gui", "performance", "report", "list") if getattr(a, m)), "full")

    results_root = ROOT / "test_results"
    results_root.mkdir(exist_ok=True)
    if mode == "report":
        return rebuild_report(results_root, a)
    load_suites()
    if mode == "list":
        for s in sorted(core.REGISTRY, key=lambda s: s.id):
            print(f"{s.id:<12} {s.kind:<10} {s.category:<22} {s.description}")
        print(f"\n{len(core.REGISTRY)} tests")
        return 0

    data_root = ROOT / "test_data"
    data_root.mkdir(exist_ok=True)
    run = core.Run(results_root, mode, dict(work_root=str(data_root), max_real_mb=a.max_real_mb))
    os.environ["WITDL_SETTINGS"] = run.env["WITDL_SETTINGS"]        # even in-process imports can never touch the real settings.json
    before = repo_snapshot()
    run.facts["t0"] = time.time()
    run.facts["repo_before"] = before
    run.facts["environment"] = env_facts()
    selected, skipped = core.select(core.REGISTRY, mode, a.only)
    selected.sort(key=lambda s: s.id)
    print(f"WitAnime Downloader QA  -  mode: {mode}  -  {len(selected)} tests selected ({len(skipped)} skipped by mode)")
    print(f"Python {run.facts['environment']['python']} | ffprobe: {run.facts['environment']['ffprobe']} | "
          f"playwright chromium: {run.facts['environment']['playwright_chromium']} | results: {run.dir}\n")
    t0 = time.time()
    try:
        for i, spec in enumerate(selected, 1):
            print(f"[{i:>3}/{len(selected)}] {spec.id:<12} {spec.kind:<9} {spec.description[:70]:<70} ", end="", flush=True)
            r = core.execute(run, spec)
            extra = f"  - {r.error[:90]}" if r.status != core.PASS and r.error else ""
            print(f"{r.status:<8} {r.duration:6.1f}s{extra}", flush=True)
        for spec, why in skipped:
            now = core.now_iso()
            run.results.append(core.Result(spec.id, spec.category, spec.feature, spec.description, spec.kind, now, now, 0, spec.expected,
                                           why, core.SKIPPED, why, tags=list(spec.tags)))
    except KeyboardInterrupt:
        print("\nInterrupted - writing the reports for what was run so far.")
        run.limitations.append("run interrupted by the user")
    finally:
        for w in run.facts.get("_worlds", []):
            try:
                w.stop()
            except Exception:
                pass
        run.facts["repo_after"] = repo_snapshot()
        run.finished = core.now_iso()
        summary, bugs, pdf_note = finish(run, a, time.time() - t0)
        run.close()
        if not a.keep_data:
            shutil.rmtree(run.work, ignore_errors=True)          # only the folder created by this run
            try:
                data_root.rmdir()
            except OSError:
                pass
    return 0 if summary["totals"]["FAIL"] == 0 and summary["totals"]["ERROR"] == 0 else 1


def finish(run, a, secs):
    from qa import report
    summary, bugs, pdf_note = report.write_all(run, make_pdf=not a.no_pdf)
    t = summary["totals"]
    print("\n" + "=" * 78)
    print(f"RESULT: {t['total']} tests in {secs:.0f}s | PASS {t['PASS']} | FAIL {t['FAIL']} | ERROR {t['ERROR']} | BLOCKED {t['BLOCKED']} | SKIPPED {t['SKIPPED']}")
    for k, v in summary["by_kind"].items():
        print(f"  {k:<10} PASS {v['PASS']:>3}  FAIL {v['FAIL']:>3}  ERROR {v['ERROR']:>3}  BLOCKED {v['BLOCKED']:>3}  SKIPPED {v['SKIPPED']:>3}")
    b = summary["bugs"]
    print(f"Application bugs: {b['application']}  {b['by_severity']}   test-infrastructure findings: {b['test_infrastructure']}")
    d = summary["downloads"]
    print(f"Downloads: {d['real_attempts']} real ({d['real_valid']} validated) / {d['simulated_attempts']} simulated")
    rd = summary["readiness"]
    print(f"Release readiness: {rd['verdict']} - {rd['reason']}")
    if rd["caveat"]:
        print("CAVEAT: " + rd["caveat"])
    print(f"\nReports: {run.dir}\n  TEST_REPORT.html  TEST_REPORT.pdf  SUMMARY.json  ALL_TEST_RESULTS.csv  BUG_REGISTER.csv\n"
          f"  SERVER_RELIABILITY.csv  DOWNLOAD_RESULTS.csv  PERFORMANCE.csv  logs/  screenshots/" + (f"\n{pdf_note}" if pdf_note else ""))
    return summary, bugs, pdf_note


def rebuild_report(results_root, a):
    runs = sorted(p for p in results_root.iterdir() if (p / "ALL_TEST_RESULTS.json").exists())
    if not runs:
        print("No earlier run found in test_results/. Run python test.py first.")
        return 2
    last = runs[-1]
    data = json.loads((last / "ALL_TEST_RESULTS.json").read_text(encoding="utf-8"))
    run = core.Run.__new__(core.Run)
    run.dir, run.mode, run.started, run.finished = last, data["summary"]["mode"], data["summary"]["started"], data["summary"]["finished"]
    run.results = [core.Result(**{k: v for k, v in r.items() if k in core.Result.__dataclass_fields__}) for r in data["results"]]
    run.downloads, run.perf, run.server_events = data["downloads"], data["performance"], []
    run.inventory, run.limitations = data.get("inventory", {}), data["summary"].get("limitations", [])
    run.facts = {"environment": data["summary"].get("environment", {})}
    from qa import report
    report.server_reliability = lambda r, rows=data["server_reliability"]: rows
    out = last / "regenerated"
    out.mkdir(exist_ok=True)
    run.dir = out
    (out / "logs").mkdir(exist_ok=True)
    report.write_all(run, make_pdf=not a.no_pdf)
    print(f"Reports rebuilt from {last.name} -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
