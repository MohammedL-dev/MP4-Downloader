#!/usr/bin/env python3
"""
WitAnime batch downloader  (Mediafire, Workupload, Gofile, Wahmi, + experimental Mp4upload / Hexload)

Setup (once):
    pip install playwright requests
    playwright install chromium

Examples:
    python witanime_dl.py https://witanime.site/watch/maou-no-musume-wa-yasashisugiru/1
    python witanime_dl.py <url> --start 1 --end 6 --quality HD
    python witanime_dl.py <url> --servers workupload,mediafire --allow-lower
    python witanime_dl.py <url> --servers wahmi --parallel 4   # Wahmi: 4 episodes count down at once
    python witanime_dl.py <url> --links-only          # only collect links (for Free Download Manager)
    python witanime_dl.py <url> --detailed-log        # write a full debug log + screenshots
    python witanime_dl.py <url> --browser brave       # auto | chromium | msedge | chrome | brave

Wahmi makes you wait ~60 seconds before the download button appears. Instead of sitting through
that wait once per episode, the script opens the Wahmi page of episode 1, leaves that tab counting
down, goes on to episode 2 (and 3, 4 ... up to --parallel), and comes back to each tab the moment
its timer is over.

It never uses your own browser profile: it opens its own browser window (built-in Chromium,
falling back to Edge / Chrome / Brave if needed). If a site shows a robot check, solve it by
hand in that window and the script keeps going. Ad popups are closed automatically.
"""
import argparse
import collections
import datetime
import errno
import os
import queue
import re
import shutil
import sys
import threading
import time
import traceback
import types
import zipfile
from pathlib import Path
from urllib.parse import unquote, urlparse

import requests
from playwright.sync_api import Error as PWError
from playwright.sync_api import TimeoutError as PWTimeout
from playwright.sync_api import sync_playwright

# ----------------------------------------------------------------------------
# Selectors (taken from the saved witanime pages)
# ----------------------------------------------------------------------------
SECTION = "div.overflow-hidden.rounded-xl:has(button[aria-expanded] p.font-medium)"
TOGGLE = "button[aria-expanded]"
QNAME = "button[aria-expanded] p.font-medium"
SERVER_BTNS = "div.flex-wrap button"
MEDIAFIRE_BTN = "a#downloadButton"
WORKUPLOAD_BTN = 'a.btn-prio[href*="/start/"]'
GOFILE_BTN = 'button[data-action="download"]'       # gofile.io/d/<id>  (seen in the saved pages)

QUALITY_ORDER = ["FHD", "HD", "SD"]
SUPPORTED = {"mediafire", "workupload", "gofile", "wahmi", "mp4upload", "hexload"}
DEFAULT_SERVERS = "mediafire,workupload,gofile,wahmi"
TIMER_HOSTS = {"wahmi"}                  # hosts with a countdown: several episodes wait at the same time
GENERIC_HOSTS = {"mp4upload", "hexload"}  # no usable saved page yet -> best-effort handler (experimental)
HOST_LABEL = {"mediafire": "Mediafire", "workupload": "Workupload", "gofile": "Gofile",
              "wahmi": "Wahmi", "mp4upload": "Mp4upload", "hexload": "Hexload"}

DEAD_MARKERS = [
    "blocked for a violation",
    "go any further",
    "invalid or deleted",
    "file not found",
    "has been deleted",
    "has been removed",
    "no longer available",
    "file does not exist",
    "file was removed",
    "page not found",
    "this content does not exist",      # gofile (wording not seen yet - best guess)
    "content not found",
]

CHALLENGE_TITLES = ("just a moment", "attention required", "verify you are human",
                    "checking your browser", "one more step", "security check")

# Sites that only ever serve ad popups (seen in debug logs). Requests to them are blocked.
AD_POPUP_HOSTS = ["sowve.com", "luckypick.top", "viieuvkf.com", "refpa3665.com", "melbet-ma.com"]
AD_ROUTE_RE = re.compile(r"^https?://([^/]*\.)?(" + "|".join(re.escape(h) for h in AD_POPUP_HOSTS) + r")(:\d+)?/")

LOG_HOSTS = ("witanime.site", "mediafire.com", "workupload.com", "gofile", "mp4upload", "wahmi", "hexload")

BROWSER_DEFAULT_ORDER = ["chromium", "msedge", "chrome", "brave"]
BROWSER_LABEL = {"chromium": "built-in Chromium", "msedge": "Microsoft Edge",
                 "chrome": "Google Chrome", "brave": "Brave"}

PROFILE_ROOT = os.environ.get("WITDL_PROFILE_WIT") or "browser_profile"   # per-user browser profile

# Shared state
G = types.SimpleNamespace(ctx=None, main=None, args=None,
                          popups={},           # page -> when we first saw it (ad windows are closed after a short grace period)
                          hidden_mode=False,   # keep the browser window out of sight?
                          shown=True,          # is the window on-screen right now?
                          forced=False,        # did the user ask to see it (don't auto-hide)?
                          cmds=queue.Queue(),  # "show" / "hide" / "toggle" typed or sent by the window app
                          parked=[],           # Wahmi jobs whose tab is open and counting down
                          pending=collections.deque(),   # work still to do (episodes / "try the next server")
                          results={},          # episode -> (status, detail)
                          out=None, sink=None, downloads=None,
                          status_on=False)     # a one-line "status" is currently printed (see status_line)

HIDE_POS = (-20000, -20000)                    # far outside any monitor
VIS_BOUNDS = {"left": 80, "top": 40, "width": 1280, "height": 820}
HIDE_ARGS = ["--window-position=-20000,-20000", "--window-size=1280,820",
             "--disable-features=CalculateNativeWinOcclusion,Translate,MediaRouter,DialMediaRouteProvider,"
             "AcceptCHFrame,AutoExpandDetailsElement,GlobalMediaControls,LazyFrameLoading,ImprovedCookieControls"]
# resolves only if the page is really "visible" and painting (a minimised/occluded window would not)
HEALTH_JS = """() => new Promise(res => {
  const t = setTimeout(() => res({ok: false, why: 'no animation frame in 1.5s', vis: document.visibilityState}), 1500);
  requestAnimationFrame(() => { clearTimeout(t);
    res({ok: document.visibilityState === 'visible', vis: document.visibilityState}); });
})"""


class BrowserClosed(Exception):
    """The automated browser window was closed (usually by accident)."""


class NonRetryable(Exception):
    """A download problem that retrying will not fix."""


# ---- JavaScript snippets ----------------------------------------------------
BLOCKER_JS = """el => {
  el.scrollIntoView({block: 'center', inline: 'center'});
  const r = el.getBoundingClientRect();
  const x = r.left + r.width / 2, y = r.top + r.height / 2;
  const res = {x: Math.round(x), y: Math.round(y), w: Math.round(r.width), h: Math.round(r.height),
               blocked: false, disabled: !!el.disabled};
  const top = document.elementFromPoint(x, y);
  if (!top) { res.note = 'nothing at that point (outside viewport?)'; return res; }
  if (el === top || el.contains(top)) return res;
  res.blocked = true;
  res.desc = top.tagName + '#' + top.id + '.' + String(top.className).slice(0, 100);
  const html = top.outerHTML.slice(0, 600);
  res.html = html.slice(0, 200);
  res.isCaptcha = /turnstile|captcha|challenge|cloudflare/i.test(html);
  return res;
}"""

OVERLAYS_JS = """() => {
  const out = [], W = innerWidth, H = innerHeight;
  for (const e of document.querySelectorAll('body *')) {
    const s = getComputedStyle(e);
    if (s.position !== 'fixed' && s.position !== 'sticky') continue;
    if (s.display === 'none' || s.visibility === 'hidden') continue;
    const r = e.getBoundingClientRect();
    if (r.width * r.height < 0.05 * W * H) continue;
    out.push(e.tagName + '#' + e.id + '.' + String(e.className).slice(0, 80) + ' z=' + s.zIndex +
             ' ' + Math.round(r.width) + 'x' + Math.round(r.height) + ' pointer-events=' + s.pointerEvents);
    if (out.length >= 12) break;
  }
  return out;
}"""

IFRAMES_JS = "els => els.map(e => (e.src || e.id || '?').slice(0, 120))"


def log(msg=""):
    clear_status()
    print(msg, flush=True)


def status_line(text):
    """One line that is rewritten in place (the window app shows it in its status bar)."""
    G.status_on = True
    print("\r    " + text[:110].ljust(110), end="", flush=True)


def clear_status():
    if G.status_on:
        G.status_on = False
        print("\r" + " " * 116 + "\r", end="", flush=True)


# ----------------------------------------------------------------------------
# Detailed log (only active with --detailed-log)
# ----------------------------------------------------------------------------
class DebugLog:
    def __init__(self):
        self.fh = None
        self.dir = None
        self.n = 0

    @property
    def on(self):
        return self.fh is not None

    def enable(self, folder: Path):
        folder.mkdir(parents=True, exist_ok=True)
        self.dir = folder
        self.fh = open(folder / "debug.log", "w", encoding="utf-8", buffering=1)
        self("debug log started | python " + sys.version.split()[0])

    def __call__(self, msg):
        if self.fh:
            stamp = datetime.datetime.now().strftime("%H:%M:%S.%f")[:-3]
            self.fh.write(f"{stamp}  {msg}\n")

    def snap(self, page, tag):
        if not self.on:
            return
        self.n += 1
        name = f"{self.n:03d}_" + re.sub(r"[^A-Za-z0-9_-]+", "_", tag)
        base = str(self.dir / name)
        try:
            page.screenshot(path=base + ".png", timeout=8000)
        except Exception as e:
            self(f"screenshot failed: {str(e).splitlines()[0]}")
        try:
            Path(base + ".html").write_text(page.content(), encoding="utf-8")
        except Exception as e:
            self(f"html dump failed: {str(e).splitlines()[0]}")
        self(f"snapshot saved: {name}.png / {name}.html  (url={page.url})")


DLOG = DebugLog()


def diagnose(page, tag):
    if not DLOG.on:
        return
    try:
        DLOG(f"[diagnose:{tag}] url={page.url} title={page.title()!r}")
        iframes = page.eval_on_selector_all("iframe", IFRAMES_JS)
        DLOG(f"  sections={page.locator(SECTION).count()} toggles={page.locator(TOGGLE).count()} iframes={iframes}")
        DLOG(f"  big fixed/sticky elements: {page.evaluate(OVERLAYS_JS)}")
        DLOG(f"  visible text: {body_text(page)[:600]!r}")
    except Exception as e:
        DLOG(f"  diagnose failed: {str(e).splitlines()[0]}")
    DLOG.snap(page, tag)


