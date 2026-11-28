"""Core of the QA framework: result model, test registry, runner, helpers.

Statuses
  PASS     the check ran and the application behaved as expected
  FAIL     the check ran and the application behaved wrongly  (=> bug register)
  ERROR    the test itself crashed / timed out                  (=> test-infrastructure finding)
  SKIPPED  deliberately not run in this mode / not applicable
  BLOCKED  could not be run because something outside the application is missing (no network,
           no ffprobe, site down, feature not implemented ...). Never counted as a pass.
Kinds
  REAL       talks to the real websites / downloads real files
  SIMULATED  local mock servers, fault injection, synthetic files (never reported as a real download)
  STATIC     code/inventory inspection, no I/O against the application's remote targets
"""
import contextlib
import csv
import dataclasses
import datetime as dt
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

try:
    import psutil
except Exception:                                   # optional
    psutil = None

ROOT = Path(__file__).resolve().parent.parent       # the application folder
PASS, FAIL, ERROR, SKIPPED, BLOCKED = "PASS", "FAIL", "ERROR", "SKIPPED", "BLOCKED"
REAL, SIMULATED, STATIC = "REAL", "SIMULATED", "STATIC"
SEVERITIES = ("CRITICAL", "HIGH", "MEDIUM", "LOW")


class Fail(AssertionError):
    def __init__(self, msg, severity=None, root_cause=None, fix=None, origin="application"):
        super().__init__(msg)
        self.severity, self.root_cause, self.fix, self.origin = severity, root_cause, fix, origin


class Blocked(Exception):
    pass


class Skip(Exception):
    pass


# --------------------------------------------------------------------------------------------- utilities
def now_iso():
    return dt.datetime.now().isoformat(timespec="milliseconds")


def sanitize_url(url):
    """Remove query strings / tokens / credentials from a URL before it reaches a report."""
    if not url:
        return ""
    url = re.sub(r"(https?://)[^/@\s]+@", r"\1", str(url))
    return re.sub(r"[?#].*$", "?<redacted>" if "?" in str(url) else "", url)


def redact(text):
    """Strip cookies / tokens / passwords from free text."""
    if not text:
        return text
    text = re.sub(r"(?i)(cookie|authorization|token|password|passwd|secret|api[_-]?key)\s*[:=]\s*\S+", r"\1=<redacted>", text)
    text = re.sub(r"(?i)(cf_clearance|sessionid|PHPSESSID)=[^;\s]+", r"\1=<redacted>", text)
    return text


def kill_tree(proc):
    try:
        if psutil:
            p = psutil.Process(proc.pid)
            for c in p.children(recursive=True):
                with contextlib.suppress(Exception):
                    c.kill()
            p.kill()
        else:
            proc.kill()
    except Exception:
        with contextlib.suppress(Exception):
            proc.kill()


@dataclasses.dataclass
class CmdResult:
    code: int
    out: str
    seconds: float
    timed_out: bool = False
    capped: bool = False
    peak_rss_mb: float = 0.0
    avg_cpu: float = 0.0
    peak_procs: int = 1


def dir_size(path):
    t = 0
    for r, _, fs in os.walk(path):
        for f in fs:
            with contextlib.suppress(OSError):
                t += os.path.getsize(os.path.join(r, f))
    return t


def run_cmd(args, cwd, timeout=120, env=None, stdin_text=None, sample=True, watch_dir=None, cap_bytes=None):
    """Run a command with a hard timeout, capture merged output, sample CPU/RSS of the process tree."""
    full_env = dict(os.environ)
    full_env.update(env or {})
    full_env["PYTHONIOENCODING"] = "utf-8"
    full_env["PYTHONUTF8"] = "1"
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = 0x08000000                 # CREATE_NO_WINDOW
    t0 = time.time()
    p = subprocess.Popen([str(a) for a in args], cwd=str(cwd), env=full_env, stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **kw)
    chunks = []
    th = threading.Thread(target=lambda: chunks.append(p.stdout.read()), daemon=True)
    th.start()
    if stdin_text is not None:
        with contextlib.suppress(Exception):
            p.stdin.write(stdin_text.encode())
            p.stdin.flush()
    peak, cpu_samples, peak_n, timed_out, capped = 0.0, [], 1, False, False
    ps_root = None
    if psutil and sample:
        with contextlib.suppress(Exception):
            ps_root = psutil.Process(p.pid)
            ps_root.cpu_percent(None)
    while p.poll() is None:
        if time.time() - t0 > timeout:
            timed_out = True
            kill_tree(p)
            break
        if watch_dir and cap_bytes and dir_size(watch_dir) > cap_bytes:
            capped = True
            kill_tree(p)
            break
        if ps_root is not None:
            with contextlib.suppress(Exception):
                procs = [ps_root] + ps_root.children(recursive=True)
                peak = max(peak, sum(x.memory_info().rss for x in procs) / 1048576)
                peak_n = max(peak_n, len(procs))
                cpu_samples.append(sum(x.cpu_percent(None) for x in procs))
        time.sleep(0.25)
    with contextlib.suppress(Exception):
        p.wait(timeout=10)
    th.join(5)
    out = b"".join(chunks).decode("utf-8", "replace")
    return CmdResult(p.returncode if p.returncode is not None else -9, out, time.time() - t0, timed_out, capped, peak,
                     (sum(cpu_samples) / len(cpu_samples)) if cpu_samples else 0.0, peak_n)


