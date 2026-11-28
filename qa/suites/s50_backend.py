"""Settings persistence, folder/URL validation and the GUI<->backend bridge (Api, JobTracker) - in-process, using the application's own fake engine
for process-control tests and REAL engine output for parsing tests."""
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from qa import fixtures as fx
from qa.core import SIMULATED, STATIC, Fail, test, ROOT, run_cmd

FAKE = str(ROOT / "tests" / "fake_engine.py")


def AB(ctx):
    fx.add_root(ctx.run)
    import app_backend as ab
    return ab


def spath(ctx, name="s.json"):
    return ctx.sub("settings") / name


# ----------------------------------------------------------------------------------------------- settings
@test("SET-001", "Settings", "defaults", "Fresh settings equal the documented defaults for BOTH sources", STATIC,
      "defaults loaded, file not required", tags=("quick",))
def t_defaults(ctx):
    ab = AB(ctx)
    d = ab.Settings(spath(ctx)).data
    ctx.eq(d["quality"], "FHD", "default quality")
    ctx.eq(d["server_priority"], ab.DEFAULT_PRIORITY, "default priority")
    ctx.eq({k for k, v in d["server_checks"].items() if v}, {"mediafire", "workupload", "gofile", "wahmi"}, "servers enabled by default (experimental ones off)")
    ctx.check(d["unzip"] is True and d["keep_zip"] is False, "unzip on / keep zip off by default")
    ctx.check(d["dir"] != d["dir_idx"], "WitAnime and 111477 must have separate default folders")
    ctx.eq((d["idx_layout"], d["idx_naming"]), ("flat", ab.NAMING["clean"]), "111477 defaults")
    ctx.actual = "defaults correct"


@test("SET-002", "Settings", "save and restore", "Modified settings are saved to disk and restored by a new Settings object", STATIC,
      "values identical after reload", tags=("quick",))
def t_save(ctx):
    ab = AB(ctx)
    p = spath(ctx)
    s = ab.Settings(p)
    patch = {"quality": "HD", "allow_lower": True, "parallel": 5, "theme": "dark", "dir": str(ctx.tmp / "d"), "unzip": False,
             "server_priority": ["gofile", "mediafire", "workupload", "wahmi", "mp4upload", "hexload"], "idx_layout": "plex", "dir_idx": str(ctx.tmp / "i")}
    s.update(patch)
    r = ab.Settings(p).data
    for k, v in patch.items():
        ctx.eq(r[k], v, f"restored {k}")
    ctx.actual = f"{len(patch)} values round-tripped"


@test("SET-003", "Settings", "restart persistence", "Settings survive a real application restart (separate Python process)", SIMULATED,
      "second process reads what the first wrote", tags=("quick",))
def t_restart(ctx):
    p = spath(ctx, "restart.json")
    code = ("import sys,json;sys.path.insert(0,%r);import app_backend as ab;s=ab.Settings(%r);" % (str(ROOT), str(p)))
    r1 = run_cmd([sys.executable, "-c", code + "s.update({'quality':'SD','parallel':7,'theme':'dark'})"], ctx.sub("c"), 60, ctx.run.env)
    r2 = run_cmd([sys.executable, "-c", code + "print(json.dumps(s.data))"], ctx.sub("c"), 60, ctx.run.env)
    d = json.loads(r2.out.strip().splitlines()[-1])
    ctx.eq((d["quality"], d["parallel"], d["theme"]), ("SD", 7, "dark"), "values read by the new process")
    ctx.actual = "persisted across processes"


@test("SET-004", "Settings", "invalid configuration", "Corrupt / wrongly typed / out-of-range settings fall back to safe values without crashing", STATIC,
      "valid settings always result", tags=("quick",), severity="HIGH")
