"""Project's own unit tests (tests/) run as one suite, plus the final safety/isolation audit."""
import hashlib
import os
import re
import sys
from pathlib import Path

from qa.core import SIMULATED, STATIC, Fail, run_cmd, test, ROOT


@test("LEGACY-001", "Legacy unit tests", "tests/ (unittest)", "The project's own 40+ unit tests (python -m unittest discover -s tests)", SIMULATED,
      "all pass; no pre-existing application or user file (plan_111477.json, task.txt, settings.json, ...) changes by a single byte", tags=("quick",), timeout=240, severity="HIGH")
def t_legacy(ctx):
    sys.path.insert(0, str(ROOT))
    import test as _t  # noqa - the entry point's own content-hash snapshot
    legacy_sentinel = Path("/tmp/fake_scenario")           # the OLD global path: the tests must neither read nor write it any more
    sentinel_before = legacy_sentinel.read_bytes() if legacy_sentinel.exists() else None
    before = _t.repo_snapshot()
    r = run_cmd([sys.executable, "-m", "unittest", "discover", "-s", str(ROOT / "tests"), "-t", str(ROOT / "tests")], ctx.sub("cwd"), 230,
                {**ctx.run.env, "PYTHONPATH": str(ROOT)})
    after = _t.repo_snapshot()
    # NOTHING is deleted or restored here: a changed/created/removed project file is reported as a failure, never "cleaned up"
    changed = [k for k in _t.snapshot_changed(before, after) if not k.startswith(("qa/", "test.py"))]
    sentinel_after = legacy_sentinel.read_bytes() if legacy_sentinel.exists() else None
    m = re.search(r"Ran (\d+) tests? in", r.out)
    ctx.actual = f"{m.group(1) if m else '?'} tests: " + r.out.strip().splitlines()[-1] + f"; {len(before)} project files hash-compared"
    ctx.check(not changed, f"the legacy tests created/modified/deleted project files: {changed[:10]}", severity="CRITICAL")
    ctx.check(sentinel_before == sentinel_after, "the legacy tests touched the old global /tmp/fake_scenario path", severity="HIGH")
    ctx.check(r.code == 0 and "OK" in r.out.strip().splitlines()[-1], "the project's unit tests fail:\n" + r.out[-600:])


@test("ZZ-ISO-001", "Safety and isolation", "repository + settings untouched", "After the whole run: no application file changed, no stray files in the app folder, real settings.json untouched", STATIC,
      "snapshot before == snapshot after (except qa/, test.py, test_results/, test_data/)", tags=("quick",), severity="CRITICAL")
def t_isolation(ctx):
    before = ctx.run.facts.get("repo_before")
    sys.path.insert(0, str(ROOT))
    import test as _t  # noqa - the entry point's own snapshot function (SHA-256 content hashes)
    after = _t.repo_snapshot()
    ignore = ("qa/", "test.py")
    ch = [k for k in _t.snapshot_changed(before, after) if not k.startswith(ignore)]
    ctx.check(not ch, f"files in the application folder were created/modified/deleted during the run: {sorted(ch)[:10]}", severity="CRITICAL")
    env = ctx.run.env["WITDL_SETTINGS"]
    ctx.check(str(ctx.run.work) in env, "settings are not isolated in the test work folder")
    real = ROOT / "settings.json"
    ctx.check(not real.exists() or real.stat().st_mtime < ctx.run.facts.get("t0", 1e18), "the user's settings.json was modified during the run")
    # engine working folders must not APPEAR during the run. A folder that already existed (e.g. a user's index_cache/) is fine as long as
    # its files are unchanged - the content-hash comparison above already proves that.
    appeared = [n for n in ("downloads", "browser_profile", "index_cache", "crash.log")
                if (ROOT / n).exists() and not any(k == n or k.startswith(n + "/") for k in before)]
    ctx.check(not appeared, f"an engine wrote its working files into the application folder instead of the sandbox: {appeared}")
    try:
        import psutil
        left = [p.pid for p in psutil.process_iter(["cmdline"]) if any(str(ctx.run.work) in (a or "") for a in (p.info["cmdline"] or []))]
        ctx.check(not left, f"processes started by the tests are still running: {left}")
    except ImportError:
        pass
    ctx.actual = f"{len(after)} application files unchanged; settings isolated; no stray working files"