class ResourceSampler:
    """Samples this process (and its children) in a background thread."""

    def __init__(self, interval=0.2):
        self.interval, self.stop_ev = interval, threading.Event()
        self.peak_rss, self.cpu, self.thread, self.t0 = 0.0, [], None, 0.0

    def __enter__(self):
        self.t0 = time.time()
        if psutil:
            self.proc = psutil.Process()
            self.proc.cpu_percent(None)
            self.thread = threading.Thread(target=self._run, daemon=True)
            self.thread.start()
        return self

    def _run(self):
        while not self.stop_ev.wait(self.interval):
            with contextlib.suppress(Exception):
                ps = [self.proc] + self.proc.children(recursive=True)
                self.peak_rss = max(self.peak_rss, sum(p.memory_info().rss for p in ps) / 1048576)
                self.cpu.append(sum(p.cpu_percent(None) for p in ps))

    def __exit__(self, *a):
        self.stop_ev.set()
        if self.thread:
            self.thread.join(2)
        self.seconds = time.time() - self.t0

    @property
    def avg_cpu(self):
        return sum(self.cpu) / len(self.cpu) if self.cpu else 0.0


# --------------------------------------------------------------------------------------------- registry
@dataclasses.dataclass
class Spec:
    fn: object
    id: str
    category: str
    feature: str
    description: str
    kind: str
    expected: str
    tags: tuple
    severity: str
    timeout: int
    repro: str


REGISTRY = []


def test(id, category, feature, description, kind=SIMULATED, expected="", tags=(), severity="MEDIUM", timeout=120, repro=""):
    def deco(fn):
        REGISTRY.append(Spec(fn, id, category, feature, description, kind, expected or description, tuple(tags),
                             severity, timeout, repro))
        return fn
    return deco


@dataclasses.dataclass
class Result:
    id: str
    category: str
    feature: str
    description: str
    kind: str
    start: str = ""
    end: str = ""
    duration: float = 0.0
    expected: str = ""
    actual: str = ""
    status: str = ""
    error: str = ""
    traceback: str = ""
    logs: str = ""
    screenshots: list = dataclasses.field(default_factory=list)
    tags: list = dataclasses.field(default_factory=list)
    severity: str = ""
    origin: str = ""                                   # application | external | test-environment
    root_cause: str = ""
    fix: str = ""
    repro: str = ""