def interesting(url):
    return any(h in url for h in LOG_HOSTS)


def attach_debug_listeners(p):
    if not DLOG.on:
        return

    def on_console(m):
        t = m.text
        if m.type in ("error", "warning") and "Content Security Policy" not in t \
                and "Failed to load resource" not in t:
            DLOG(f"[console.{m.type}] {t[:300]}")

    p.on("console", on_console)
    p.on("pageerror", lambda e: DLOG(f"[pageerror] {str(e)[:300]}"))
    p.on("close", lambda *_: DLOG("[page closed]"))
    p.on("framenavigated", lambda f: DLOG(f"[navigated] {f.url[:200]}") if f == f.page.main_frame else None)
    p.on("response", lambda r: DLOG(f"[http {r.status}] {r.request.method} {r.url[:200]}")
         if r.request.resource_type in ("document", "fetch", "xhr") and interesting(r.url) else None)
    p.on("requestfailed", lambda r: DLOG(f"[request failed] {r.url[:160]} {r.failure}")
         if r.resource_type in ("document", "fetch", "xhr") and interesting(r.url) else None)


# ----------------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------------
def is_closed_error(e):
    t = str(e).lower()
    return any(k in t for k in ("has been closed", "target closed", "browser has been closed",
                                "connection closed", "target page, context or browser"))


def friendly_error(e):
    """Short, human wording for common failures (full text still goes to the debug log)."""
    t = str(e)
    low = t.lower()
    if "err_internet_disconnected" in low or "err_name_not_resolved" in low or "err_network_changed" in low:
        return "No internet connection."
    if "err_connection" in low or "err_timed_out" in low or "timeout" in low and "goto" in low:
        return "The website did not answer (slow or no internet)."
    if is_closed_error(e):
        return "The browser window was closed."
    return t.strip().splitlines()[0] if t.strip() else type(e).__name__


