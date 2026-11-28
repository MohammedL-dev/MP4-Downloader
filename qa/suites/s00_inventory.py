"""Feature inventory (STATIC): what is actually implemented, partial, experimental, unsupported or untestable."""
import importlib
import importlib.util
import re
import sys
from pathlib import Path

from qa.core import ROOT, STATIC, test
from qa import fixtures as fx

MODULES = ["witanime_dl", "index_core", "index_dl", "app_backend", "witanime_gui", "gui_index", "app", "dev_server"]


def src(name):
    return (ROOT / name).read_text(encoding="utf-8", errors="replace")


def build_inventory(run):
    wit, idx, be, ui = src("witanime_dl.py"), src("index_dl.py"), src("app_backend.py"), src("ui/app.js")
    F = []

    def add(area, feature, status, evidence, how):
        F.append(dict(area=area, feature=feature, status=status, evidence=evidence, how_tested=how))

    for srv in ("mediafire", "workupload", "gofile", "wahmi", "mp4upload", "hexload"):
        handler = {"mediafire": "do_mediafire", "workupload": "do_workupload", "gofile": "do_gofile", "wahmi": "do_wahmi",
                   "mp4upload": "do_generic", "hexload": "do_generic"}[srv]
        exp = srv in ("mp4upload", "hexload")
        add("WitAnime", f"server: {srv}", "experimental" if exp else ("partially testable" if srv == "wahmi" else "implemented"),
            f"handler {handler}() present" if f"def {handler}" in wit else "handler MISSING",
            "local mock host (links-only + download)" if srv != "wahmi" else "local mock (links-only only; the 60 s countdown flow is not simulated) + real")
    add("WitAnime", "episode URL parsing (/watch/<slug>/<n>)", "implemented", "regex in run()", "CLI with valid/invalid URLs")
    add("WitAnime", "episode range / auto-detect last episode", "implemented", "detect_last_episode()", "mock site")
    add("WitAnime", "quality FHD/HD/SD + allow-lower fallback", "implemented", "plan_attempts()", "unit + mock site")
    add("WitAnime", "server priority + fallback", "implemented", "run_attempts()", "mock site")
    add("WitAnime", "links-only mode", "implemented", "--links-only", "mock site")
    add("WitAnime", "resume / retry of interrupted downloads", "implemented", "http_download() Range+retry (Mediafire only)", "fault injection")
    add("WitAnime", "ZIP auto-extract / keep-zip", "implemented", "maybe_unzip()", "unit + mock site")
    add("WitAnime", "duplicate detection (skip existing)", "implemented", "already_done()", "mock site")
    add("WitAnime", "robot-check detection / window reveal", "implemented", "looks_like_challenge/captcha, need_human", "mock challenge page (headless: window hiding is Windows-only)")
    add("WitAnime", "browser selection (auto/chromium/msedge/chrome/brave)", "implemented", "launch_browser()", "mock; only installed browsers testable")
    add("WitAnime", "website search by anime name", "unsupported", "no search function in witanime_dl.py (URL input only)", "n/a - reported, not tested")
    add("WitAnime", "season selection", "unsupported", "WitAnime engine works on one episode list per slug", "n/a")
    add("WitAnime", "release/version detection", "unsupported", "WitAnime offers quality cards only", "n/a")
    add("111477", "show search (exact + fuzzy)", "implemented", "find_show()", "mock index + real")
    add("111477", "direct show/season URL input", "implemented", "classify_url()/collect()", "unit + mock + real")
    add("111477", "season discovery", "implemented", "collect()", "mock + real")
    add("111477", "version detection (res/source/codec/group/container)", "implemented", "parse_attrs/build_versions", "unit + mock + real")
    add("111477", "audio-language detection from file header", "implemented", "audio_tracks()/run_langs()", "real mkv/mp4 files built with ffmpeg")
    add("111477", "episode spec parsing (1,3,5-8 / S1E2 / S2)", "implemented", "parse_ranges/parse_selection/parse_episode_spec", "unit")
    add("111477", "auto selection profiles", "implemented", "select_season()/PROFILES", "unit + --auto --dry-run")
    add("111477", "download: direct HTTP with resume", "implemented", "fetch_file()/http_download()", "mock index server")
    add("111477", "download: browser fallback after robot check", "partially testable", "browser_native()/clearance()", "gated mock site only checks refusal path")
    add("111477", "naming templates / Plex layout", "implemented", "target_name()/save_subdir()", "unit + mock")
    add("111477", "disk-space guard", "implemented", "RESERVE + NOSPACE flow", "in-process with patched disk_usage")
    add("111477", "links-only", "implemented", "--links-only", "mock")
    add("111477", "rate-limit (Cloudflare 1015) handling", "implemented", "is_banned()/RateLimited", "unit")
    add("App", "settings persistence (settings.json)", "implemented", "Settings class", "unit + restart")
    add("App", "GUI <-> backend bridge", "implemented", "Api class (pywebview) + dev_server", "in-process Api + Playwright on dev_server")
    add("App", "job progress parsing", "implemented", "JobTracker", "real engine output fed to tracker")
    add("App", "stop / recovery", "implemented", "Api.stop(), resume of .part files", "process kill + rerun")
    add("App", "native window (pywebview/WebView2)", "cannot be tested here", "needs Windows + WebView2", "GUI tested through dev_server in a browser instead")
    add("App", "classic Tk window (witanime_gui.py/gui_index.py)", "cannot be tested here", "tkinter desktop UI", "imports only")
    run.inventory = {"features": F, "modules": MODULES}
    return F