class Ctx:
    """Passed to every test function."""

    def __init__(self, run, spec):
        self.run, self.spec = run, spec
        self.actual = ""
        self.kind = spec.kind                           # a test may downgrade itself to SIMULATED (e.g. real-test code pointed at a mock)
        self.lines = []
        self.shots = []
        self.workdir = None

    # -- logging / state
    def log(self, msg):
        line = f"{dt.datetime.now():%H:%M:%S.%f}"[:-3] + "  " + redact(str(msg))
        self.lines.append(line)
        self.run.logger.debug(f"[{self.spec.id}] {msg}")

    @property
    def tmp(self):
        if self.workdir is None:
            self.workdir = self.run.work / re.sub(r"[^A-Za-z0-9_.-]", "_", self.spec.id)
            self.workdir.mkdir(parents=True, exist_ok=True)
        return self.workdir

    def sub(self, name):
        p = self.tmp / name
        p.mkdir(parents=True, exist_ok=True)
        return p

    # -- assertions
    def check(self, cond, msg, severity=None, root_cause=None, fix=None, origin="application"):
        if not cond:
            raise Fail(msg, severity, root_cause, fix, origin)
        self.log(f"ok: {msg}")

    def eq(self, got, want, what, **kw):
        self.check(got == want, f"{what}: expected {want!r}, got {got!r}", **kw)

    def blocked(self, why):
        raise Blocked(why)

    def skip(self, why):
        raise Skip(why)

    # -- data recorders
    def download(self, **rec):
        rec.setdefault("test_id", self.spec.id)
        rec.setdefault("real_or_simulated", self.kind)
        if rec.get("url"):
            rec["url"] = sanitize_url(rec["url"])
        self.run.downloads.append(rec)

    def perf(self, name, seconds=None, workload="", rss_mb=None, cpu=None, **extra):
        extra.pop("kind", None)
        self.run.perf.append(dict(test_id=self.spec.id, metric=name, seconds=round(seconds, 3) if seconds is not None else "",
                                  workload=workload, peak_rss_mb=round(rss_mb, 1) if rss_mb else "",
                                  avg_cpu_percent=round(cpu, 1) if cpu else "", kind=self.kind, **extra))

    def server_event(self, server, outcome, detail="", seconds=None):
        self.run.server_events.append(dict(server=server, outcome=outcome, detail=detail, kind=self.kind,
                                           test_id=self.spec.id, seconds=seconds))

    def shot(self, page, name):
        p = self.run.shots_dir / f"{re.sub(r'[^A-Za-z0-9_.-]', '_', self.spec.id)}__{name}.png"
        try:
            page.screenshot(path=str(p))
            self.shots.append(str(p.relative_to(self.run.dir)))
        except Exception as e:
            self.log(f"screenshot failed: {e}")

    def note_limitation(self, text):
        self.run.limitations.append(f"[{self.spec.id}] {text}")

    # -- command helpers
    def engine(self, script, args, cwd=None, timeout=120, env=None, watch_dir=None, cap_bytes=None):
        """Run a downloader engine exactly like the GUI does (python <script> args) inside an isolated cwd."""
        cwd = cwd or self.sub("cwd")
        e = dict(self.run.env)
        e.update(env or {})
        r = run_cmd([sys.executable, ROOT / script, *args], cwd, timeout=timeout, env=e, watch_dir=watch_dir, cap_bytes=cap_bytes)
        self.log(f"$ {script} {' '.join(map(str, args))}  -> exit {r.code} in {r.seconds:.1f}s{' (TIMEOUT)' if r.timed_out else ''}")
        for ln in r.out.splitlines()[-25:]:
            self.log("  | " + ln.replace("\r", " ")[:200])
        return r