def safe_name(name, fallback="file"):
    """Make a file name that Windows accepts."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name or "").strip(" .")
    if not name:
        name = fallback
    if len(name) > 150:
        stem, dot, ext = name.rpartition(".")
        name = (stem[:140] + "." + ext) if dot and 0 < len(ext) <= 8 else name[:150]
    if re.match(r"^(con|prn|aux|nul|com\d|lpt\d)(\..*)?$", name, re.I):
        name = "_" + name
    return name


def pause(sec, pg=None):
    """
    Sleep that keeps Playwright's event loop running (a plain time.sleep() freezes tab URLs and
    new-tab detection).
    """
    process_cmds()
    reap_ad_popups()
    ms = int(sec * 1000)
    for cand in (pg, G.main):
        if cand is None:
            continue
        try:
            cand.wait_for_timeout(ms)
            reap_ad_popups()
            return
        except Exception:
            continue
    time.sleep(sec)


def body_text(page):
    try:
        return page.inner_text("body", timeout=2000).lower()
    except Exception:
        return ""


def dead_marker(page):
    t = body_text(page)
    for m in DEAD_MARKERS:
        if m in t:
            return m
    return None


def already_done(out: Path, ep: int):
    return any(not p.name.endswith(".part") for p in out.glob(f"E{ep:02d} - *"))


def is_ad_url(url, server=None):
    u = (url or "").lower()
    if u in ("", "about:blank"):
        return False
    if "witanime.site" in u:
        return False
    if server and server in u:
        return False
    return True


# Ad pages like to take over the whole screen (requestFullscreen). The downloader never needs fullscreen,
# so every page and frame in the browser is told that it is not allowed.
NO_FULLSCREEN_JS = """(() => {
  const deny = function () { return Promise.reject(new TypeError('Fullscreen is not allowed')); };
  for (const name of ['requestFullscreen', 'webkitRequestFullscreen', 'webkitRequestFullScreen',
                      'mozRequestFullScreen', 'msRequestFullscreen']) {
    try { Object.defineProperty(Element.prototype, name, {value: deny, configurable: true, writable: true}); } catch (e) {}
  }
  try { Object.defineProperty(Document.prototype, 'fullscreenEnabled', {get: () => false, configurable: true}); } catch (e) {}
  try { Object.defineProperty(Document.prototype, 'webkitFullscreenEnabled', {get: () => false, configurable: true}); } catch (e) {}
})();"""

AD_GRACE_SECONDS = 3          # a new window may still be redirecting to the real page; judge it after this long


def reap_ad_popups():
    """Close ad windows right away instead of waiting for the next clean_ads() checkpoint.

    Runs from pause(), so it also works during long waits (countdowns, downloads). It only closes a window that has
    settled on an address that is neither WitAnime nor one of the file hosts this program uses, so a real download
    page is never touched. Returns how many windows were closed.
    """
    ctx = G.ctx
    if ctx is None:
        return 0
    now, closed = time.time(), 0
    keep = parked_tabs()
    try:
        pages = list(ctx.pages)
    except Exception:
        return 0
    for p in pages:
        try:
            if p is G.main or p in keep or p.is_closed():
                G.popups.pop(p, None)
                continue
            first_seen = G.popups.setdefault(p, now)
            if now - first_seen < AD_GRACE_SECONDS:
                continue
            url = (p.url or "").lower()
            if url in ("", "about:blank") or any(h in url for h in LOG_HOSTS):
                continue
            DLOG(f"closing ad window: {url[:150]}")
            p.close()
            G.popups.pop(p, None)
            closed += 1
        except Exception:
            continue
    if closed:
        focus_page(G.main)
    return closed


def parked_tabs():
    return [j.tab for j in G.parked if j.tab is not None]


def clean_ads(server=None, keep=(), refocus=True):
    """Close every tab that is neither the main tab, a tab we keep, a parked Wahmi tab, nor the wanted host."""
    closed = 0
    keep_all = list(keep) + parked_tabs()
    for p in list(G.ctx.pages):
        if p is G.main or p in keep_all or p.is_closed():
            continue
        if is_ad_url(p.url, server):
            DLOG(f"closing ad tab: {p.url[:150]}")
            try:
                p.close()
                closed += 1
            except Exception:
                pass
    if refocus:
        focus_page(G.main)
    return closed


def close_extra(ctx, keep):
    spared = parked_tabs()
    for p in list(ctx.pages):
        if p is not keep and p not in spared:
            try:
                DLOG(f"closing extra tab: {p.url[:150]}")
                p.close()
            except Exception:
                pass


# ---- hidden browser window ---------------------------------------------------------------
def _win_restore_by_title(title):
    """Windows only, last resort: restore + move the browser window whose title contains `title`
    (it is only used for the robot-check page, whose title is something like 'Just a moment...')."""
    if sys.platform != "win32" or not title:
        return False
    try:
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32
        found = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def cb(hwnd, _):
            n = u.GetWindowTextLengthW(hwnd)
            if n:
                buf = ctypes.create_unicode_buffer(n + 1)
                u.GetWindowTextW(hwnd, buf, n + 1)
                cls = ctypes.create_unicode_buffer(64)
                u.GetClassNameW(hwnd, cls, 64)
                if cls.value.startswith("Chrome_WidgetWin") and title.lower() in buf.value.lower():
                    found.append(hwnd)
            return True

        u.EnumWindows(cb, 0)
        for hwnd in found:
            u.ShowWindow(hwnd, 9)                                  # SW_RESTORE (also un-minimises)
            u.MoveWindow(hwnd, VIS_BOUNDS["left"], VIS_BOUNDS["top"], VIS_BOUNDS["width"], VIS_BOUNDS["height"], True)
            u.SetForegroundWindow(hwnd)
        DLOG(f"win32 restore of {len(found)} window(s) titled '{title[:40]}'")
        return bool(found)
    except Exception as e:
        DLOG(f"win32 restore failed: {e}")
        return False


def set_window(visible):
    """Move the browser window on-screen / far off-screen. True if the browser accepted it."""
    try:
        sess = G.ctx.new_cdp_session(G.main)
    except Exception as e:
        DLOG(f"window control unavailable: {str(e).splitlines()[0]}")
        return False
    try:
        wid = sess.send("Browser.getWindowForTarget")["windowId"]
        left, top = (VIS_BOUNDS["left"], VIS_BOUNDS["top"]) if visible else HIDE_POS
        bounds = {"left": left, "top": top, "width": VIS_BOUNDS["width"], "height": VIS_BOUNDS["height"]}
        # A window that Windows has minimised cannot be restored AND moved in one call:
        # first leave the minimised state (on its own), then place it.
        try:
            sess.send("Browser.setWindowBounds", {"windowId": wid, "bounds": {"windowState": "normal"}})
        except Exception as e:
            DLOG(f"set state normal failed: {str(e).splitlines()[0]}")
        time.sleep(0.25)
        sess.send("Browser.setWindowBounds", {"windowId": wid, "bounds": bounds})
        got = sess.send("Browser.getWindowBounds", {"windowId": wid})["bounds"]
        DLOG(f"window bounds now: {got}")
        if visible and (got.get("windowState") not in (None, "normal") or got.get("left", 0) < -5000):
            DLOG("window did not come back with the browser's own command - trying maximise, then normal")
            for st in ("maximized", "normal"):
                try:
                    sess.send("Browser.setWindowBounds", {"windowId": wid, "bounds": {"windowState": st}})
                except Exception:
                    pass
                time.sleep(0.25)
            try:
                sess.send("Browser.setWindowBounds", {"windowId": wid, "bounds": bounds})
            except Exception:
                pass
            got = sess.send("Browser.getWindowBounds", {"windowId": wid})["bounds"]
            DLOG(f"window bounds after retry: {got}")
            if got.get("windowState") not in (None, "normal") or got.get("left", 0) < -5000:
                try:
                    _win_restore_by_title(G.main.title())
                except Exception:
                    pass
        if not visible and got.get("left", 0) > -5000:
            DLOG("window could not be moved off-screen (position was clamped)")
            return False
        G.shown = visible
        return True
    except Exception as e:
        DLOG(f"window move failed: {str(e).splitlines()[0]}")
        return False
    finally:
        try:
            sess.detach()
        except Exception:
            pass


def window_health(page):
    try:
        r = page.evaluate(HEALTH_JS)
        DLOG(f"window health check: {r}")
        return bool(r.get("ok"))
    except Exception as e:
        DLOG(f"window health check failed: {str(e).splitlines()[0]}")
        return False


def hide_window_initial():
    """Called once after the browser starts: move it away, and make sure the page still works."""
    G.shown = True
    if not G.hidden_mode:
        return
    ok = set_window(False)
    if ok:
        try:
            G.main.wait_for_timeout(500)
        except Exception:
            pass
        ok = window_health(G.main)
        if not ok:
            DLOG("hidden window is not painting/visible -> bringing it back")
            set_window(True)
    if not ok:
        G.hidden_mode, G.shown = False, True
        log("  (This PC does not allow a hidden browser window, so it stays visible. Please leave it alone.)")


def need_human(page, msg):
    """A person is needed (robot check): say so and open the window if it is hidden."""
    log("    " + msg)
    if G.hidden_mode and not G.shown:
        if set_window(True):
            log("    The browser window has been opened for you - please solve it there.")
        focus_page(page)


def after_human():
    """Hide the window again once the person is no longer needed (unless they asked to see it)."""
    if G.hidden_mode and G.shown and not G.forced:
        set_window(False)


def focus_page(page):
    """Bring a tab to the front - but never while the window is hidden (it would steal focus)."""
    if G.hidden_mode and not G.shown:
        return
    try:
        page.bring_to_front()
    except Exception:
        pass


def process_cmds():
    while True:
        try:
            cmd = G.cmds.get_nowait()
        except queue.Empty:
            return
        if cmd in ("show", "hide", "toggle"):
            want = (not G.shown) if cmd == "toggle" else (cmd == "show")
            if set_window(want):
                G.forced = want
                log("[browser window: shown]" if want else "[browser window: hidden]")
            else:
                log("[browser window: cannot be moved on this PC]")


def start_command_reader():
    if sys.stdin is None:
        return

    def reader():
        try:
            for line in sys.stdin:
                c = line.strip().lower()
                if c:
                    G.cmds.put(c)
        except Exception:
            pass

    threading.Thread(target=reader, daemon=True).start()


def looks_like_captcha(page):
    try:
        if page.locator('iframe[src*="challenges.cloudflare"], iframe[src*="recaptcha"], '
                        'iframe[src*="hcaptcha"], iframe[src*="turnstile"]').count():
            return True
    except Exception:
        pass
    t = body_text(page)
    return any(k in t for k in ("verify you are human", "i'm not a robot", "i am not a robot",
                                "not a robot", "press and hold"))


# ---- unzip -------------------------------------------------------------------------------
def maybe_unzip(path, ep, args):
    """
    Unzip a finished download right away. Files go next to the zip as 'E01 - <name>'.
    Returns a short note for the report ('' when there was nothing to do).
    The zip is deleted only after every file was extracted and verified (unless --keep-zip).
    """
    if not path or args.no_unzip:
        return ""
    path = Path(path)
    if not path.exists():
        return ""
    looks_zip = path.suffix.lower() == ".zip"
    if not zipfile.is_zipfile(path):
        return " (could not unzip: not a valid zip file - kept as it is)" if looks_zip else ""
    log("    unzipping ...")
    made, skipped_existing = [], 0
    tmp = None                                           # the extraction .part being written right now (cleaned up on failure)
    try:
        with zipfile.ZipFile(path) as z:
            infos = [i for i in z.infolist() if not i.is_dir()]
            if not infos:
                return " (the zip was empty)"
            if any(i.flag_bits & 0x1 for i in infos):
                return " (could not unzip: the zip needs a password - kept as it is)"
            bad = z.testzip()
            if bad:
                return " (could not unzip: the zip is damaged - kept as it is)"
            for info in infos:
                base = safe_name(Path(info.filename.replace("\\", "/")).name, "file")
                dest = path.parent / f"E{ep:02d} - {base}"
                if dest.exists() and dest.stat().st_size == info.file_size:
                    skipped_existing += 1
                    continue
                n = 2
                while dest.exists():
                    dest = path.parent / f"E{ep:02d} - {Path(base).stem} ({n}){Path(base).suffix}"
                    n += 1
                tmp = dest.with_name(dest.name + ".part")
                with z.open(info) as src, open(tmp, "wb") as dst:
                    shutil.copyfileobj(src, dst, 1 << 20)
                if tmp.stat().st_size != info.file_size:
                    raise IOError("extracted size does not match")
                tmp.replace(dest)
                tmp = None
                made.append(dest.name)
    except NotImplementedError:
        return " (could not unzip: unsupported zip type - kept as it is)"
    except (zipfile.BadZipFile, RuntimeError, OSError) as e:
        DLOG("unzip failed:\n" + traceback.format_exc())
        if tmp is not None:                              # the half-written file of the failed extraction
            try:
                tmp.unlink()
            except OSError:
                pass
        for n in made:                                   # remove half-done results
            try:
                (path.parent / n).unlink()
            except OSError:
                pass
        why = "not enough free disk space" if (isinstance(e, OSError) and e.errno == errno.ENOSPC) \
            else friendly_error(e)
        return f" (could not unzip: {why} - kept the zip)"
    if not args.keep_zip:
        try:
            path.unlink()
        except OSError:
            pass
    names = made or ["(already unzipped)"]
    more = f" +{len(names) - 2} more" if len(names) > 2 else ""
    return " -> unzipped: " + ", ".join(names[:2]) + more


def check_internet(origin):
    for url in (origin, "https://www.google.com"):
        try:
            requests.head(url, timeout=10, allow_redirects=False)
            return True
        except requests.RequestException:
            continue
    return False


MIN_SIZE_RATIO = 0.9     # a finished file smaller than this share of the expected size is not the video


def _promote(tmp: Path, dest: Path, expect_size=0):
    """Validate a fully transferred staging file, THEN move it to its final name.
    A file that fails validation is deleted (it is a complete-but-wrong response, so resuming it would only
    re-promote it later); a previously existing valid `dest` is never touched."""
    got = tmp.stat().st_size
    if got == 0:
        tmp.unlink(missing_ok=True)
        raise NonRetryable("the server sent an empty file (0 bytes)")
    if expect_size and got < MIN_SIZE_RATIO * expect_size:
        tmp.unlink(missing_ok=True)
        raise NonRetryable("the file is much smaller than expected")
    tmp.replace(dest)


def http_download(url, dest: Path, referer, ua, retries=5, cookies=None, expect_size=0):
    """Download with automatic resume + retry. Raises NonRetryable / RuntimeError on hard failures.
    expect_size (optional, bytes): when known, a completed transfer below 90% of it is rejected BEFORE it gets its final name."""
    clear_status()
    tmp = dest.with_name(dest.name + ".part")
    last = None
    for attempt in range(1, retries + 1):
        have = tmp.stat().st_size if tmp.exists() else 0
        headers = {"User-Agent": ua, "Referer": referer}
        if have:
            headers["Range"] = f"bytes={have}-"
        try:
            with requests.get(url, headers=headers, cookies=cookies, stream=True, timeout=(15, 60)) as r:
                DLOG(f"http download attempt {attempt}: status={r.status_code} "
                     f"type={r.headers.get('content-type')} length={r.headers.get('content-length')} "
                     f"resume_from={have} url={url[:110]}")
                if r.status_code == 416 and have:       # asked for bytes past the end: already complete
                    _promote(tmp, dest, expect_size)
                    return
                if r.status_code in (401, 403, 404, 410):
                    raise NonRetryable(f"the download link was refused (HTTP {r.status_code})")
                r.raise_for_status()
                if "text/html" in r.headers.get("content-type", ""):
                    raise NonRetryable("the server returned a web page instead of the file")
                clen = int(r.headers.get("content-length") or 0)
                if r.headers.get("content-length") is not None and clen == 0 and r.status_code != 206:
                    tmp.unlink(missing_ok=True)         # declared empty: nothing to resume from
                    raise NonRetryable("the server sent an empty file (0 bytes)")
                if have and r.status_code == 206:
                    mode, done = "ab", have
                    total = have + clen if clen else 0
                else:
                    mode, done = "wb", 0
                    total = clen
                last_print = 0.0
                with open(tmp, mode) as f:
                    for chunk in r.iter_content(1 << 18):
                        f.write(chunk)
                        done += len(chunk)
                        if time.time() - last_print > 0.5:
                            last_print = time.time()
                            process_cmds()                  # show/hide window requests during long downloads
                            pct = f"{done * 100 / total:5.1f}%" if total else ""
                            print(f"\r    {done / 1e6:8.1f} MB {pct}", end="", flush=True)
            if total and tmp.stat().st_size < total:
                raise IOError("connection dropped before the end of the file")
            print()
            _promote(tmp, dest, expect_size)
            return
        except NonRetryable:
            print()
            raise
        except requests.RequestException as e:          # (RequestException is an OSError too: keep first)
            last = e
            DLOG(f"  network problem: {e}")
        except PermissionError:
            raise NonRetryable("cannot write to the save folder (permission denied)")
        except OSError as e:
            if e.errno == errno.ENOSPC or "no space" in str(e).lower():
                raise NonRetryable("not enough free disk space")
            last = e
            DLOG(f"  io problem: {e}")
        print()
        if attempt < retries:
            wait = 3 * attempt
            log(f"    connection problem - retrying in {wait}s ({attempt}/{retries - 1}), continuing where it stopped")
            time.sleep(wait)
    raise NonRetryable(f"download kept failing ({last})")


# ----------------------------------------------------------------------------
# Browser start-up (works with Chromium, Edge, Chrome or Brave)
# ----------------------------------------------------------------------------
def find_brave():
    cands = []
    for var, rest in (("ProgramFiles", ("BraveSoftware", "Brave-Browser", "Application", "brave.exe")),
                      ("ProgramFiles(x86)", ("BraveSoftware", "Brave-Browser", "Application", "brave.exe")),
                      ("LOCALAPPDATA", ("BraveSoftware", "Brave-Browser", "Application", "brave.exe"))):
        base = os.environ.get(var)
        if base:
            cands.append(os.path.join(base, *rest))
    cands += ["/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
              "/usr/bin/brave-browser", "/usr/bin/brave"]
    for c in cands:
        if os.path.exists(c):
            return c
    return None


def launch_one(pw, kind, profile):
    kw = dict(headless=os.environ.get("WITANIME_HEADLESS") == "1", accept_downloads=True,
              args=["--disable-blink-features=AutomationControlled"])
    if G.hidden_mode:
        kw["args"] += HIDE_ARGS
    extra = os.environ.get("WITANIME_BROWSER_ARGS")   # developer/testing hook
    if extra:
        kw["args"] += extra.split("|")
    custom = os.environ.get("WITANIME_BROWSER_EXE")   # developer/testing hook (any Chromium-based exe)
    if custom and kind == "chromium":
        return pw.chromium.launch_persistent_context(profile, executable_path=custom, **kw)
    if kind == "chromium":
        return pw.chromium.launch_persistent_context(profile, **kw)
    if kind in ("msedge", "chrome"):
        return pw.chromium.launch_persistent_context(profile, channel=kind, **kw)
    if kind == "brave":
        exe = find_brave()
        if not exe:
            raise FileNotFoundError("Brave is not installed")
        return pw.chromium.launch_persistent_context(profile, executable_path=exe, **kw)
    raise ValueError(kind)


def launch_browser(pw, preferred):
    order = BROWSER_DEFAULT_ORDER if preferred == "auto" else \
        [preferred] + [k for k in BROWSER_DEFAULT_ORDER if k != preferred]
    problems = []
    for kind in order:
        profile = str(Path(PROFILE_ROOT) / kind)
        for attempt in (1, 2):
            try:
                ctx = launch_one(pw, kind, profile)
                DLOG(f"browser started: {kind}")
                if kind != order[0] or (preferred not in ("auto", kind)):
                    log(f"  (using {BROWSER_LABEL[kind]})")
                return ctx, kind
            except Exception as e:
                msg = str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__
                DLOG(f"browser {kind} attempt {attempt} failed: {msg}")
                low = str(e).lower()
                not_installed = any(k in low for k in ("doesn't exist", "is not found", "not installed",
                                                       "executable doesn", "no such file"))
                if not_installed:
                    problems.append(f"{BROWSER_LABEL[kind]}: not installed")
                    break
                if attempt == 1:       # maybe a damaged / locked profile: wipe it and try again
                    shutil.rmtree(profile, ignore_errors=True)
                    continue
                problems.append(f"{BROWSER_LABEL[kind]}: {msg}")
    raise RuntimeError(
        "Could not open a browser. Make sure no other copy of this program is running, "
        "then try again. (" + "; ".join(problems) + ")")


# ----------------------------------------------------------------------------
# Clicking (the site covers the page with an invisible ad layer)
# ----------------------------------------------------------------------------
def peek(page, loc, what, args):
    """What is on top of this element? Waits for the human while a robot check covers it."""
    deadline = time.time() + max(args.wait, 30)
    warned = False
    while True:
        try:
            info = loc.evaluate(BLOCKER_JS)
        except PWError as e:
            if is_closed_error(e):
                raise BrowserClosed(str(e))
            return {"error": str(e).splitlines()[0]}
        DLOG(f"  [{what}] check: {info}")
        if info.get("blocked") and info.get("isCaptcha"):
            if not warned:
                warned = True
                need_human(page, "A robot check is covering the page.")
                diagnose(page, "captcha_blocking")
            if time.time() > deadline:
                raise RuntimeError(f"robot check still blocking '{what}' after {args.wait}s")
            pause(1, page)
            continue
        if warned:
            after_human()
        return info


def click_adaptive(page, loc, what, args, attempt=1):
    """
    Click that works even when an ad layer sits on top.
      real     = genuine mouse click at the element's position (hits the ad layer if it is there)
      dispatch = click event sent straight to the element (ignores whatever covers it)
    """
    info = peek(page, loc, what, args)
    order = ["dispatch", "dispatch", "real"] if info.get("blocked") else ["real", "dispatch", "real"]
    method = order[(attempt - 1) % 3]
    DLOG(f"click {what!r}: attempt {attempt}, method={method}")
    if method == "real":
        try:
            loc.click(force=True, timeout=5000)
            return method
        except (PWTimeout, PWError) as e:
            if is_closed_error(e):
                raise BrowserClosed(str(e))
            DLOG(f"  real click failed: {str(e).splitlines()[0]} -> dispatch")
    loc.dispatch_event("click")
    return "dispatch"


def ensure_on_episode(page, ep_url):
    """An ad can navigate the main tab away. If so, go back to the episode page."""
    want = urlparse(ep_url)
    try:
        cur = urlparse(page.url)
    except Exception:
        cur = None
    if cur is None or cur.netloc != want.netloc or cur.path.rstrip("/") != want.path.rstrip("/"):
        DLOG(f"main tab was taken away to {getattr(cur, 'geturl', lambda: '?')()[:120]} - going back")
        scan_episode(page, ep_url)
        return True
    return False


def open_card(page, box, btn, quality, args, ep_url):
    """Expand a quality card; retries because an ad layer can swallow the click."""
    toggle = box.locator(TOGGLE).first
    for attempt in range(1, 9):
        clean_ads()
        if ensure_on_episode(page, ep_url):
            pause(1, page)
        try:
            if btn.is_visible():
                DLOG(f"card {quality} is open (after {attempt - 1} click(s))")
                return True
        except PWError as e:
            if is_closed_error(e):
                raise BrowserClosed(str(e))
        info = peek(page, toggle, f"{quality} quality card", args)
        method = "dispatch" if attempt % 2 == 1 else "real"
        DLOG(f"open card {quality}: attempt {attempt}, method={method}, blocked={info.get('blocked')}")
        try:
            if method == "dispatch":
                toggle.dispatch_event("click")
            else:
                toggle.click(force=True, timeout=5000)
        except (PWTimeout, PWError) as e:
            if is_closed_error(e):
                raise BrowserClosed(str(e))
            DLOG(f"  card click failed: {str(e).splitlines()[0]}")
        pause(1.2, page)
        clean_ads()
    try:
        return btn.is_visible()
    except PWError:
        return False


# ----------------------------------------------------------------------------
# Episode page
# ----------------------------------------------------------------------------
def looks_like_challenge(page):
    try:
        title = (page.title() or "").lower()
    except Exception:
        title = ""
    if any(k in title for k in CHALLENGE_TITLES):
        return True
    try:
        return (page.locator('iframe[src*="challenges.cloudflare.com"]').count() > 0
                and page.locator(SECTION).count() == 0)
    except Exception:
        return False


def scan_episode(page, url):
    """
    Returns None  -> page does not exist (HTTP 404/410)
            {}    -> page loaded but has no download section
            {"FHD": ["mediafire", "workupload", ...], "HD": [...], ...}
    """
    wait = G.args.wait if G.args else 120
    for attempt in (1, 2):
        DLOG(f"loading episode page (try {attempt}): {url}")
        try:
            resp = page.goto(url, wait_until="domcontentloaded", timeout=60000)
        except (PWTimeout, PWError) as e:
            if is_closed_error(e):
                raise BrowserClosed(str(e))
            DLOG(f"  goto failed: {str(e).splitlines()[0]}")
            if attempt == 2:
                raise RuntimeError(friendly_error(e))
            pause(2, page)
            continue
        status = resp.status if resp else 0
        DLOG(f"  status={status} final url={page.url}")
        if status in (404, 410):
            return None

        if looks_like_challenge(page):                 # robot check on the site itself
            need_human(page, "The website shows a robot check.")
            diagnose(page, "site_robot_check")
            end = time.time() + wait
            while time.time() < end and looks_like_challenge(page):
                pause(1, page)
            after_human()

        try:
            page.locator(SECTION).first.wait_for(state="attached", timeout=25000)
        except PWTimeout:
            DLOG("  download section never appeared")
            diagnose(page, "no_download_section")
            if attempt == 1:
                pause(2, page)
                continue                                # reload once before giving up
            return {}
        break

    boxes = page.locator(SECTION)
    deadline = time.time() + 10
    while True:
        result, complete = {}, True
        for i in range(boxes.count()):
            box = boxes.nth(i)
            q = (box.locator(QNAME).first.text_content() or "").strip().upper()
            labels = [
                ((b.locator("span").first.text_content()) or "").strip().lower()
                for b in box.locator(SERVER_BTNS).all()
            ]
            if not labels or any(not l for l in labels):
                complete = False
            result[q] = labels
        if complete or time.time() > deadline:
            DLOG(f"  scan result: {result} (complete={complete})")
            return result
        pause(0.5, page)


def wait_for_host_tab(page, server, timeout):
    """
    Returns (tab, 'host')    the tab is already on the wanted site
            (tab, 'pending') a blank/redirecting tab exists but has not reached the site yet
            (None, None)     nothing opened
    Ad popups are closed on the way.
    """
    t0, last_log, pending = time.time(), 0, None
    while time.time() - t0 < timeout:
        pause(0.4, page)
        clean_ads(server=server)
        pending = None
        urls = []
        spared = parked_tabs()
        for p in G.ctx.pages:
            if p.is_closed() or p in spared:
                continue
            u = p.url.lower()
            urls.append(u[:100])
            if server in u:
                DLOG(f"  landed on {server}: {p.url[:150]}")
                return p, "host"
            if p is not page and (u in ("", "about:blank") or "witanime.site" in u):
                pending = p
        if time.time() - last_log > 4:
            last_log = time.time()
            DLOG(f"  waiting for {server} tab... open pages: {urls}")
    return (pending, "pending") if pending is not None else (None, None)


def open_server_tab(page, btn, server, args):
    """Click the server button (retrying with different click methods) and find the new tab."""
    for attempt in (1, 2, 3):
        method = click_adaptive(page, btn, f"{server} button", args, attempt)
        DLOG(f"  clicked {server} button (attempt {attempt}, {method})")
        tab, kind = wait_for_host_tab(page, server, 10 if attempt < 3 else 25)
        if kind == "host":
            return tab
        if kind == "pending":
            tab2, kind2 = wait_for_host_tab(page, server, 30)
            return tab2 if kind2 == "host" else (tab2 or tab)
        DLOG(f"  attempt {attempt}: no tab opened, retrying")
    return None


def click_server(ctx, page, ep_url, quality, idx, server, args):
    info = scan_episode(page, ep_url)
    if not info or quality not in info or idx >= len(info[quality]):
        return None, "episode layout changed between attempts"
    box = page.locator(SECTION).nth(list(info).index(quality))
    btn = box.locator(SERVER_BTNS).nth(idx)

    if not open_card(page, box, btn, quality, args, ep_url):
        diagnose(page, f"card_not_open_{quality}")
        return None, f"the {quality} card did not open (server buttons stayed hidden)"

    tab = open_server_tab(page, btn, server, args)
    if tab is None:
        diagnose(page, f"click_opened_nothing_{server}")
        return None, "click opened nothing (button disabled, needs robot check, or site changed)"
    return tab, None


# ----------------------------------------------------------------------------
# Host handlers.  Return (status, detail); status in ok | dead | timeout | error
# ----------------------------------------------------------------------------
def do_mediafire(target, ep, args, out, sink):
    start, warned, href = time.time(), False, None
    DLOG(f"mediafire page: {target.url[:150]}")
    focus_page(target)
    while time.time() - start < args.wait:
        if target.is_closed():
            return "error", "tab closed"
        if "error.php" in target.url:
            return "dead", "mediafire error page"
        a = target.locator(MEDIAFIRE_BTN)
        try:
            if a.count():
                h = a.first.get_attribute("href") or ""
                if h.startswith("http"):
                    href = h
                    break
        except PWError as e:
            if is_closed_error(e):
                raise BrowserClosed(str(e))
        mk = dead_marker(target)
        if mk:
            DLOG(f"  dead marker matched: {mk!r}")
            diagnose(target, "mediafire_dead")
            return "dead", "file blocked / deleted"
        if not warned:
            if looks_like_captcha(target):
                warned = True
                need_human(target, "A robot check needs you.")
            elif time.time() - start > 45:
                warned = True
                need_human(target, "This is taking long - opening the browser window in case it needs you.")
        clean_ads("mediafire", keep=(target,))
        pause(0.5, target)
    if not href:
        diagnose(target, "mediafire_timeout")
        return "timeout", "download button never appeared"

    if warned:
        after_human()
    DLOG(f"  direct link: {href[:150]}")
    if args.links_only:
        sink["links"].append(href)
        return "ok", "direct link saved"

    name = safe_name(unquote(Path(urlparse(href).path).name), f"episode{ep}.bin")
    dest = out / f"E{ep:02d} - {name}"
    ua = target.evaluate("navigator.userAgent")
    try:
        http_download(href, dest, target.url, ua)
    except NonRetryable as e:
        DLOG(traceback.format_exc())
        return "error", f"download failed: {e}"
    except Exception as e:
        DLOG(traceback.format_exc())
        return "error", f"download failed: {friendly_error(e)}"
    sink["last_file"] = dest
    return "ok", name


def do_workupload(target, ep, args, out, sink, downloads):
    start, warned = time.time(), False
    DLOG(f"workupload page: {target.url[:150]}")
    focus_page(target)
    btn = target.locator(WORKUPLOAD_BTN)
    while time.time() - start < args.wait:
        if target.is_closed():
            return "error", "tab closed"
        try:
            if btn.count() and btn.first.is_visible():
                break
        except PWError as e:
            if is_closed_error(e):
                raise BrowserClosed(str(e))
        mk = dead_marker(target)
        if mk:
            DLOG(f"  dead marker matched: {mk!r}")
            diagnose(target, "workupload_dead")
            return "dead", "file deleted / not found"
        if not warned:
            if looks_like_captcha(target):
                warned = True
                need_human(target, "A robot check needs you.")
            elif time.time() - start > 45:
                warned = True
                need_human(target, "This is taking long - opening the browser window in case it needs you.")
        clean_ads("workupload", keep=(target,))
        pause(0.5, target)
    else:
        diagnose(target, "workupload_timeout")
        return "timeout", "download button never appeared"

    if warned:
        after_human()
    if args.links_only:
        sink["manual"].append(target.url)
        return "ok", "file-page link saved (Workupload cannot be sent to a download manager)"

    downloads.clear()
    click_adaptive(target, btn.first, "workupload Download button", args)
    t0, warned = time.time(), False
    while time.time() - t0 < args.wait:
        if downloads:
            break
        if not warned:
            if looks_like_captcha(target):
                warned = True
                need_human(target, "A robot check needs you.")
                diagnose(target, "workupload_captcha_after_click")
            elif time.time() - t0 > 45:
                warned = True
                need_human(target, "Workupload is taking long - opening the browser window in case it needs you.")
                diagnose(target, "workupload_waiting_after_click")
        clean_ads("workupload", keep=(target,))
        pause(0.5, target)
    else:
        diagnose(target, "workupload_no_download")
        return "timeout", "download did not start"

    if warned:
        after_human()
    dl = downloads.pop(0)
    dest = out / f"E{ep:02d} - {safe_name(dl.suggested_filename, f'episode{ep}.bin')}"
    DLOG(f"  browser download started: {dl.suggested_filename} -> {dest}")
    try:
        save_download(dl, dest)   # Improvement 10: validated save
    except NonRetryable as e:
        DLOG(traceback.format_exc())
        return "error", f"download failed: {e}"
    except Exception as e:
        DLOG(traceback.format_exc())
        return "error", f"download failed: {friendly_error(e)}"
    sink["last_file"] = dest
    return "ok", dest.name


# ----------------------------------------------------------------------------
# Shared helpers for the newer hosts (Gofile, Wahmi, Mp4upload, Hexload)
# ----------------------------------------------------------------------------
def take_download(tab, downloads):
    """Pick the browser download that belongs to this tab (or to a popup this tab opened)."""
    for d in list(downloads):
        try:
            pg = d.page
        except Exception:
            pg = None
        mine = pg is None or pg is tab
        if not mine:
            try:
                mine = pg.opener() is tab
            except Exception:
                mine = False
        if mine:
            downloads.remove(d)
            return d
    return None


def save_download(dl, dest: Path):
    """Improvement 10: Validate a browser download before finalising it.
    Rejects empty files and files that look like HTML error pages."""
    tmp = dest.with_name(dest.name + ".part")
    dl.save_as(str(tmp))
    # Zero-byte check
    got = tmp.stat().st_size
    if got == 0:
        tmp.unlink(missing_ok=True)
        raise NonRetryable("the server sent an empty file (0 bytes)")
    # HTML error page detection (first 512 bytes)
    with open(tmp, "rb") as f:
        head = f.read(512)
    text = head.lstrip()
    if text[:5].lower() in (b"<html", b"<!doc", b"<?xml") or b"<head>" in text[:256].lower():
        tmp.unlink(missing_ok=True)
        raise NonRetryable("the server returned a web page instead of the file")
    tmp.replace(dest)


def click_until_download(target, get_loc, server, args, downloads, what, max_clicks=4):
    """
    Click a download control and wait for the browser download. The first click is sometimes eaten by an
    ad layer (it only opens a popup), so it clicks again every 8 s, up to max_clicks times.
    """
    t0, clicks, last, warned = time.time(), 0, 0.0, False
    while time.time() - t0 < args.wait:
        if target.is_closed():
            return None, "tab closed"
        dl = take_download(target, downloads)
        if dl:
            if warned:
                after_human()
            return dl, None
        if clicks < max_clicks and time.time() - last > 8:
            try:
                click_adaptive(target, get_loc(), what, args, clicks + 1)
            except PWError as e:
                if is_closed_error(e):
                    raise BrowserClosed(str(e))
                DLOG(f"  click failed: {str(e).splitlines()[0]}")
            clicks += 1
            last = time.time()
        if not warned:
            if looks_like_captcha(target):
                warned = True
                need_human(target, "A robot check needs you.")
        clean_ads(server, keep=(target,))
        pause(0.5, target)
    diagnose(target, f"{server}_no_download")
    return None, "download did not start"


# ----------------------------------------------------------------------------
# Gofile
# ----------------------------------------------------------------------------
def do_gofile(target, ep, args, out, sink, downloads):
    start, warned = time.time(), False
    DLOG(f"gofile page: {target.url[:150]}")
    focus_page(target)
    btn = target.locator(GOFILE_BTN)
    while time.time() - start < args.wait:
        if target.is_closed():
            return "error", "tab closed"
        try:
            if btn.count() and btn.first.is_visible() and btn.first.is_enabled():
                break
        except PWError as e:
            if is_closed_error(e):
                raise BrowserClosed(str(e))
        mk = dead_marker(target)
        if mk:
            DLOG(f"  dead marker matched: {mk!r}")
            diagnose(target, "gofile_dead")
            return "dead", "file deleted / not found"
        if not warned:
            if looks_like_captcha(target):
                warned = True
                need_human(target, "A robot check needs you.")
            elif time.time() - start > 45:
                warned = True
                need_human(target, "This is taking long - opening the browser window in case it needs you.")
        clean_ads("gofile", keep=(target,))
        pause(0.5, target)
    else:
        diagnose(target, "gofile_timeout")
        return "timeout", "download button never appeared"
    if warned:
        after_human()
    if args.links_only:
        sink["manual"].append(target.url)
        return "ok", "file-page link saved (Gofile cannot be sent to a download manager)"

    downloads.clear()
    dl, err = click_until_download(target, lambda: btn.first, "gofile", args, downloads, "gofile Download button")
    if dl is None:
        return "timeout", err
    dest = out / f"E{ep:02d} - {safe_name(dl.suggested_filename, f'episode{ep}.bin')}"
    DLOG(f"  browser download started: {dl.suggested_filename} -> {dest}")
    log("    downloading (no progress bar for this host - please wait) ...")
    try:
        save_download(dl, dest)
    except Exception as e:
        DLOG(traceback.format_exc())
        return "error", f"download failed: {friendly_error(e)}"
    sink["last_file"] = dest
    return "ok", dest.name


# ----------------------------------------------------------------------------
# Wahmi  (60 s countdown; several episodes wait at the same time)
# ----------------------------------------------------------------------------
# Looks at the download area. The countdown button is  button.download-counter  with a
# span.counter-number inside (seen in the saved page). What the button turns into when the timer ends was
# NOT in the saved page, so "ready" = any visible, enabled button/link in the area whose text says
# download / re-download / click here.  The chosen element is tagged data-wl-target so Python can click it.
WAHMI_PROBE_JS = """() => {
  document.querySelectorAll('[data-wl-target]').forEach(e => e.removeAttribute('data-wl-target'));
  const vis = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
                     return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const res = {box: false, counter: false, num: null, waiting: false, ready: false, label: '', url: location.href};
  const box = document.querySelector('.filebox-download');
  res.box = !!box;
  const cnt = document.querySelector('.download-counter');
  if (cnt) { res.counter = true;
             res.waiting = !!cnt.disabled || /please wait|seconds/i.test(cnt.textContent || ''); }
  const num = document.querySelector('.counter-number');
  if (num) { const n = parseInt(num.textContent, 10); res.num = isNaN(n) ? null : n; }
  const scope = box || document.body;
  const rx = box ? /download|re-?download|click here/i : /download\\s*\\(/i;
  for (const e of scope.querySelectorAll('a[href], button, input[type=submit], input[type=button]')) {
    if (e.disabled || !vis(e)) continue;
    if (e === cnt && res.waiting) continue;
    const t = ((e.value || e.textContent) || '').replace(/\\s+/g, ' ').trim();
    if (!rx.test(t) || /please wait|seconds/i.test(t)) continue;
    if (e.tagName === 'A' && /^https?:/i.test(e.href)) {
      let same = true; try { same = new URL(e.href).hostname === location.hostname; } catch (x) {}
      if (!same && !e.hasAttribute('download')) continue;     // an ad link, not the file
    }
    e.setAttribute('data-wl-target', '1');
    res.ready = true; res.label = t.slice(0, 80); res.tag = e.tagName; res.href = e.href || null;
    break;
  }
  return res;
}"""

WAHMI_WAIT_JS = "() => (typeof downloadWaitingTime !== 'undefined') ? Number(downloadWaitingTime) : null"


class WahmiJob:
    """One Wahmi episode page that is open in its own tab, counting down."""

    def __init__(self, ep, q, tab, work):
        self.ep, self.q, self.tab, self.work = ep, q, tab, work
        self.url = tab.url
        self.t0 = time.time()
        self.wait_s = 60
        self.deadline = self.t0 + 200
        self.num = None
        self.ready_logged = False
        self.warned = False          # a robot check is waiting for the person
        self.hijacks = 0


def wahmi_probe(tab):
    try:
        return tab.evaluate(WAHMI_PROBE_JS)
    except PWError as e:
        if is_closed_error(e):
            if G.main is not None and G.main.is_closed():
                raise BrowserClosed(str(e))
            return {"closed": True}
        raise


def human_pending():
    return any(j.warned for j in G.parked)


def do_wahmi(target, ep, q, args, out, sink, downloads, work=None):
    """
    work given  -> park the tab (the countdown keeps running) and return ("parked", job)
    work None   -> wait here until this one episode is finished
    """
    start = time.time()
    DLOG(f"wahmi page: {target.url[:150]}")
    focus_page(target)
    if args.links_only:
        if "wahmi" not in target.url.lower():
            return "error", "the Wahmi page did not open"
        sink["manual"].append(target.url)
        return "ok", "file-page link saved (Wahmi needs its countdown - open it in a browser)"

    warned = False
    while True:                                       # wait until the page shows the countdown / button
        if target.is_closed():
            return "error", "tab closed"
        pr = wahmi_probe(target)
        if pr.get("closed"):
            return "error", "tab closed"
        if pr.get("counter") or pr.get("ready"):
            break
        try:
            title = (target.title() or "").lower()
        except Exception:
            title = ""
        mk = dead_marker(target) or ("404" in title or "not found" in title) and "not found"
        if mk:
            DLOG(f"  dead marker matched: {mk!r}")
            diagnose(target, "wahmi_dead")
            return "dead", "file deleted / not found"
        if not warned and looks_like_captcha(target):
            warned = True
            need_human(target, "A robot check needs you.")
        if time.time() - start > (args.wait if warned else 45):
            diagnose(target, "wahmi_no_countdown")
            return "timeout", "the countdown / download button never appeared"
        clean_ads("wahmi", keep=(target,), refocus=not warned)
        pause(0.5, target)
    if warned and not human_pending():
        after_human()

    job = WahmiJob(ep, q, target, work)
    try:
        w = target.evaluate(WAHMI_WAIT_JS)
        if w and 0 < w < 600:
            job.wait_s = int(w)
    except Exception:
        pass
    job.deadline = job.t0 + job.wait_s + max(args.wait, 60) + 30
    if work is not None:
        G.parked.append(job)
        log(f"    Wahmi countdown started ({job.wait_s}s) - this tab keeps counting, moving on to the next episode")
        return "parked", job
    log(f"    waiting for the Wahmi countdown ({job.wait_s}s) ...")
    while True:
        r = step_job(job, args, out, sink, downloads)
        if r is not None:
            return r
        status_line(f"Wahmi countdown EP {ep}: {job.num if job.num is not None else '?'} s left")
        pause(1, target)


def step_job(job, args, out, sink, downloads):
    """None = still counting down. (result, detail) = this job is over (the file was saved or it failed)."""
    tab = job.tab
    if tab.is_closed():
        if G.main is not None and G.main.is_closed():
            raise BrowserClosed("browser closed")
        return "error", "the Wahmi tab was closed"
    cur = (tab.url or "").lower()
    if cur not in ("", "about:blank") and "wahmi" not in cur:
        job.hijacks += 1                               # an ad took the tab away: put it back (timer restarts)
        DLOG(f"EP{job.ep}: wahmi tab taken to {cur[:100]} (hijack #{job.hijacks})")
        if job.hijacks > 2:
            return "error", "the tab kept being taken away by an ad"
        try:
            tab.goto(job.url, wait_until="domcontentloaded", timeout=30000)
        except (PWTimeout, PWError) as e:
            if is_closed_error(e):
                raise BrowserClosed(str(e))
        job.t0 = time.time()
        job.deadline = job.t0 + job.wait_s + max(args.wait, 60) + 30
        return None
    pr = wahmi_probe(tab)
    if pr.get("closed"):
        return "error", "the Wahmi tab was closed"
    job.num = pr.get("num")
    if pr.get("ready"):
        if not job.ready_logged:
            job.ready_logged = True
            log(f"[EP {job.ep}] Wahmi timer finished - downloading now")
        return wahmi_save(job, args, out, sink, downloads)
    if time.time() > job.deadline:
        diagnose(tab, "wahmi_no_button_after_timer")
        return "timeout", "the download button never appeared after the countdown"
    looks = looks_like_captcha(tab)
    if looks and not job.warned:
        job.warned = True
        need_human(tab, f"EP {job.ep}: a robot check needs you (Wahmi tab).")
    elif job.warned and not looks:
        job.warned = False
        if not human_pending():
            after_human()
    return None


def wahmi_save(job, args, out, sink, downloads):
    tab, ep = job.tab, job.ep
    t_end = time.time() + max(args.wait, 60)
    clicks, last = 0, 0.0
    downloads[:] = [d for d in downloads if not _same_tab(d, tab)]
    while time.time() < t_end:
        if tab.is_closed():
            return "error", "the Wahmi tab was closed"
        dl = take_download(tab, downloads)
        if dl:
            break
        pr = wahmi_probe(tab)
        if pr.get("closed"):
            return "error", "the Wahmi tab was closed"
        if pr.get("ready") and clicks < 6 and time.time() - last > 6:
            try:
                click_adaptive(tab, tab.locator('[data-wl-target="1"]').first, "wahmi Download button",
                               args, clicks + 1)
            except PWError as e:
                if is_closed_error(e):
                    raise BrowserClosed(str(e))
                DLOG(f"  wahmi click failed: {str(e).splitlines()[0]}")
            clicks += 1
            last = time.time()
            DLOG(f"EP{ep}: clicked {pr.get('label')!r} (click {clicks})")
        elif not job.warned and looks_like_captcha(tab):
            job.warned = True
            need_human(tab, f"EP {ep}: a robot check needs you (Wahmi tab).")
        clean_ads("wahmi", keep=(tab,), refocus=not job.warned)
        pause(0.5, tab)
    else:
        diagnose(tab, "wahmi_no_download")
        return "timeout", "download did not start"
    if job.warned:
        job.warned = False
        if not human_pending():
            after_human()
    dest = out / f"E{ep:02d} - {safe_name(dl.suggested_filename, f'episode{ep}.bin')}"
    DLOG(f"  browser download started: {dl.suggested_filename} -> {dest}")
    log(f"[EP {ep}] downloading (no progress bar for this host - other countdowns keep running) ...")
    try:
        save_download(dl, dest)
    except Exception as e:
        DLOG(traceback.format_exc())
        return "error", f"download failed: {friendly_error(e)}"
    sink["last_file"] = dest
    return "ok", dest.name


def _same_tab(d, tab):
    try:
        return d.page is tab
    except Exception:
        return False


def wait_for_slot(args):
    """Block until fewer than --parallel Wahmi tabs are open."""
    while len(G.parked) >= max(1, args.parallel):
        service_parked(args, block=True)


def service_parked(args, block):
    """
    Visit every parked Wahmi tab. Those whose timer is over are downloaded now.
    block=True keeps waiting (pumping the browser) until at least one tab is finished.
    """
    finished = False
    while True:
        for job in list(G.parked):
            res = step_job(job, args, G.out, G.sink, G.downloads)
            if res is None:
                continue
            finished = True
            complete_job(job, res[0], res[1], args)
        if finished or not block or not G.parked:
            if not G.parked or finished:
                clear_status()
            return finished
        left = " | ".join(f"EP{j.ep} {('?' if j.num is None else str(j.num) + 's')}" for j in G.parked)
        status_line("Wahmi countdowns: " + left)
        pause(1, G.main)


def complete_job(job, res, detail, args):
    if job in G.parked:
        G.parked.remove(job)
    try:
        if not job.tab.is_closed():
            job.tab.close()
    except Exception:
        pass
    w = job.work
    if res == "ok":
        note = maybe_unzip(G.sink.pop("last_file", None), job.ep, args)
        record(job.ep, "OK", f"{job.q}/wahmi: {detail}{note}", late=True)
        return
    log(f"[EP {job.ep}] Wahmi {res.upper()}: {detail}")
    w.outcomes.append(res)
    w.notes.append(f"{job.q}/wahmi: {res.upper()} - {detail}")
    w.allow_park = False                     # the remaining servers are tried one at a time
    if w.attempts:
        G.pending.appendleft(w)
    else:
        status, d = final_status(w)
        record(job.ep, status, d, late=True)


# ----------------------------------------------------------------------------
# Mp4upload / Hexload  (EXPERIMENTAL: the saved pages did not show the real download page -
# hexload answered "504" and mp4upload was redirected to an ad). Looks for a download button / file link,
# clicks it, waits for countdowns, and goes back if an ad takes the tab away.
# ----------------------------------------------------------------------------
GENERIC_JS = """() => {
  document.querySelectorAll('[data-wl-pick]').forEach(e => e.removeAttribute('data-wl-pick'));
  const vis = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
                     return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const out = []; let n = 0;
  for (const e of document.querySelectorAll('a[href], button, input[type=submit], input[type=button]')) {
    if (e.disabled || !vis(e)) continue;
    const text = ((e.value || e.textContent) || '').replace(/\\s+/g, ' ').trim().slice(0, 80);
    const href = e.tagName === 'A' ? e.href : '';
    let same = true;
    if (/^https?:/i.test(href)) { try { same = new URL(href).hostname === location.hostname; } catch (x) {} }
    e.setAttribute('data-wl-pick', String(n));
    out.push({n: n++, text, href, same, dl: e.hasAttribute('download')});
    if (n >= 80) break;
  }
  return out;
}"""
GOOD_RE = re.compile(r"^(free |slow |regular |normal )?download( now| file| video)?\b|start download|"
                     r"create (the )?download link|get (the )?(download )?link|click here to (start|download)|"
                     r"generate (download )?link", re.I)
BAD_RE = re.compile(r"premium|upgrade|fast|buy|report|share|install|vpn|casino|\bbet\b|sign ?(in|up)|log ?in|"
                    r"register|facebook|twitter|telegram|whatsapp|torrent|extension|\bapk\b", re.I)
FILE_HREF_RE = re.compile(r"\.(mp4|mkv|avi|webm|zip|rar|7z)(\?|#|$)", re.I)


def do_generic(target, ep, args, out, sink, downloads, server):
    start = time.time()
    landing = target.url
    DLOG(f"{server} page: {landing[:150]}")
    log(f"    ({HOST_LABEL[server]} is experimental - if it fails, run with 'Detailed log' and send the debug folder)")
    if args.links_only:
        sink["manual"].append(landing)
        return "ok", "file-page link saved"
    focus_page(target)
    downloads.clear()
    deadline = start + args.wait + 90
    clicked, last_click, warned, hijacks = collections.Counter(), 0.0, False, 0
    while time.time() < deadline:
        # follow a popup / new tab of the same host
        for p in G.ctx.pages:
            if p is not target and p is not G.main and p not in parked_tabs() and not p.is_closed() \
                    and server in p.url.lower():
                target = p
        if target.is_closed():
            return "error", "tab closed"
        dl = take_download(target, downloads)
        if dl:
            break
        cur = (target.url or "").lower()
        if server not in cur and cur not in ("", "about:blank"):
            hijacks += 1                                  # an ad took the tab: go back to the file page
            DLOG(f"  tab taken to {cur[:100]} - going back ({hijacks})")
            if hijacks > 3:
                diagnose(target, f"{server}_hijacked")
                return "error", "the page kept being replaced by an ad"
            try:
                target.goto(landing, wait_until="domcontentloaded", timeout=30000)
            except (PWTimeout, PWError) as e:
                if is_closed_error(e):
                    raise BrowserClosed(str(e))
            continue
        mk = dead_marker(target)
        if mk:
            diagnose(target, f"{server}_dead")
            return "dead", "file deleted / not found"
        if not warned and looks_like_captcha(target):
            warned = True
            need_human(target, "A robot check needs you.")
        try:
            items = target.evaluate(GENERIC_JS)
        except PWError as e:
            if is_closed_error(e):
                if G.main.is_closed():
                    raise BrowserClosed(str(e))
                return "error", "tab closed"
            items = []
        pick = None
        for it in items:                                   # a direct link to the file wins
            if FILE_HREF_RE.search(it["href"] or "") and (it["same"] or it["dl"]):
                pick = it
                break
        if pick is None:
            for it in items:
                t = it["text"]
                if GOOD_RE.search(t) and not BAD_RE.search(t) and (it["same"] or not it["href"]):
                    pick = it
                    break
        if pick and time.time() - last_click > 6:
            key = (pick["text"], pick["href"])
            if clicked[key] < 3:
                clicked[key] += 1
                last_click = time.time()
                DLOG(f"  {server}: clicking {pick['text']!r} href={pick['href'][:100]!r} (#{clicked[key]})")
                try:
                    click_adaptive(target, target.locator(f'[data-wl-pick="{pick["n"]}"]').first,
                                   f"{server} {pick['text']!r}", args)
                except PWError as e:
                    if is_closed_error(e):
                        raise BrowserClosed(str(e))
        clean_ads(server, keep=(target,), refocus=not warned)
        pause(0.7, target)
    else:
        diagnose(target, f"{server}_timeout")
        return "timeout", "no download started (see the debug log)"
    if warned:
        after_human()
    dest = out / f"E{ep:02d} - {safe_name(dl.suggested_filename, f'episode{ep}.bin')}"
    log("    downloading (no progress bar for this host - please wait) ...")
    try:
        save_download(dl, dest)
    except Exception as e:
        DLOG(traceback.format_exc())
        return "error", f"download failed: {friendly_error(e)}"
    sink["last_file"] = dest
    return "ok", dest.name


def try_server(ctx, page, ep_url, q, idx, server, ep, args, out, sink, downloads, park_work=None):
    try:
        target, err = click_server(ctx, page, ep_url, q, idx, server, args)
        if target is None:
            return "error", err
        try:
            target.wait_for_load_state("domcontentloaded", timeout=30000)
        except (PWTimeout, PWError):
            pass
        if server == "mediafire":
            return do_mediafire(target, ep, args, out, sink)
        if server == "workupload":
            return do_workupload(target, ep, args, out, sink, downloads)
        if server == "gofile":
            return do_gofile(target, ep, args, out, sink, downloads)
        if server == "wahmi":
            return do_wahmi(target, ep, q, args, out, sink, downloads, park_work)
        if server in GENERIC_HOSTS:
            return do_generic(target, ep, args, out, sink, downloads, server)
        return "error", "unsupported host"
    except BrowserClosed:
        raise
    except (PWTimeout, PWError, RuntimeError, OSError) as e:
        if is_closed_error(e):
            raise BrowserClosed(str(e))
        DLOG("EXCEPTION in try_server:\n" + traceback.format_exc())
        diagnose(page, f"exception_{server}")
        return "error", friendly_error(e)
    finally:
        close_extra(ctx, page)       # (tabs of parked Wahmi jobs are spared)


# ----------------------------------------------------------------------------
# One episode  =  a "Work" item: the list of (quality, server) attempts still to try
# ----------------------------------------------------------------------------
class Work:
    def __init__(self, ep):
        self.ep = ep
        self.attempts = None        # filled after the episode page was scanned
        self.notes, self.outcomes = [], []
        self.allow_park = True      # may a Wahmi attempt wait in the background?


def plan_attempts(info, args):
    quals = QUALITY_ORDER[QUALITY_ORDER.index(args.quality):] if args.allow_lower else [args.quality]
    attempts, notes = [], []
    for q in quals:
        if q not in info:
            notes.append(f"{q}: not offered")
            continue
        labels = info[q]
        others = [l for l in labels if l not in args.servers]
        if others:
            notes.append(f"{q}: also has {', '.join(others)} (not used)")
        for server in args.servers:
            if server not in labels:
                notes.append(f"{q}/{server}: not offered")
                continue
            attempts.append((q, labels.index(server), server))
    return attempts, notes


def final_status(w):
    if not w.outcomes:
        return "NOT AVAILABLE", "; ".join(w.notes)
    if all(o == "dead" for o in w.outcomes):
        return "DEAD", "; ".join(w.notes)
    return "FAILED", "; ".join(w.notes)


def run_attempts(ctx, page, base, w, args):
    """Returns (status, detail), or ("PARKED", job) when a Wahmi countdown was left running in its tab."""
    ep_url = f"{base}/{w.ep}"
    while w.attempts:
        q, idx, server = w.attempts.pop(0)
        park = server in TIMER_HOSTS and w.allow_park and not args.links_only
        if park:
            wait_for_slot(args)                  # at most --parallel countdowns at the same time
        log(f"  trying {q} / {server} ...")
        res, detail = try_server(ctx, page, ep_url, q, idx, server, w.ep, args, G.out, G.sink, G.downloads,
                                 w if park else None)
        DLOG(f"RESULT EP{w.ep} {q}/{server}: {res} - {detail}")
        if res == "parked":
            return "PARKED", detail
        if res == "ok":
            note = maybe_unzip(G.sink.pop("last_file", None), w.ep, args)
            return "OK", f"{q}/{server}: {detail}{note}"
        w.outcomes.append(res)
        w.notes.append(f"{q}/{server}: {res.upper()} - {detail}")
    return final_status(w)


def process_work(ctx, page, base, w, args):
    if w.attempts is None:
        info = scan_episode(page, f"{base}/{w.ep}")
        if info is None:
            return "NOT FOUND", "episode page does not exist"
        if not info:
            return "NOT FOUND", "no download section on the page"
        w.attempts, w.notes = plan_attempts(info, args)
    return run_attempts(ctx, page, base, w, args)


def record(ep, status, detail, late=False):
    G.results[ep] = (status, detail)
    log((f"[EP {ep}]" if late else "") + f"  -> {status}: {detail}\n")


def detect_last_episode(page, base, start):
    scan_episode_url = f"{base}/{start}"
    try:
        page.goto(scan_episode_url, wait_until="domcontentloaded", timeout=60000)
    except (PWTimeout, PWError) as e:
        if is_closed_error(e):
            raise BrowserClosed(str(e))
        raise RuntimeError(friendly_error(e))
    pause(1, page)
    hrefs = page.eval_on_selector_all("a[href]", "els => els.map(e => e.href)")
    nums = []
    for h in hrefs:
        m = re.search(re.escape(base) + r"/(\d+)/?$", h)
        if m:
            nums.append(int(m.group(1)))
    return max(nums, default=start)


# ----------------------------------------------------------------------------

def parse_episodes_arg(spec):
    if not spec:
        return []
    eps = set()
    for part in re.split(r"[\s,]+", str(spec).strip()):
        if not part:
            continue
        m = re.match(r"^(\d+)\s*-\s*(\d+)$", part)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            lo, hi = min(a, b), max(a, b)
            for x in range(lo, hi + 1):
                if x >= 1:
                    eps.add(x)
        elif part.isdigit():
            x = int(part)
            if x >= 1:
                eps.add(x)
    return sorted(eps)

# ----------------------------------------------------------------------------
def run():
    ap = argparse.ArgumentParser(description="WitAnime batch downloader (Mediafire/Workupload/Gofile/Wahmi)")
    ap.add_argument("url", help="any episode URL, e.g. https://witanime.site/watch/<slug>/1")
    ap.add_argument("--start", type=int, help="first episode (default: the one in the URL)")
    ap.add_argument("--end", type=int, help="last episode (default: auto-detect from the page)")
    ap.add_argument("--episodes", help="comma-separated list/range of episodes to download (e.g. 1-6, 9, 11)")
    ap.add_argument("--quality", default="FHD", choices=QUALITY_ORDER)
    ap.add_argument("--allow-lower", action="store_true",
                    help="if the chosen quality fails, try the next lower ones (FHD > HD > SD)")
    ap.add_argument("--servers", default=DEFAULT_SERVERS,
                    help="priority order, comma separated. Available: " + ", ".join(sorted(SUPPORTED)) +
                         f" (default: {DEFAULT_SERVERS})")
    ap.add_argument("--parallel", type=int, default=3,
                    help="Wahmi only: how many episodes count down their ~60 s wait at the same time "
                         "(default 3, use 1 to go one by one)")
    ap.add_argument("--out", help="output folder (default: ./downloads/<anime-slug>)")
    ap.add_argument("--links-only", action="store_true",
                    help="do not download; save direct links to links.txt (for Free Download Manager)")
    ap.add_argument("--wait", type=int, default=120,
                    help="seconds to wait on each host page (captcha time). Default 120")
    ap.add_argument("--no-unzip", action="store_true",
                    help="do not unzip the downloaded .zip files (default: unzip each episode right after it finishes)")
    ap.add_argument("--keep-zip", action="store_true",
                    help="keep the .zip after unzipping it (default: delete it once its files are extracted)")
    ap.add_argument("--show-browser", action="store_true",
                    help="keep the browser window visible all the time (default: it stays hidden)")
    ap.add_argument("--browser", default="auto", choices=["auto"] + BROWSER_DEFAULT_ORDER,
                    help="which browser to drive (default auto: built-in Chromium, then Edge/Chrome/Brave)")
    ap.add_argument("--detailed-log", "--detailed_log", "-detailed_log", "-d", dest="detailed_log",
                    action="store_true",
                    help="write <out>/debug/debug.log + screenshots/HTML of every problem")
    args = ap.parse_args()
    G.args = args
    G.hidden_mode = not args.show_browser
    start_command_reader()

    args.parallel = max(1, min(args.parallel, 10))
    args.servers = [s.strip().lower() for s in args.servers.split(",") if s.strip()]
    bad = [s for s in args.servers if s not in SUPPORTED]
    if bad:
        sys.exit(f"Unsupported server(s): {', '.join(bad)}. Supported: {', '.join(sorted(SUPPORTED))}")

    m = re.match(r"(https?://[^/]+/watch/([^/?#]+))/(\d+)", args.url.strip())
    if not m:
        sys.exit("The link must look like https://witanime.site/watch/<anime-name>/<episode number>")
    base, slug, url_ep = m.group(1), m.group(2), int(m.group(3))
    for flag, val in (("--start", args.start), ("--end", args.end)):
        if val is not None and val < 1:
            sys.exit(f"{flag} must be 1 or higher (got {val}).")
    start = args.start if args.start is not None else url_ep
    if args.end is not None and args.end < start:
        sys.exit(f"--end ({args.end}) must not be smaller than the first episode ({start}).")

    out = Path(args.out) if args.out else Path(os.environ.get("WITDL_DOWNLOADS_DIR") or "downloads") / slug
    try:
        out.mkdir(parents=True, exist_ok=True)
        probe = out / ".write_test"
        probe.write_text("x")
        probe.unlink()
    except OSError as e:
        sys.exit(f"Cannot save into this folder ({out}): {e}")

    if args.detailed_log:
        DLOG.enable(out / "debug")
        DLOG(f"args: {vars(args)}")
        log(f"Detailed log ON -> {(out / 'debug').resolve()}")

    origin = "{0.scheme}://{0.netloc}".format(urlparse(base))
    if not check_internet(origin):
        sys.exit("No internet connection (or the website is blocked). Check your internet and try again.")

    sink = {"links": [], "manual": []}
    downloads = []
    G.out, G.sink, G.downloads = out, sink, downloads
    G.results.clear()
    G.parked.clear()
    G.pending.clear()

    interrupted = False
    with sync_playwright() as pw:

        def start_browser():
            ctx, kind = launch_browser(pw, args.browser)
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            G.ctx, G.main = ctx, page
            ctx.route(AD_ROUTE_RE, lambda route: route.abort())
            ctx.add_init_script(NO_FULLSCREEN_JS)

            def watch(p):
                G.popups.setdefault(p, time.time())
                p.on("download", lambda d: downloads.append(d))
                p.on("dialog", lambda d: _accept(d))
                attach_debug_listeners(p)
                DLOG(f"[new page] {p.url}")

            for p in ctx.pages:
                watch(p)
            ctx.on("page", watch)
            if G.hidden_mode:
                hide_window_initial()
            else:
                G.shown = True
                set_window(True)
            return ctx, page

        def _accept(d):
            try:
                d.accept()
            except Exception:
                pass

        try:
            ctx, page = start_browser()
        except RuntimeError as e:
            sys.exit(str(e))

        try:
            try:
                end = args.end or detect_last_episode(page, base, start)
            except BrowserClosed:
                ctx, page = start_browser()
                end = args.end or detect_last_episode(page, base, start)
            ep_list = parse_episodes_arg(args.episodes) if getattr(args, "episodes", None) else []
            try:
                end = args.end or (ep_list[-1] if ep_list else detect_last_episode(page, base, start))
            except BrowserClosed:
                ctx, page = start_browser()
                end = args.end or (ep_list[-1] if ep_list else detect_last_episode(page, base, start))
            eps_desc = f"{len(ep_list)} episodes ({','.join(str(e) for e in ep_list)})" if ep_list else f"{start}-{end}"
            log(f"Anime: {slug} | episodes {eps_desc} | quality {args.quality} | "
                f"servers {', '.join(args.servers)}")
            log(f"Saving to: {out.resolve()}\n")

            if ep_list:
                G.pending.extend(Work(ep) for ep in ep_list)
            else:
                G.pending.extend(Work(ep) for ep in range(start, end + 1))
            reopens, cur = 0, None
            while G.pending or G.parked:
                try:
                    if G.pending:
                        cur = G.pending.popleft()
                        fresh = cur.attempts is None
                        if fresh:
                            log(f"[EP {cur.ep}]")
                            DLOG(f"===== EPISODE {cur.ep} =====")
                            after_human()
                            if not args.links_only and already_done(out, cur.ep):
                                note = ""
                                for z in sorted(out.glob(f"E{cur.ep:02d} - *.zip")):
                                    note = maybe_unzip(z, cur.ep, args)
                                    break
                                log("  already downloaded, skipping" + note)
                                G.results[cur.ep] = ("SKIPPED", "file already exists" + note)
                                cur = None
                                continue
                        else:
                            log(f"[EP {cur.ep}] trying the next server ...")
                        status, detail = process_work(G.ctx, G.main, base, cur, args)
                        w, cur = cur, None
                        try:
                            close_extra(G.ctx, G.main)
                        except Exception:
                            pass
                        if status != "PARKED":
                            record(w.ep, status, detail)
                        service_parked(args, block=False)
                    else:
                        service_parked(args, block=True)
                except KeyboardInterrupt:
                    raise
                except Exception as e:
                    if isinstance(e, BrowserClosed) or is_closed_error(e):
                        reopens += 1
                        lost = [j.work for j in G.parked]
                        G.parked.clear()
                        redo = ([cur] if cur else []) + lost
                        cur = None
                        if reopens > 3:
                            for w in redo:
                                record(w.ep, "ERROR", "the browser window keeps getting closed")
                            G.pending.clear()
                            break
                        log("  The browser window was closed - reopening it...")
                        try:
                            G.ctx.close()
                        except Exception:
                            pass
                        try:
                            ctx, page = start_browser()
                        except RuntimeError as e2:
                            for w in redo + list(G.pending):
                                record(w.ep, "ERROR", str(e2))
                            G.pending.clear()
                            break
                        for w in reversed(redo):          # start those episodes again from the beginning
                            G.pending.appendleft(Work(w.ep))
                        continue
                    DLOG("EXCEPTION in main loop:\n" + traceback.format_exc())
                    if cur is not None:
                        record(cur.ep, "ERROR", friendly_error(e))
                        cur = None
                    else:                                  # something went wrong while waiting on Wahmi tabs
                        for j in list(G.parked):
                            G.parked.remove(j)
                            record(j.ep, "ERROR", friendly_error(e), late=True)
        except KeyboardInterrupt:
            log("\nStopped by user.")
            interrupted = True
        finally:
            for j in list(G.parked):                        # stopped while a countdown was still running
                G.results.setdefault(j.ep, ("STOPPED", "stopped before the download finished"))
            try:
                G.ctx.close()
            except Exception:
                pass

    # ---- summary -----------------------------------------------------------
    lines = ["", "=" * 60, "SUMMARY", "=" * 60]
    results = [(ep, st, d) for ep, (st, d) in sorted(G.results.items())]
    for ep, status, detail in results:
        lines.append(f"EP {ep:>3}  {status:<14} {detail}")
    problems = [r for r in results if r[1] not in ("OK", "SKIPPED") or "could not unzip" in r[2]]
    lines.append("")
    if problems:
        lines.append("Episodes that need attention: " + ", ".join(str(r[0]) for r in problems))
    else:
        lines.append("All episodes done.")
    report = "\n".join(lines)
    log(report)
    try:
        (out / "report.txt").write_text(report, encoding="utf-8")
    except OSError:
        pass

    if problems and not args.detailed_log:
        log("\nTip: re-run the same command with --detailed-log to get a full debug log.")
    if args.detailed_log:
        log(f"\nDebug log + screenshots: {(out / 'debug').resolve()}")

    if args.links_only:
        if sink["links"]:
            (out / "links.txt").write_text("\n".join(sink["links"]) + "\n", encoding="utf-8")
            log(f"\nDirect links saved to {out / 'links.txt'}")
        if sink["manual"]:
            (out / "links_manual.txt").write_text("\n".join(sink["manual"]) + "\n", encoding="utf-8")
            log(f"Workupload file pages saved to {out / 'links_manual.txt'} (open in browser)")

    # Exit status for scripts/CI (the GUI keeps using the episode lines above, not this number):
    # 0 = every requested episode succeeded or was already there; 130 = stopped by the user; 1 = at least one episode failed.
    if interrupted:
        return 130
    return 1 if problems else 0


def main():
    try:
        code = run()
    except SystemExit:
        raise
    except KeyboardInterrupt:
        print("\nStopped by user.", flush=True)
        sys.exit(130)
    except Exception as e:
        tb = traceback.format_exc()
        print(f"\nUNEXPECTED ERROR: {friendly_error(e)}", flush=True)
        print("The details were saved in crash.log - please send that file to the person who gave you "
              "this program.", flush=True)
        try:
            (Path(os.environ.get("WITDL_LOG_DIR") or ".") / "crash.log").write_text(tb, encoding="utf-8")
        except OSError:
            pass
        sys.exit(1)
    sys.exit(code or 0)


if __name__ == "__main__":
    main()