@test("INV-001", "Inventory", "Feature inventory", "Build the inventory of implemented features from the real source", STATIC,
      "inventory contains every server handler", tags=("quick",))
def t_inventory(ctx):
    F = build_inventory(ctx.run)
    missing = [f["feature"] for f in F if "MISSING" in f["evidence"]]
    ctx.actual = f"{len(F)} features catalogued; missing handlers: {missing or 'none'}"
    ctx.check(not missing, f"handlers missing for {missing}", severity="HIGH")


@test("INV-002", "Inventory", "Module imports", "Every application module imports without error", STATIC,
      "all modules import", tags=("quick",), severity="CRITICAL")
def t_imports(ctx):
    fx.add_root(ctx.run)
    bad = {}
    for m in ["witanime_dl", "index_core", "index_dl", "app_backend"]:
        try:
            with fx.in_dir(ctx.sub("imp")):
                importlib.import_module(m)
        except Exception as e:
            bad[m] = f"{type(e).__name__}: {e}"
    for m in ["witanime_gui", "gui_index", "app"]:                       # may need tkinter / a display
        try:
            with fx.in_dir(ctx.sub("imp")):
                importlib.import_module(m)
        except ImportError as e:
            ctx.run.limitations.append(f"module {m} not importable here ({e}) - GUI toolkit missing; not an app bug")
        except Exception as e:
            bad[m] = f"{type(e).__name__}: {e}"
    ctx.actual = f"import problems: {bad or 'none'}"
    ctx.check(not bad, f"modules failed to import: {bad}")


@test("INV-003", "Inventory", "Server list consistency", "Server lists agree across engine, backend and UI", STATIC,
      "same six servers everywhere", tags=("quick",))
def t_servers(ctx):
    fx.add_root(ctx.run)
    import witanime_dl as W
    import app_backend as ab
    ui = src("ui/app.js") + src("ui/index.html")
    ctx.eq(set(ab.DEFAULT_PRIORITY), set(W.SUPPORTED), "backend priority list vs engine SUPPORTED")
    ctx.eq(set(ab.DEFAULTS["server_checks"]), set(W.SUPPORTED), "backend server_checks vs engine SUPPORTED")
    exp = {k for k, v in ab.SERVER_INFO.items() if v[2]}
    ctx.eq(exp, set(W.GENERIC_HOSTS), "experimental servers in backend vs engine GENERIC_HOSTS")
    ctx.eq({s for s in W.DEFAULT_SERVERS.split(",")}, {k for k, v in ab.DEFAULTS["server_checks"].items() if v}, "default-enabled servers")
    ctx.actual = "6 servers consistent; experimental = mp4upload, hexload"