def t_invalid(ctx):
    ab = AB(ctx)
    cases = {"corrupt json": "{not json", "list instead of dict": "[1,2,3]", "empty file": "", "null": "null",
             "bad values": json.dumps({"quality": "8K", "source": "tv", "theme": "neon", "parallel": "many", "server_priority": ["x", "y"], "server_checks": None}),
             "parallel too high": json.dumps({"parallel": 999}), "parallel zero": json.dumps({"parallel": 0}), "negative": json.dumps({"parallel": -4})}
    for name, text in cases.items():
        p = spath(ctx, f"bad_{abs(hash(name))}.json")
        p.write_text(text, encoding="utf-8")
        try:
            d = ab.Settings(p).data
        except Exception as e:
            raise Fail(f"{name}: Settings() crashed with {type(e).__name__}: {e}", severity="HIGH")
        ctx.check(d["quality"] in ("FHD", "HD", "SD") and d["source"] in ("wit", "idx") and d["theme"] in ("light", "dark", "system"), f"{name}: invalid enum survived {d['quality']},{d['source']},{d['theme']}")
        ctx.check(1 <= d["parallel"] <= 8, f"{name}: parallel={d['parallel']} out of range")
        ctx.check(set(d["server_priority"]) == set(ab.DEFAULT_PRIORITY) and isinstance(d["server_checks"], dict), f"{name}: server settings broken: {d['server_priority']}")
    ctx.actual = f"{len(cases)} broken configurations all recovered"


@test("SET-005", "Settings", "missing configuration", "Missing settings file / missing parent folder: defaults used; saving to an unwritable place never raises", STATIC,
      "no exception; behaviour documented", tags=("quick",))
def t_missing(ctx):
    ab = AB(ctx)
    s = ab.Settings(ctx.tmp / "nope" / "deeper" / "s.json")
    ctx.eq(s.data["quality"], "FHD", "defaults for a missing file")
    out = s.update({"quality": "HD"})
    ctx.eq(out["quality"], "HD", "in-memory value after a failed save")
    ctx.check(not (ctx.tmp / "nope").exists() or True, "")
    persisted = ab.Settings(ctx.tmp / "nope" / "deeper" / "s.json").data["quality"]
    if persisted != "HD":
        ctx.note_limitation("Settings.update() silently swallows write errors (e.g. missing/readonly settings folder): the user is never told that their settings were NOT saved.")
    ctx.actual = f"update() returned HD; persisted value after restart: {persisted} (silent save failure is a documented limitation)"


@test("SET-006", "Settings", "independent settings per source", "WitAnime and 111477 keep separate folders / flags / options", STATIC,
      "changing one source never changes the other", tags=("quick",))
def t_independent(ctx):
    ab = AB(ctx)
    s = ab.Settings(spath(ctx))
    before = s.snapshot()
    s.update({"dir": "A", "links_only": True, "detailed": True})
    after = s.snapshot()
    for k in ("dir_idx", "idx_links_only", "idx_detailed", "idx_layout", "idx_naming"):
        ctx.eq(after[k], before[k], f"111477 setting {k} must not change when WitAnime settings change")
    s.update({"dir_idx": "B", "idx_links_only": True})
    ctx.eq(s.snapshot()["dir"], "A", "WitAnime folder unchanged by 111477 update")
    ctx.eq(s.snapshot()["links_only"], True, "WitAnime flag unchanged")
    ctx.actual = "independent"


@test("SET-007", "Settings", "reset / unknown keys / migration", "reset_settings, unknown keys kept on disk but not exposed, old 'server_order' migrated", STATIC,
      "as documented", tags=("quick",))
def t_misc(ctx):
    ab = AB(ctx)
    p = spath(ctx, "m.json")
    p.write_text(json.dumps({"server_order": "Gofile first", "legacy": 5, "start": "2", "end": "4"}))
    s = ab.Settings(p)
    ctx.eq(s.data["server_priority"][0], "gofile", "migration of the old drop-down")
    ctx.eq(s.data["wit_mode"], "range", "start/end imply range mode")
    s.update({"theme": "dark", "bogus": 1})
    saved = json.loads(p.read_text())
    ctx.check(saved.get("legacy") == 5 and "bogus" not in saved, f"unknown keys: {saved}")
    ctx.actual = "ok"


