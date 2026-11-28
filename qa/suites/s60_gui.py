"""GUI automation (Playwright) of the REAL front-end (ui/) served by the application's own dev_server.py, talking to the REAL Api class.
Engines are replaced by the application's own tests/fake_engine.py so that GUI behaviour is tested deterministically.
Not testable here: the native pywebview/WebView2 window itself (Windows only) - reported in the inventory."""
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

from qa import fixtures as fx
from qa.core import SIMULATED, Fail, kill_tree, test, ROOT

FAKE = str(ROOT / "tests" / "fake_engine.py")


class Gui:
    def __init__(self, ctx, scenario="ok", viewport=(1100, 800)):
        for m in ("flask", "playwright"):
            if __import__("importlib.util").util.find_spec(m) is None:
                ctx.blocked(f"python package '{m}' not installed (pip install {m})")
        self.ctx = ctx
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        self.port = s.getsockname()[1]
        s.close()
        self.settings = ctx.sub("gui_settings") / "settings.json"
        self.dl = ctx.sub("gui_dl")
        env = {**os.environ, **ctx.run.env, "WITDL_SETTINGS": str(self.settings), "WITDL_ENGINE_WIT": FAKE, "WITDL_ENGINE_IDX": FAKE,
               "FAKE_SCENARIO": scenario, "PYTHONDONTWRITEBYTECODE": "1"}
        self.proc = subprocess.Popen([sys.executable, str(ROOT / "dev_server.py"), str(self.port)], cwd=str(ctx.sub("gui_cwd")), env=env,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        from playwright.sync_api import sync_playwright
        self.pw = sync_playwright().start()
        args = ["--no-sandbox"] if hasattr(os, "geteuid") and os.geteuid() == 0 else []
        self.browser = self.pw.chromium.launch(args=args)
        self.page = self.browser.new_page(viewport={"width": viewport[0], "height": viewport[1]})
        self.errors = []
        self.page.on("console", lambda m: self.errors.append(m.text) if m.type == "error" else None)
        self.page.on("pageerror", lambda e: self.errors.append("pageerror: " + str(e)))
        for _ in range(50):
            try:
                self.page.goto(f"http://127.0.0.1:{self.port}/", timeout=3000)
                break
            except Exception:
                time.sleep(0.2)
        else:
            raise Fail("dev_server.py did not start", origin="test-environment")
        self.page.wait_for_selector("#startBtn", timeout=10000)
        self.page.wait_for_timeout(800)

    def close(self):
        for f in (lambda: self.browser.close(), lambda: self.pw.stop(), lambda: kill_tree(self.proc)):
            try:
                f()
            except Exception:
                pass

    def shot(self, name):
        self.ctx.shot(self.page, name)

    def nav(self, label):
        self.page.get_by_role("button", name=label).first.click()
        self.page.wait_for_timeout(400)

    def open_link_box(self):
        # the link field lives inside a collapsed <details id="witLinkBox"> until a valid link is saved: open it like a user would
        self.page.evaluate("() => { const d = document.querySelector('#witLinkBox'); if (d) d.open = true; }")

    def fill_wit(self, url="https://witanime.site/watch/demo-anime/1"):
        self.open_link_box()
        self.page.fill("#witUrl", url)
        self.page.fill("#destPath", str(self.dl))
        self.page.wait_for_timeout(700)


def gui_test(id, desc, expected, fn, scenario="ok", **kw):
    @test(id, "GUI", kw.pop("feature", "front-end"), desc, SIMULATED, expected, tags=("gui", "browser", "slow"), timeout=kw.pop("timeout", 120), **kw)
    def _t(ctx):
        g = Gui(ctx, scenario)
        try:
            fn(ctx, g)
            g.shot("end")
        except Exception:
            g.shot("failure")
            raise
        finally:
            g.close()
    return _t


def f_load(ctx, g):
    ctx.check(not g.errors, f"console/page errors while loading: {g.errors}")
    for label in ("New Download", "Downloads", "Settings"):
        ctx.check(g.page.get_by_role("button", name=label).count() >= 1, f"navigation button {label!r} missing")
    ctx.check(g.page.is_visible("#startBtn"), "start button not visible")
    g.shot("home")
    ctx.actual = "loaded without errors; all navigation present"


gui_test("GUI-001", "Application screen loads without JavaScript errors and shows the main navigation", "no errors", f_load, severity="HIGH")


def f_nav(ctx, g):
    for label, sel in (("Downloads", "#view-downloads"), ("Settings", "#view-settings"), ("New Download", "#view-new")):
        g.nav(label)
        ctx.check(g.page.is_visible(sel), f"{label}: view {sel} not shown")
        g.shot("nav_" + label.replace(" ", "_"))
    g.page.get_by_role("button", name="Help & About").click()
    g.page.wait_for_timeout(500)
    ctx.check(g.page.is_visible("#helpDlg"), "help dialog did not open")
    g.shot("help")
    g.page.click("#helpClose")
    g.page.wait_for_timeout(300)
    ctx.check(not g.page.is_visible("#helpDlg"), "help dialog did not close")
    ctx.check(not g.errors, f"errors: {g.errors}")
    ctx.actual = "all views and the help dialog open and close"


gui_test("GUI-002", "Navigation between New Download / Downloads / Settings and the Help dialog", "each view appears", f_nav)


def f_url(ctx, g):
    g.open_link_box()
    g.page.fill("#witUrl", "nope")
    g.page.wait_for_timeout(600)
    bad = g.page.inner_text("#witUrlFb")
    ctx.check("link" in bad.lower() and "witanime" in bad.lower(), f"invalid URL feedback unclear: {bad!r}")
    g.shot("invalid_url")
    ctx.check(g.page.is_disabled("#startBtn"), "Start must be disabled for an invalid link")
    why = g.page.inner_text("#why").strip()
    ctx.check(why != "", "a disabled Start button must say why")
    ctx.check(not g.page.is_visible("#view-downloads"), "no download may be open")
    g.page.fill("#witUrl", "https://witanime.site/watch/demo-anime/3")
    g.page.wait_for_timeout(600)
    ok = g.page.inner_text("#witUrlFb")
    ctx.check("recognized" in ok.lower() and "Demo Anime" in ok and "3" in ok, f"valid URL feedback: {ok!r}")
    ctx.actual = f"invalid: {bad[:60]!r}; valid: {ok[:60]!r}"


gui_test("GUI-003", "URL input: invalid link is explained, valid link is recognised (title + episode)", "clear feedback", f_url, feature="WitAnime URL input")


def f_range(ctx, g):
    g.fill_wit()
    modes = g.page.locator("#witMode button, #witMode [role=radio], #witMode label")
    ctx.check(modes.count() >= 2, f"episode mode choices not found ({modes.count()})")
    modes.nth(1).click()
    g.page.wait_for_timeout(400)
    ctx.check(g.page.is_visible("#witRange"), "range inputs did not appear in range mode")
    g.page.fill("#witFrom", "5")
    g.page.fill("#witTo", "2")
    g.page.wait_for_timeout(600)
    msg = g.page.inner_text("#witRangeFb")
    ctx.check(msg.strip() != "", "reversed range (5 -> 2) shows no message")
    g.shot("reversed_range")
    ctx.check(g.page.is_disabled("#startBtn"), "Start must be disabled for a reversed range")
    ctx.check(g.page.inner_text("#why").strip() != "", "a disabled Start button must say why")
    ctx.eq(g.page.get_attribute("#witFrom", "type"), "number", "the 'From' field is a numeric input (letters cannot be typed)")
    ctx.actual = f"reversed range message: {msg.strip()[:80]!r}"


gui_test("GUI-004", "Episode range input: reversed range is flagged and blocks Start", "message shown, no job started", f_range, feature="Episode selection")


def f_job(ctx, g):
    g.fill_wit()
    g.page.evaluate("""() => { window.__gaps = []; let last = performance.now();
        const tick = t => { window.__gaps.push(t - last); last = t; requestAnimationFrame(tick); }; requestAnimationFrame(tick); }""")
    g.page.click("#startBtn")
    g.page.wait_for_selector("#view-downloads", state="visible", timeout=10000)
    t0 = time.time()
    seen_running = False
    while time.time() - t0 < 60:
        txt = g.page.inner_text("#dlPage")
        seen_running |= "Stop" in txt and "Remaining" in txt
        if "Downloads\n" and ("All done" in txt or "Completed" in txt and "Remaining\n0" in txt.replace("\n \n", "\n")):
            pass
        done = g.page.evaluate("() => window.pywebview.api.poll().then(p => p.job && p.job.status)")
        if done and done != "running":
            break
        g.page.wait_for_timeout(500)
    g.page.wait_for_timeout(800)
    g.shot("job_running_done")
    gaps = g.page.evaluate("() => window.__gaps")
    worst = max(gaps) if gaps else 0
    ctx.perf("GUI worst frame gap during a download job", worst / 1000, "1 job / 4 episodes")
    ctx.check(seen_running, "the UI never showed a running download")
    ctx.check(worst < 1000, f"the GUI froze for {worst:.0f} ms while a download was running", severity="HIGH",
              root_cause="long synchronous work on the UI thread", fix="move polling/parsing off the main thread")
    final = g.page.inner_text("#dlPage")
    ctx.check("Downloaded" in final or "Completed" in final, f"no completed episodes shown: {final[:200]!r}")
    ctx.check(not g.errors, f"JS errors during the job: {g.errors}")
    ctx.actual = f"job finished; worst frame gap {worst:.0f} ms over {len(gaps)} frames"


gui_test("GUI-005", "Start a download from the form: progress is shown, completion is shown, the UI stays responsive", "completed, no freeze", f_job, feature="Download progress", timeout=150)


def f_stop(ctx, g):
    g.fill_wit()
    g.page.get_by_role("button", name="Range").first.click() if g.page.get_by_role("button", name="Range").count() else None
    g.page.click("#startBtn")
    g.page.wait_for_selector("#view-downloads", state="visible", timeout=10000)
    g.page.wait_for_timeout(1500)
    g.page.get_by_role("button", name="Stop").first.click()
    g.page.wait_for_timeout(800)
    dlg = g.page.locator("#dlg[open] #dlgYes")
    if dlg.count():
        g.shot("stop_confirm")
        dlg.click()
    t0 = time.time()
    st = None
    while time.time() - t0 < 30:
        st = g.page.evaluate("() => window.pywebview.api.poll().then(p => p.job && p.job.status)")
        if st and st != "running":
            break
        g.page.wait_for_timeout(400)
    ctx.eq(st, "stopped", "job status after pressing Stop in the UI")
    ctx.actual = "Stop pressed in the UI -> job stopped"


gui_test("GUI-006", "Stop button (with confirmation dialog if shown) stops the running download", "status stopped", f_stop, feature="Stop and recovery", timeout=120)


def f_fail(ctx, g):
    g.fill_wit()
    g.page.click("#startBtn")
    g.page.wait_for_selector("#view-downloads", state="visible", timeout=10000)
    t0 = time.time()
    while time.time() - t0 < 60:
        st = g.page.evaluate("() => window.pywebview.api.poll().then(p => p.job && p.job.status)")
        if st and st != "running":
            break
        g.page.wait_for_timeout(500)
    g.page.wait_for_timeout(800)
    txt = g.page.inner_text("#dlPage")
    g.shot("failure_state")
    ctx.check("Need attention" in txt, f"failed episode not surfaced: {txt[:300]!r}")
    ctx.check(any(w in txt.lower() for w in ("refused", "failed", "could not", "removed", "went wrong", "attention")), "no human-readable failure reason in the UI")
    ctx.check(not g.errors, f"JS errors: {g.errors}")
    ctx.actual = "engine failure shown to the user"


gui_test("GUI-007", "A failing engine is reflected in the Downloads view with 'Need attention'", "failure visible and explained", f_fail, scenario="fail", feature="Error handling", timeout=120)


def f_settings(ctx, g):
    g.fill_wit()
    g.page.wait_for_timeout(1200)
    saved = json.loads(g.settings.read_text()) if g.settings.exists() else {}
    ctx.check(saved.get("url", "").endswith("/demo-anime/1") and saved.get("dir") == str(g.dl), f"form values were not saved to settings.json: {saved.get('url')} {saved.get('dir')}")
    g.page.reload()
    g.page.wait_for_selector("#startBtn")
    g.page.wait_for_timeout(1000)
    ctx.eq(g.page.input_value("#witUrl"), "https://witanime.site/watch/demo-anime/1", "URL after reload (restart)")
    ctx.eq(g.page.input_value("#destPath"), str(g.dl), "folder after reload")
    g.nav("Settings")
    g.shot("settings")
    ctx.check(g.page.is_visible("#setPage"), "settings page")
    ctx.actual = "form state persisted to the isolated settings file and restored after reload"


gui_test("GUI-008", "Settings persistence: values typed in the form are saved and restored after a reload", "restored", f_settings, feature="Settings persistence")


def f_idx(ctx, g):
    g.page.locator(".source[data-source=idx]").click()
    g.page.wait_for_timeout(500)
    ctx.check(g.page.is_visible("#idxPanel") and not g.page.is_visible("#witPanel"), "111477 panel not shown after choosing the source")
    g.shot("idx_panel")
    g.page.fill("#idxQuery", "ben 10")
    g.page.click("#idxFind")
    # the UI is TMDB-first now: a typed title searches TMDB (no token in the test -> a 'did not work' panel). The folder-name search that
    # this test exercises is reached through the explicit "search the site's folder names" action, exactly as a user would.
    g.page.wait_for_selector("#idxResults [data-act=idxclassic]", timeout=20000)
    g.page.locator("#idxResults [data-act=idxclassic]").first.click()
    g.page.wait_for_selector("#idxResults button.result", timeout=20000)
    n = g.page.locator("#idxResults button.result").count()
    ctx.check(n >= 2, f"multiple matches expected from the fake engine, UI shows {n} button(s)")
    g.shot("idx_results")
    g.page.locator("#idxResults button.result").first.click()
    g.page.locator("#idxResults [data-act=canduse]").click()
    g.page.wait_for_selector("#idxLoaded", state="visible", timeout=30000)
    g.page.wait_for_timeout(800)
    ctx.check(g.page.locator("#idxVersions button, #idxVersions [role=radio]").count() >= 2, "versions list not shown")
    g.shot("idx_versions")
    g.page.locator("#idxVersions button, #idxVersions [role=radio]").first.click()
    g.page.wait_for_timeout(1000)
    ctx.check(g.page.inner_text("#idxEpisodes").strip() != "", "episodes area empty after choosing a version")
    g.shot("idx_episodes")
    ctx.check(not g.errors, f"JS errors: {g.errors}")
    ctx.actual = f"search -> {n} candidates -> show loaded -> versions -> episodes visible"


gui_test("GUI-009", "111477 flow in the real UI: switch source, search, pick a show, see seasons/versions/episodes", "each step visible", f_idx, scenario="multi", feature="111477 UI", timeout=150)


def f_nores(ctx, g):
    g.page.locator(".source[data-source=idx]").click()
    g.page.fill("#idxQuery", "zzzz")
    g.page.click("#idxFind")
    g.page.wait_for_timeout(3500)
    fb = g.page.inner_text("#idxFindFb") + " " + g.page.inner_text("#idxResults")
    ctx.check(any(w in fb.lower() for w in ("no ", "nothing", "not find", "try")), f"no-result search shows nothing useful: {fb!r}")
    g.shot("no_results")
    ctx.actual = fb.strip()[:100]


gui_test("GUI-010", "111477 search without results shows a helpful message", "message shown", f_nores, scenario="none", feature="111477 UI")


def f_resp(ctx, g):
    """Small window / narrow layout and rapid interaction do not break the UI."""
    g.page.set_viewport_size({"width": 520, "height": 800})
    g.page.wait_for_timeout(400)
    g.shot("narrow")
    for _ in range(5):
        for k in ("settings", "downloads", "new"):
            g.page.locator(f"[data-nav={k}]").click()
            g.page.wait_for_timeout(120)
    ctx.check(g.page.is_visible("#startBtn"), "start button lost in a narrow window")
    ctx.check(not g.errors, f"errors after rapid navigation: {g.errors}")
    nameless = [k for k in ("new", "downloads", "settings") if not (g.page.locator(f"[data-nav={k}]").get_attribute("aria-label") or g.page.locator(f"[data-nav={k}]").get_attribute("title")
                or g.page.locator(f"[data-nav={k}] span.t").is_visible())]
    ctx.actual = f"narrow window + rapid navigation fine; icon-only nav buttons without accessible name: {nameless}"
    ctx.check(not nameless, f"at <=900px the navigation shows icons only and the buttons {nameless} have no aria-label/title (screen readers and automation cannot name them)",
              severity="LOW", origin="application", root_cause="styles.css hides `.nav button span.t` below 900px and the buttons have no aria-label/title",
              fix='add aria-label="New Download" etc. (or title=) to the <button data-nav> elements in ui/index.html')


gui_test("GUI-011", "Narrow window and rapid navigation do not break the UI", "no errors", f_resp, feature="Layout")


def f_savefail(ctx, g):
    """T-SET-001: when settings.json cannot be written the person is told, instead of believing the change was saved."""
    import shutil
    g.open_link_box()
    g.page.fill("#witUrl", "https://witanime.site/watch/demo-anime/1")      # normal save first: no error toast
    g.page.wait_for_timeout(1000)
    ctx.check(g.page.locator(".toast.err").count() == 0, "an error toast appeared although saving works")
    shutil.rmtree(g.settings.parent)                                         # make the next write fail (missing folder)
    g.page.fill("#witUrl", "https://witanime.site/watch/demo-anime/2")
    g.page.wait_for_selector(".toast.err", timeout=8000)
    txt = g.page.inner_text(".toast.err")
    ctx.check("not saved" in txt.lower(), f"toast does not say the settings were not saved: {txt!r}")
    ctx.check(str(g.settings.parent) not in txt, "the toast leaks the settings folder path")
    g.shot("settings_not_saved")
    ctx.check(not g.errors, f"JS errors: {g.errors}")
    ctx.actual = txt[:90]


gui_test("GUI-012", "Settings write failure is shown to the user (not silently ignored)", "visible 'not saved' message", f_savefail, feature="Settings persistence")