# --------------------------------------------------------------------------------------------- run state
class Run:
    def __init__(self, out_root, mode, opts):
        self.stamp = dt.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        self.dir = Path(out_root) / self.stamp
        n = 1
        while self.dir.exists():                         # never overwrite an earlier run
            n += 1
            self.dir = Path(out_root) / f"{self.stamp}_{n}"
        self.logs_dir, self.shots_dir = self.dir / "logs", self.dir / "screenshots"
        for d in (self.dir, self.logs_dir, self.shots_dir):
            d.mkdir(parents=True, exist_ok=True)
        self.mode, self.opts = mode, opts
        self.work = Path(opts["work_root"]) / self.dir.name
        self.work.mkdir(parents=True, exist_ok=True)
        self.results, self.downloads, self.perf, self.server_events, self.limitations = [], [], [], [], []
        self.inventory = {}
        self.facts = {}                                  # shared between suites (discovery results, env facts)
        self.logger = logging.getLogger("qa")
        self.logger.setLevel(logging.DEBUG)
        self.logger.handlers.clear()
        fh = logging.FileHandler(self.logs_dir / "test_run.log", encoding="utf-8")
        fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        self.logger.addHandler(fh)
        self._fh = fh
        self.env = {                                     # isolated settings: the user's settings.json is never touched
            "WITDL_SETTINGS": str(self.work / "isolated_settings.json"),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        self.started = now_iso()
        self.finished = ""

    def close(self):
        self.logger.removeHandler(self._fh)
        self._fh.close()


def select(specs, mode, flt=None):
    """Which tests run in which mode. Returns (selected, skipped_with_reason)."""
    sel, skipped = [], []
    for s in specs:
        t = set(s.tags)
        why = None
        if flt and not any(f.lower() in s.id.lower() or f.lower() in s.category.lower() for f in flt):
            continue
        if mode == "quick" and ({"slow", "gui", "perf", "browser"} & t or s.kind == REAL):
            why = "skipped in --quick mode (slow / browser / GUI / real)"
        elif mode == "offline" and s.kind == REAL:
            why = "skipped in --offline mode (real-world test)"
        elif mode == "online" and s.kind != REAL:
            continue
        elif mode == "gui" and "gui" not in t:
            continue
        elif mode == "performance" and "perf" not in t:
            continue
        (skipped if why else sel).append((s, why))
    return [x[0] for x in sel], [x for x in skipped]


def execute(run, spec, progress=None):
    ctx = Ctx(run, spec)
    r = Result(spec.id, spec.category, spec.feature, spec.description, spec.kind, expected=spec.expected,
               tags=list(spec.tags), repro=spec.repro or f"python test.py --only {spec.id}")
    r.start = now_iso()
    t0 = time.time()
    box = {}

    def target():
        import io
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):          # engine code prints progress; keep it in the test log
                spec.fn(ctx)
            box["status"] = PASS
        except Fail as e:
            box.update(status=FAIL, err=str(e), exc=e, tb=traceback.format_exc())
        except Blocked as e:
            box.update(status=BLOCKED, err=str(e))
        except Skip as e:
            box.update(status=SKIPPED, err=str(e))
        except BaseException as e:                       # noqa - the test crashed: that is a test-infrastructure finding
            box.update(status=ERROR, err=f"{type(e).__name__}: {e}", tb=traceback.format_exc())
        finally:
            for ln in buf.getvalue().replace("\r", "\n").splitlines():
                if ln.strip():
                    ctx.lines.append("    [stdout] " + ln[:200])

    th = threading.Thread(target=target, daemon=True)
    th.start()
    th.join(spec.timeout)
    if th.is_alive():
        box.update(status=ERROR, err=f"test timed out after {spec.timeout}s (hung)", tb="")
    r.status = box.get("status", ERROR)
    r.error = redact(box.get("err", ""))
    r.traceback = redact(box.get("tb", ""))
    exc = box.get("exc")
    r.kind = ctx.kind
    r.end, r.duration = now_iso(), round(time.time() - t0, 3)
    r.actual = ctx.actual or (r.error if r.status != PASS else "behaved as expected")
    r.logs = "\n".join(ctx.lines[-200:])
    r.screenshots = ctx.shots
    r.severity = (exc.severity if exc and exc.severity else spec.severity) if r.status == FAIL else ""
    r.origin = exc.origin if exc else ("test-environment" if r.status in (ERROR, BLOCKED) else "")
    r.root_cause = (exc.root_cause or "") if exc else ""
    r.fix = (exc.fix or "") if exc else ""
    run.results.append(r)
    with contextlib.suppress(Exception):
        (run.logs_dir / f"{re.sub(r'[^A-Za-z0-9_.-]', '_', spec.id)}.log").write_text(
            "\n".join(ctx.lines) + ("\n\n" + r.traceback if r.traceback else ""), encoding="utf-8")
    return r


def make_bugs(run):
    """Turn FAIL / ERROR results into the bug register. External outages are kept apart from application bugs."""
    bugs, n = [], 0
    for r in run.results:
        if r.status not in (FAIL, ERROR):
            continue
        n += 1
        if r.status == ERROR:
            origin, sev = "test-infrastructure", "LOW"
        else:
            origin, sev = (r.origin or "application"), (r.severity or "MEDIUM")
        bugs.append(dict(
            bug_id=f"BUG-{n:03d}", severity=sev, origin=origin, feature=r.feature, test_id=r.id,
            description=r.description, reproduction_steps=r.repro, expected=r.expected, actual=r.actual,
            error_details=(r.error or "")[:600], evidence=f"logs/{re.sub(r'[^A-Za-z0-9_.-]', '_', r.id)}.log"
            + ("; " + "; ".join(r.screenshots) if r.screenshots else ""),
            probable_root_cause=r.root_cause or "not established", suggested_fix=r.fix or "needs investigation"))
    order = {s: i for i, s in enumerate(SEVERITIES)}
    bugs.sort(key=lambda b: (b["origin"] != "application", order.get(b["severity"], 9), b["bug_id"]))
    return bugs


def write_csv(path, rows, fields=None):
    rows = list(rows)
    fields = fields or sorted({k for r in rows for k in r}) if rows else (fields or ["(no rows)"])
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: (json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v) for k, v in r.items()})