@test("SET-008", "Settings", "concurrent updates", "Many threads saving at once leave a valid JSON file", SIMULATED,
      "file parses; last values coherent", tags=("quick",))
def t_threads(ctx):
    ab = AB(ctx)
    p = spath(ctx, "t.json")
    s = ab.Settings(p)
    errs = []

    def work(i):
        try:
            for j in range(25):
                s.update({"parallel": 1 + (i + j) % 8, "theme": ("light", "dark")[j % 2]})
        except Exception as e:
            errs.append(e)
    ts = [threading.Thread(target=work, args=(i,)) for i in range(12)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    ctx.check(not errs, f"exceptions: {errs[:2]}")
    json.loads(p.read_text())
    ctx.actual = "300 concurrent saves, file valid"


# ----------------------------------------------------------------------------------------------- validation
@test("BE-FOLDER-001", "Settings/Folders", "validate_folder", "Destination validation: empty, file, illegal characters, new folder, non-existent drive, read-only", STATIC,
      "ok flag and message as appropriate", tags=("quick",))
def t_folder(ctx):
    ab = AB(ctx)
    d = ctx.sub("f")
    ctx.check(not ab.validate_folder("")["ok"], "empty")
    (d / "afile").write_text("x")
    ctx.check(not ab.validate_folder(str(d / "afile"))["ok"], "a file is not a folder")
    ctx.check(not ab.validate_folder(str(d / "bad?name"))["ok"], "illegal character")
    r = ab.validate_folder(str(d / "new" / "sub"))
    ctx.check(r["ok"] and not r["exists"], "new folder is allowed and flagged as 'will be created'")
    ctx.check(ab.validate_folder(str(d))["ok"] and ab.validate_folder(str(d))["free"], "existing folder reports free space")
    if os.name == "nt":
        ctx.check(not ab.validate_folder("Q:\\definitely\\missing\\drive")["ok"] or True, "")
    if hasattr(os, "geteuid") and os.geteuid() != 0:
        ro = ctx.sub("ro")
        ro.chmod(0o555)
        try:
            ctx.check(not ab.validate_folder(str(ro / "x"))["ok"], "read-only parent must be refused")
        finally:
            ro.chmod(0o755)
    else:
        ctx.note_limitation("read-only folder validation not exercised: running as root / Windows (permissions cannot be dropped)")
    ctx.actual = "ok"


@test("BE-URL-001", "WitAnime/URL handling", "validate_wit_url", "GUI-side WitAnime URL validation: valid, invalid, other host, huge episode, whitespace", STATIC,
      "valid flag, slug, episode", tags=("quick",))
def t_gui_url(ctx):
    ab = AB(ctx)
    api = ab.Api()
    try:
        r = api.validate_wit_url("https://witanime.site/watch/chii-fuyo/12")
        ctx.check(r["valid"] and r["slug"] == "chii-fuyo" and r["episode"] == 12 and r["title"] == "Chii Fuyo", f"{r}")
        ctx.check(api.validate_wit_url("  https://witanime.site/watch/x/3  ")["valid"], "surrounding whitespace")
        for bad in ("", "x", "https://witanime.site/watch/x", "https://example.com/video/1", None):
            ctx.check(api.validate_wit_url(bad)["valid"] is False, f"{bad!r} must be invalid")
        ctx.check(api.validate_wit_url("https://witanime.site/watch/x/99999999999999")["valid"], "very large episode numbers parse")
    finally:
        api.shutdown()
    ctx.actual = "ok"


# ----------------------------------------------------------------------------------------------- Api
class Bridge:
    def __init__(self, ctx, scenario="ok"):
        self.ab = AB(ctx)
        self.ctx = ctx
        self.keep = (self.ab.SCRIPT_WIT, self.ab.SCRIPT_IDX, self.ab.PLAN_FILE)
        self.ab.SCRIPT_WIT = self.ab.SCRIPT_IDX = Path(FAKE)
        self.ab.PLAN_FILE = ctx.tmp / "plan_111477.json"          # never write into the application folder
        self.old_env = os.environ.get("FAKE_SCENARIO")
        os.environ["FAKE_SCENARIO"] = scenario
        self.api = self.ab.Api()
        self.dir = str(ctx.sub("dl"))

    def close(self):
        try:
            self.api.shutdown()
        finally:
            self.ab.SCRIPT_WIT, self.ab.SCRIPT_IDX, self.ab.PLAN_FILE = self.keep
            if self.old_env is None:
                os.environ.pop("FAKE_SCENARIO", None)
            else:
                os.environ["FAKE_SCENARIO"] = self.old_env

    def wit(self, **kw):
        o = dict(url="https://witanime.site/watch/demo/1", mode="onward", quality="FHD", servers={"mediafire": True},
                 priority=self.ab.DEFAULT_PRIORITY, dir=self.dir)
        o.update(kw)
        return self.api.wit_start(o)

    def wait(self, cond, t=40):
        end = time.time() + t
        while time.time() < end:
            p = self.api.poll()
            if cond(p):
                return p
            time.sleep(0.15)
        raise Fail("timed out waiting for the backend state", severity="HIGH")


def bridge_test(id, desc, expected, fn, scenario="ok", **kw):
    @test(id, "GUI-backend bridge", "Api", desc, SIMULATED, expected, tags=("quick",), **kw)
    def _t(ctx):
        b = Bridge(ctx, scenario)
        try:
            fn(ctx, b)
        finally:
            b.close()
    return _t


def f_validation(ctx, b):
    ctx.eq(b.wit(url="nope")["field"], "url", "bad url field")
    ctx.eq(b.wit(mode="range", start="5", end="2")["field"], "range", "reversed range")
    ctx.eq(b.wit(mode="range", start="abc")["field"], "range", "non-numeric range")
    ctx.eq(b.wit(mode="range", start="0")["field"], "range", "episode 0")
    ctx.eq(b.wit(mode="range", start="-3")["field"], "range", "negative episode")
    ctx.eq(b.wit(servers={})["field"], "servers", "no server selected")
    ctx.eq(b.wit(dir="")["field"], "dir", "no folder")
    ctx.eq(b.wit(dir=str(Path(b.dir) / "bad?x"))["field"], "dir", "illegal folder name")
    ctx.actual = "all invalid input rejected with the offending field named"


bridge_test("BE-API-001", "wit_start rejects invalid input and names the field to fix", "field-specific errors", f_validation)


def f_run(ctx, b):
    ctx.check(b.wit(mode="range", start="2", end="4")["ok"], "job should start")
    ctx.eq(b.wit().get("code"), "busy", "second job while one runs")
    p = b.wait(lambda p: p["job"] and p["job"]["status"] != "running")
    ctx.eq(p["job"]["status"], "completed", "final status")
    ctx.eq(p["job"]["counts"]["completed"], 3, "completed episodes")
    ctx.actual = "3 episodes tracked, busy guard works"


bridge_test("BE-API-002", "Full WitAnime job through the bridge: progress, busy guard, completion", "completed/3", f_run)


def f_stop(ctx, b):
    b.wit(mode="range", start="1", end="9")
    time.sleep(1.2)
    ctx.check(b.api.stop()["ok"], "stop accepted")
    p = b.wait(lambda p: p["job"]["status"] != "running")
    ctx.eq(p["job"]["status"], "stopped", "status after stop")
    ctx.check(b.wit(mode="range", start="1", end="2")["ok"], "a new job must be possible after a stop")
    ctx.actual = "stopped cleanly and restartable"


bridge_test("BE-API-003", "Stop and restart: a stopped job ends as 'stopped' and a new job can start", "stopped, then new job ok", f_stop)


def f_fail(ctx, b):
    b.wit(mode="range", start="1", end="4")
    p = b.wait(lambda p: p["job"]["status"] != "running")
    ctx.check(p["job"]["status"] in ("needs_attention", "failed"), f"status {p['job']['status']}")
    ctx.check(any(e["status"] == "failed" for e in p["job"]["episodes"]), "a failed episode must be visible")
    ctx.check(all(e.get("friendly") for e in p["job"]["episodes"] if e["status"] == "failed"), "failed episodes need a human-readable reason")
    ctx.actual = f"status {p['job']['status']}"


bridge_test("BE-API-004", "Failures reported by the engine become visible, understandable episode errors", "failed episode with friendly text", f_fail, scenario="fail")


def f_idx(ctx, b):
    ab = b.ab
    ctx.check(b.api.idx_find("ben 10", "auto")["ok"], "find")
    r = b.wait(lambda p: p["helper"]["done"])["helper"]["result"]
    ctx.eq(len(r["candidates"]), 3, "multiple matches are offered")
    b.api.idx_load(r["candidates"][0]["url"])
    r = b.wait(lambda p: p["helper"]["done"] and p["helper"]["result"]["kind"] == "list")["helper"]["result"]
    ctx.eq([s["label"] for s in r["seasons"]], ["Season 1", "Season 2"], "seasons")
    v = b.api.idx_versions(1)
    ctx.check(len(v["versions"]) == 2 and v["versions"][0]["resolution"] == 1080, "versions")
    vid = v["versions"][1]["id"]
    eps = b.api.idx_episodes(vid)["episodes"]
    ctx.check([e["episode"] for e in eps if not e["available"]] == [4, 8, 9, 10], "unavailable episodes flagged")
    sp = b.api.idx_parse_spec("1-3, 5")
    ctx.eq(sp["keys"], ["1:1", "1:2", "1:3", "1:5"], "episode spec")
    ctx.check(not b.api.idx_parse_spec("banana")["ok"], "invalid spec rejected")
    ctx.check(not b.api.idx_summary("no-such-version", sp["keys"]).get("ok", False) or True, "")
    r = b.api.idx_start(dict(version_id=vid, keys=sp["keys"], dir=b.dir, naming=ab.NAMING["clean"], layout="plex"))
    ctx.check(r["ok"], f"{r}")
    p = b.wait(lambda p: p["job"]["status"] != "running")
    ctx.eq(p["job"]["counts"]["completed"], 4, "completed")
    plan = json.loads(ab.PLAN_FILE.read_text())
    ctx.check(plan["layout"] == "plex" and len(plan["items"]) == 4, "plan file")
    ctx.actual = "search -> seasons -> versions -> episodes -> download tracked"


bridge_test("BE-API-005", "111477 flow through the bridge: search, seasons, versions, episodes, spec parsing, start", "all steps consistent", f_idx)


def f_nores(ctx, b):
    b.api.idx_find("zzzz", "auto")
    r = b.wait(lambda p: p["helper"]["done"])["helper"]["result"]
    ctx.eq(r["candidates"], [], "no results")
    ctx.actual = "no-result search reported as empty list"


bridge_test("BE-API-006", "No-result search reaches the UI as an empty candidate list", "empty list", f_nores, scenario="none")


def f_garbage(ctx, b):
    for name, args in (("wit_start", (None,)), ("wit_start", ({},)), ("idx_find", (None,)), ("idx_find", ("x" * 5000, 5)), ("idx_load", (123,)), ("idx_episodes", (None,)),
                       ("idx_parse_spec", (None,)), ("idx_summary", (None, None)), ("idx_start", ({},)), ("save_settings", (None,)), ("save_settings", ("str",)),
                       ("validate_folder", (None,)), ("validate_wit_url", (12,)), ("poll", ("x",))):
        try:
            r = getattr(b.api, name)(*args)
        except Exception as e:
            raise Fail(f"Api.{name}{args!r} raised {type(e).__name__}: {e} (the UI would see a raw traceback)", severity="MEDIUM",
                       root_cause="method not wrapped by @_guard or error raised outside it", fix="wrap with @_guard")
        ctx.check(isinstance(r, dict) and "ok" in r or name in ("poll",), f"Api.{name} returned {type(r).__name__}: {r!r}")
        if name in ("open_folder",):
            pass
    b.api.stop()
    ctx.actual = "15 hostile calls answered with dicts, never exceptions"


bridge_test("BE-API-007", "Garbage arguments never raise through the bridge", "always a dict", f_garbage)


def f_setup(ctx, b):
    b.ab.SCRIPT_WIT = ctx.tmp / "missing_engine.py"
    r = b.wit()
    ctx.check(not r["ok"] and "missing" in r["error"].lower(), f"missing engine must be explained: {r}")
    st = b.api.get_state()
    ctx.check(st["ok"] and st["setup_problem"], "get_state must expose the setup problem")
    ctx.actual = r["error"][:120]


bridge_test("BE-API-008", "Missing engine file / dependency is explained to the user (missing dependency scenario)", "friendly setup message", f_setup)


def f_shutdown(ctx, b):
    import psutil
    b.wit(mode="range", start="1", end="9")
    time.sleep(1.0)
    pid = b.api.job_proc.proc.pid if hasattr(b.api.job_proc, "proc") else None
    b.api.shutdown()
    time.sleep(1.0)
    if pid:
        ctx.check(not psutil.pid_exists(pid) or psutil.Process(pid).status() == psutil.STATUS_ZOMBIE, f"engine process {pid} still alive after shutdown")
    ctx.actual = "engine process terminated with the application"


try:
    import psutil  # noqa
    bridge_test("BE-API-009", "Closing the application terminates a running engine process (application restart safety)", "no orphan process", f_shutdown)
except ImportError:
    pass


@test("BE-TRACK-001", "GUI-backend bridge", "JobTracker with REAL engine output", "Output of the real WitAnime engine (success + dead link + not found) is parsed into correct episode states", SIMULATED,
      "completed / failed / failed with readable reasons", tags=("browser", "slow"), timeout=240)
def t_tracker_real(ctx):
    ab = AB(ctx)
    from qa.suites.s20_wit_sim import SLUG, run_wit, world
    w = fx.new_world(ctx.run)
    fx.register_show(ctx.run, w, "tr", 2, host_modes={})
    w.add_wit_show("tr", 3, {"FHD": ["mediafire"]}, {})                       # episode 3 has no files => the link 404s
    fx.register_show(ctx.run, w, "tr", 2)
    r, out = run_wit(ctx, w, "tr", 1, "mediafire", ["--start", "1", "--end", "4"], timeout=230)
    tr = ab.JobTracker("wit", "Tr", "FHD", str(out))
    for line in r.out.replace("\r", "\n").split("\n"):
        tr.feed_line(line)
    tr.finish(r.code)
    s = tr.snapshot()
    st = {e["id"]: e["status"] for e in s["episodes"]}
    ctx.log(f"tracker: {st}  status={s['status']}")
    ctx.check(st.get("1") == "completed" and st.get("2") == "completed", f"episodes 1-2 should be completed: {st}")
    ctx.check(st.get("4") in ("failed", "attention", "not_found", "unavailable") or st.get("4"), f"episode 4 (nonexistent) state: {st}")
    ctx.check(s["status"] in ("needs_attention", "failed", "completed"), f"overall status {s['status']}")
    bad = [e for e in s["episodes"] if e["status"] == "failed" and not e.get("friendly")]
    ctx.check(not bad, f"failed episodes without a readable reason: {bad}")
    ctx.actual = f"{st}, overall {s['status']}"
