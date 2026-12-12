#!/usr/bin/env python3
"""
index_dl.py - downloader for "Index of" file sites (https://a.111477.xyz and similar).

Modes (the window app uses --find / --list / --download; --auto and --probe are handy on the command line):

  --find "Rick and Morty" [--category tvs] [--year 2013] --json-out found.json
        find the folder of a show (exact-name guesses first, then a cached fuzzy search of the category)
  --list https://a.111477.xyz/tvs/Ben%2010/ --json-out show.json
        list seasons / episodes / every available version of every episode
  --download plan.json
        download the files chosen in a plan file (written by the window app)
  --auto <url> --seasons 1,2 --profile balanced
        list + choose + download in one go (use --dry-run to only print the plan)
  --probe <url>
        diagnostics: what does the site allow (direct download? cookies? challenge?) -> probe_report.txt

Everything that needs a real browser (Cloudflare checks) uses the same hidden browser as the WitAnime
downloader, with its OWN profile folder (browser_profile_111477). If a robot check appears, the window
opens by itself - solve it, it hides again.
"""
import argparse
import hashlib
import json
import os
import random
import re
import shutil
import sys
import time
import traceback
import types
from pathlib import Path
from urllib.parse import urlparse

import requests

from playwright.sync_api import Error as PWError
try:
    from playwright._impl._errors import TargetClosedError as PWTargetClosed
except ImportError:                       # older Playwright: only the message check in W.is_closed_error applies
    class PWTargetClosed(PWError):
        pass

import cooldown
import cooldown
import index_core as ic
import tmdb_match as tm
import witanime_dl as W
from witanime_dl import G, DLOG, log, status_line, clear_status, NonRetryable

DEFAULT_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/124.0.0.0 Safari/537.36")
CACHE_DIR = Path(os.environ.get("WITDL_INDEX_CACHE") or "index_cache")
CACHE_TTL = 24 * 3600


class SiteError(Exception):
    pass


class RateLimited(SiteError):
    pass


BAN_TEXT = ("The site has temporarily BANNED this connection (Cloudflare error 1015 = too many requests).\n"
            "Do NOT try again now - every new try makes the ban longer. Wait 30-60 minutes (sometimes a few hours), "
            "then try again.")


QUOTA_TEXT = ("The SITE ITSELF has reached its daily limit (Cloudflare error 1027) - it is blocking everybody, not only you.\n"
              "The limit resets at midnight UTC (01:00 in Morocco). Nothing in this program can avoid it - try again after that.")


def is_banned(status, body, url=None):
    head = (body or "")[:8000].lower()
    banned = ("error 1015" in head or "error 1027" in head or "you are being rate limited" in head
              or "temporarily rate limited" in head or status == 429)
    # Improvement 4: set cooldown when rate limiting is detected
    if banned and url:
        cooldown.from_response(url, status, {}, body)
    return banned


def ban_message(body):
    head = (body or "")[:8000].lower()
    return QUOTA_TEXT if ("error 1027" in head or "temporarily rate limited" in head) else BAN_TEXT


# =============================================================================
# Site session: plain HTTP first, the real browser only when Cloudflare asks for it
# =============================================================================
class Site:
    def __init__(self, args):
        self.args = args
        self.pw = None
        self.ctx = None
        self.page = None
        self.ua = DEFAULT_UA
        self.cookies = {}
        self.tier = None                  # None (unknown) | "direct" | "browser"
        self.last_req = 0.0
        self.downloads = []

    # ---- politeness -------------------------------------------------------------------------
    def throttle(self, base=1.2):
        wait = self.last_req + base + random.uniform(0.0, 0.5) - time.time()
        if wait > 0:
            time.sleep(wait)
        self.last_req = time.time()

    # ---- browser ----------------------------------------------------------------------------
    def ensure_browser(self):
        if self.ctx is not None:
            return
        from playwright.sync_api import sync_playwright
        W.PROFILE_ROOT = os.environ.get("WITDL_PROFILE_IDX") or "browser_profile_111477"
        self.pw = sync_playwright().start()
        log("  starting the browser (needed for the robot check) ...")
        ctx, kind = W.launch_browser(self.pw, self.args.browser)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        G.ctx, G.main = ctx, page
        self.ctx, self.page = ctx, page

        def watch(p):
            p.on("download", lambda d: self.downloads.append(d))
            p.on("dialog", lambda d: _quiet(d.accept))

        for p in ctx.pages:
            watch(p)
        ctx.on("page", watch)
        if G.hidden_mode:
            W.hide_window_initial()
        else:
            G.shown = True
            W.set_window(True)
        try:
            self.ua = page.evaluate("navigator.userAgent") or self.ua
        except Exception:
            pass

    def close(self):
        try:
            if self.ctx:
                self.ctx.close()
        except Exception:
            pass
        try:
            if self.pw:
                self.pw.stop()
        except Exception:
            pass

    def harvest(self):
        """Copy the browser's cookies (and its exact User-Agent) for use with plain HTTP downloads."""
        if not self.ctx:
            return
        try:
            self.cookies = {c["name"]: c["value"] for c in self.ctx.cookies() if "111477" in c.get("domain", "")
                            or c.get("name") == "cf_clearance"}
            self.ua = self.page.evaluate("navigator.userAgent") or self.ua
            DLOG(f"harvested cookies: {sorted(self.cookies)}  ua={self.ua[:60]}")
        except Exception as e:
            DLOG(f"harvest failed: {e}")

    def page_is_challenge(self, page):
        try:
            title = (page.title() or "").lower()
        except Exception:
            title = ""
        return any(t in title for t in W.CHALLENGE_TITLES) or W.looks_like_captcha(page)

    def clearance(self, url, why="the site asks for a robot check"):
        """Open url in the browser and wait (asking the person when needed) until it is a normal page."""
        self.ensure_browser()
        page = self.page
        log(f"  {why} ...")
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
        except Exception as e:
            if W.is_closed_error(e):
                raise W.BrowserClosed()
            DLOG(f"goto during clearance: {e}")
        deadline = time.time() + max(self.args.wait, 60)
        warned = 0.0
        while time.time() < deadline:
            try:
                html_now = page.content()
            except Exception:
                html_now = ""
            if is_banned(0, html_now):
                raise RateLimited(ban_message(html_now))
            if not self.page_is_challenge(page):
                break
            if time.time() - warned > 25:
                warned = time.time()
                W.need_human(page, "A robot check needs you - solve it in the browser window.")
            W.pause(1.5, page)
        else:
            raise SiteError("the robot check was not solved in time")
        W.pause(1.0, page)
        W.after_human()
        self.harvest()

    # ---- plain / browser fetch of a directory page ------------------------------------------------
    def get_html(self, url):
        """Returns the HTML text, or None if the page does not exist (404)."""
        # Improvement 4: check cooldown before every request
        info = cooldown.cooldown_info(url)
        if info:
            remaining = info.get("remaining", 0)
            if remaining > 60:
                time_str = f"about {remaining / 60:.0f} minute(s)"
            else:
                time_str = f"about {remaining:.0f} seconds"
            raise RateLimited(
                f"The site is rate-limiting requests. Wait {time_str} before trying again. "
                f"({info.get('reason', 'Rate limited')})"
            )
        self.throttle()
        DLOG(f"GET {url}")
        try:
            r = requests.get(url, headers={"User-Agent": self.ua, "Accept": "text/html,*/*;q=0.8",
                                           "Referer": ic.origin_of(url) + "/"},
                             cookies=self.cookies or None, timeout=(15, 60))
            st, body = r.status_code, r.text
            if st == 200 and ic.looks_like_listing(body):
                cooldown.on_successful_request(url)
                return body
            if st in (404, 410):
                return None
            if is_banned(st, body):
                raise RateLimited(ban_message(body))
            blocked = ic.looks_like_challenge(st, r.headers, body)
            DLOG(f"plain GET -> {st}, challenge={blocked}")
        except requests.RequestException as e:
            DLOG(f"plain GET failed: {e}")
            if not W.check_internet(ic.origin_of(url)):
                raise SiteError("No internet connection (or the website is blocked).")
        # --- the browser's own request (shares its cookies, never renders the huge page)
        self.ensure_browser()
        for attempt in range(3):
            try:
                r = self.ctx.request.get(url, timeout=60000)
                st, body = r.status, r.text()
            except Exception as e:
                if W.is_closed_error(e):
                    raise W.BrowserClosed()
                DLOG(f"browser GET failed: {e}")
                st, body = 0, ""
            if st == 200 and ic.looks_like_listing(body):
                self.harvest()
                cooldown.on_successful_request(url)
                return body
            if st in (404, 410):
                return None
            if is_banned(st, body):
                raise RateLimited(ban_message(body))
            self.clearance(url, "the site asks for a robot check")
            self.throttle(1.5)
        raise SiteError(f"could not read {url} (the website keeps refusing)")

    def list_dir(self, url):
        depth = len(ic.classify_url(url).segments)
        cache = CACHE_DIR / ("dir_" + hashlib.md5(url.encode("utf-8")).hexdigest() + ".json")
        if depth >= 2:                       # show / season folders only (the big category lists have their own cache)
            try:
                d = json.loads(cache.read_text(encoding="utf-8"))
                if time.time() - d["time"] < CACHE_TTL:
                    return [ic.Entry(**e) for e in d["entries"]]
            except Exception:
                pass
        html = self.get_html(url)
        if html is None:
            return None
        ents = ic.parse_listing(html, url)
        DLOG(f"{url} -> {len(ents)} entries")
        if depth >= 2 and ents:
            try:
                CACHE_DIR.mkdir(exist_ok=True)
                cache.write_text(json.dumps({"time": time.time(), "entries": [ic.asdict(e) for e in ents]}),
                                 encoding="utf-8")
            except OSError:
                pass
        return ents


def _quiet(fn):
    try:
        fn()
    except Exception:
        pass


# =============================================================================
# Find a show
# =============================================================================
def category_index(site, origin, cat):
    CACHE_DIR.mkdir(exist_ok=True)
    f = CACHE_DIR / f"{urlparse(origin).netloc}_{cat}.json"
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
        if time.time() - d["time"] < CACHE_TTL:
            return d["names"]
    except Exception:
        pass
    log(f"  downloading the list of '{cat}' (big - only done once a day) ...")
    ents = site.list_dir(ic.dir_url(origin, cat))
    if ents is None:
        return []
    names = [e.name for e in ents if e.is_dir]
    try:
        f.write_text(json.dumps({"time": time.time(), "names": names}, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    return names


def find_show(site, query, category="auto", year=None, origin=ic.DEFAULT_ORIGIN):
    """-> list of {name, url, category, score, how}; best first. Never silently picks one.

    Improvement 3: Search local catalogue FIRST, before any guessed-folder network requests.
    This avoids wasted requests when the show is already in the cached category index.
    """
    cats = ic.CATEGORIES if category in ("", "auto", None) else [category]
    hits = []

    # Improvement 3: Search cached catalogue first (no network requests)
    for cat in cats:
        cached_names = cached_index(origin, cat)
        if cached_names is not None:
            for score, name in ic.rank_candidates(query, cached_names, top=8):
                if score >= 95:  # Very high confidence match from cache
                    hits.append({"name": name, "url": ic.dir_url(origin, cat, name), "category": cat,
                                 "score": score, "how": "catalogue match"})

    if hits:
        # Found strong matches in cache - no need for guessed-folder requests
        hits.sort(key=lambda h: -h["score"])
        return hits[:10]

    # No strong cache hits - try exact folder name guesses (original behavior)
    guesses = ic.name_guesses(query, year, limit=3 if len(cats) > 1 else 8)
    for cat in cats:
        for g in guesses:
            url = ic.dir_url(origin, cat, g)
            ents = site.list_dir(url)
            if ents is not None:
                hits.append({"name": g, "url": url, "category": cat, "score": 100, "how": "exact name"})
                break
    if hits:
        return hits

    # Fall back to full catalogue search (may download the index)
    log("  no exact match - searching the list of titles ...")
    for cat in cats:
        for score, name in ic.rank_candidates(query, category_index(site, origin, cat), top=8):
            hits.append({"name": name, "url": ic.dir_url(origin, cat, name), "category": cat,
                         "score": score, "how": "similar name"})
    hits.sort(key=lambda h: -h["score"])
    return hits[:10]


# =============================================================================
# Match a TMDB title (reference) to folders of the site
# =============================================================================
def cached_index(origin, cat):
    """The saved folder-name list of a directory if it is still fresh (no request), else None."""
    f = CACHE_DIR / f"{urlparse(origin).netloc}_{cat}.json"
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
        if time.time() - d["time"] < CACHE_TTL:
            return d["names"]
    except Exception:
        pass
    return None


def with_backoff(fn, tries=3, sleep=time.sleep):
    """Retry a TRANSIENT failure (timeout, 5xx) after a growing pause. A ban / rate limit is never retried:
    RateLimited goes straight up so the program stops and tells the user to wait."""
    for i in range(tries):
        try:
            return fn()
        except RateLimited:
            raise
        except SiteError:
            if i + 1 >= tries:
                raise
            sleep(2.0 * (2 ** i))


def match_tmdb(site, ref, category="auto", deep=False, origin=ic.DEFAULT_ORIGIN, say=log):
    """Find the folders that may be the TMDB title `ref`.  -> {"hits": [...], "searched": [...], "skipped": [...]}.

    Cheapest first, per directory (in the order the TMDB media type suggests):
      1. the saved folder list of that directory (free, kept for a day)   2. a few exact-name requests
      3. only if both fail: download that directory's list ONCE (then it is saved for a day).
    Without `deep`, directories that would need a download are skipped once a strong match was already found
    (the window offers "search the other directories too").  Nothing is ever selected here - the user picks."""
    cats = tm.directory_priority(ref) if category in ("", "auto", None) else [category]
    hits, searched, skipped = [], [], []
    for rank, cat in enumerate(cats):
        strong = any(h["score"] >= tm.STRONG for h in hits)
        names = cached_index(origin, cat)
        if names is None:
            if strong and not deep:
                skipped.append(cat)
                continue
            probe_hit = False
            for g in tm.probe_names(ref):
                url = ic.dir_url(origin, cat, g)
                say(f"  checking '{cat}' for \"{g}\" ...")
                ents = with_backoff(lambda u=url: site.list_dir(u))
                if ents is not None:
                    d = tm.describe(g)
                    hits.append({"name": g, "url": url, "category": cat, "score": 100.0 - rank * 0.5, "how": "exact folder name",
                                 "year": tm.clean_release_name(g)[1], "files": sum(1 for e in ents if not e.is_dir), **d})
                    probe_hit = True
                    break
            searched.append(cat)
            if probe_hit and not deep:
                continue
            say(f"  reading the list of '{cat}' (saved for a day) ...")
            names = with_backoff(lambda c=cat: category_index(site, origin, c))
        else:
            searched.append(cat)
            say(f"  searching the saved list of '{cat}' ...")
        for h in tm.rank_names(ref, names, cat, rank):
            h["url"] = ic.dir_url(origin, cat, h["name"])
            h.update(tm.describe(h["name"]))
            hits.append(h)
    return {"hits": tm.merge_hits(hits), "searched": searched, "skipped": skipped}


# =============================================================================
# List a show
# =============================================================================
def extract_subtitles_from_entries(entries, season_num=None):
    subs = []
    from pathlib import PurePosixPath
    for e in (entries or []):
        if e.is_dir:
            continue
        ext = PurePosixPath(e.name).suffix.lstrip(".").lower()
        if ext in ic.SIDECAR_EXT and ext not in ("nfo", "idx"):
            p = ic.parse_name(e.name, season_num)
            subs.append({
                "name": e.name,
                "url": e.href,
                "size": e.size,
                "season": season_num if season_num is not None else p.season,
                "episode": p.episode,
                "format": ext,
            })
    return subs


def collect(site, url, want_seasons=None):
    info = ic.classify_url(url)
    if info.kind in ("root", "category", "file"):
        raise SiteError("Give the link of a show folder (for example https://a.111477.xyz/tvs/Ben%2010/) "
                        "or of one of its seasons.")
    movie_mode = info.category == "movies"
    show = info.segments[1] if len(info.segments) > 1 else info.segments[0]
    data = {"show": show, "url": info.url, "origin": info.origin, "category": info.category,
            "movie_mode": movie_mode, "seasons": [], "subtitles": []}
    if info.kind == "season":
        show = info.segments[1]
        data["show"] = show
        data["url"] = ic.dir_url(info.origin, *info.segments[:2])
        ents = site.list_dir(info.url)
        if ents is None:
            raise SiteError("That folder does not exist on the site.")
        num = ic.season_number(info.segments[-1])
        vs = ic.entries_to_variants(ents, num)
        data["seasons"].append(ic.season_to_json(num if num is not None else 1, info.segments[-1], info.url, vs))
        data["subtitles"].extend(extract_subtitles_from_entries(ents, num))
        return data
    ents = site.list_dir(info.url)
    if ents is None:
        raise SiteError("That show folder does not exist on the site (check the spelling).")
    dirs = [(ic.season_number(e.name), e) for e in ents if e.is_dir]
    sdirs = sorted([(n, e) for n, e in dirs if n is not None], key=lambda x: x[0])
    files = [e for e in ents if not e.is_dir]
    if files:
        vs = ic.entries_to_variants(files, None, movie_mode)
        if vs:
            data["seasons"].append(ic.season_to_json(0 if movie_mode else None, "(files in the main folder)", info.url, vs))
        data["subtitles"].extend(extract_subtitles_from_entries(files, None))
    for n, e in sdirs:
        if want_seasons and n not in want_seasons:
            continue
        log(f"  reading {e.name} ...")
        sents = site.list_dir(e.href)
        if sents is None:
            continue
        vs = ic.entries_to_variants(sents, n)
        data["seasons"].append(ic.season_to_json(n, e.name, e.href, vs))
        data["subtitles"].extend(extract_subtitles_from_entries(sents, n))
    for sd in [e for e in ents if e.is_dir and e.name.lower() in ("subs", "subtitles", "sub")]:
        subs_ents = site.list_dir(sd.href)
        if subs_ents:
            data["subtitles"].extend(extract_subtitles_from_entries(subs_ents, None))
    other = [e.name for n, e in dirs if n is None]
    if other:
        log("  (ignored folders: " + ", ".join(other[:8]) + ")")
    for s in data["seasons"]:
        if s["number"] is None:
            s["number"] = 1
            for v in s["variants"]:
                if v["season"] is None:
                    v["season"] = 1
    return data


def data_to_eps(season_json):
    return ic.group_episodes([ic.Variant.from_dict(v) for v in season_json["variants"]])


def parse_ranges(text):
    """'1,3,5-8' -> {1,3,5,6,7,8}; '' -> None (= all)"""
    if not text or not text.strip():
        return None
    out = set()
    for part in re.split(r"[,; ]+", text.strip()):
        m = re.fullmatch(r"(\d+)(?:-(\d+))?", part)
        if not m:
            raise SystemExit(f"Cannot understand '{part}' (use numbers like 1,3,5-8)")
        a = int(m.group(1))
        b = int(m.group(2) or a)
        out.update(range(min(a, b), max(a, b) + 1))
    return out


# =============================================================================
# Download
# =============================================================================
def ep_tag(it):
    s, e = it.get("season"), it.get("episode")
    if it.get("episode") is None:
        return "FILE"
    t = f"S{(s or 0):02}E{e:02}"
    if it.get("episode_end") and it["episode_end"] != e:
        t += f"-E{it['episode_end']:02}"
    return t


def already_have(folder, it, dest):
    if dest.exists():
        return True
    if not folder.exists() or it.get("episode") is None:
        return False
    for p in folder.iterdir():
        if p.suffix.lower().lstrip(".") in ic.VIDEO_EXT and not p.name.endswith(".part"):
            pp = ic.parse_name(p.name, it.get("season"))
            if pp.season == it.get("season") and pp.episode == it.get("episode"):
                return True
    return False


def browser_native(site, url, dest, expect_size):
    """Slow path: let the site's own download page (behind the robot check) hand the file to the browser."""
    site.ensure_browser()
    page = site.page
    gw = ic.gateway_url(url)
    site.downloads.clear()
    limit = time.time() + max(site.args.wait, 120)
    try:
        page.goto(gw, wait_until="commit", timeout=45000)
    except Exception as e:
        if W.is_closed_error(e):
            raise W.BrowserClosed()
        DLOG(f"goto gateway: {str(e).splitlines()[0]}")      # "Download is starting" is normal
    warned = last_click = 0.0
    chal_since = None
    while time.time() < limit and not site.downloads:
        try:
            if site.page_is_challenge(page):
                chal_since = chal_since or time.time()
                if time.time() - chal_since >= 5:          # a real robot check stays; a page that is just loading does not
                    if time.time() - warned > 25:
                        warned = time.time()
                        W.need_human(page, "A robot check needs you - solve it in the browser window.")
                    limit = max(limit, time.time() + 60)   # the person is working on it: keep waiting
            elif time.time() - last_click > 6:
                chal_since = None
                last_click = time.time()
                for sel in ('a:has-text("Download")', 'button:has-text("Download")', "a[download]", "#download"):
                    try:
                        loc = page.locator(sel).first
                        if loc.count() and loc.is_visible():
                            loc.click(timeout=2000)
                            break
                    except Exception:
                        continue
        except Exception as e:
            if W.is_closed_error(e):
                raise W.BrowserClosed()
        W.pause(1.0, page)
    if not site.downloads:
        raise NonRetryable("the download never started (robot check not solved, or the page changed)")
    W.after_human()
    d = site.downloads.pop(0)
    status_line("browser is saving the file ...")
    save_browser_download(d, dest, expect_size)


def save_browser_download(d, dest, expect_size=0):
    """Let the browser write its finished download to dest.part, validate it, then give it the final name.
    Only Playwright's own errors are translated: a closed browser/context -> BrowserClosed (the existing recovery path reopens it),
    a download the browser itself cancelled -> a clear per-episode failure. Anything else is a real bug and propagates."""
    tmp = dest.with_name(dest.name + ".part")
    # Browser downloads cannot resume a stale partial file; remove it before a fresh save.
    tmp.unlink(missing_ok=True)
    try:
        d.save_as(str(tmp))
    except PWError as e:
        tmp.unlink(missing_ok=True)                      # never leave a half-written file behind
        clear_status()
        if isinstance(e, PWTargetClosed) or W.is_closed_error(e):
            raise W.BrowserClosed()
        if "cancel" in str(e).lower():
            raise NonRetryable("the browser cancelled the download before it finished")
        raise
    clear_status()
    if not tmp.exists() or tmp.stat().st_size == 0:
        tmp.unlink(missing_ok=True)
        raise NonRetryable("the browser saved an empty file (0 bytes)")
    if expect_size and tmp.stat().st_size < 0.9 * expect_size:
        tmp.unlink(missing_ok=True)
        raise NonRetryable("the saved file is much smaller than expected (probably not the video)")
    tmp.replace(dest)


def fetch_file(site, it, dest):
    # Improvement 4: check cooldown before file downloads
    info = cooldown.cooldown_info(it["url"])
    if info:
        remaining = info.get("remaining", 0)
        if remaining > 60:
            time_str = f"about {remaining / 60:.0f} minute(s)"
        else:
            time_str = f"about {remaining:.0f} seconds"
        raise SiteError(
            f"The site is rate-limiting requests. Wait {time_str}. ({info.get('reason', '')})"
        )
    url, ref = it["url"], ic.origin_of(it["url"]) + "/"
    size = it.get("size") or 0
    if site.tier != "browser":
        try:
            W.http_download(url, dest, ref, site.ua, cookies=site.cookies or None, expect_size=size)   # validated before promotion
            site.tier = site.tier or "direct"
            return
        except NonRetryable as e:
            if not any(k in str(e) for k in ("refused", "web page")):
                raise
            DLOG(f"direct download refused: {e}")
        site.clearance(ic.dir_url(ic.origin_of(url), *ic.classify_url(url).segments[:-1]),
                       "the direct link needs a robot check first")
        try:
            W.http_download(url, dest, ref, site.ua, cookies=site.cookies or None, expect_size=size)
            site.tier = "direct"
            return
        except NonRetryable as e:
            if not any(k in str(e) for k in ("refused", "web page")):
                raise
            DLOG(f"direct download refused again: {e}")
        log("    direct download is not allowed here - switching to browser downloads (no resume)")
        site.tier = "browser"
    browser_native(site, url, dest, size)


DEFAULT_RESERVE = 300 * 1024 ** 2


def configured_reserve_bytes():
    try:
        return max(0, int(os.environ.get("WITDL_MIN_FREE_BYTES", DEFAULT_RESERVE)))
    except (TypeError, ValueError):
        return DEFAULT_RESERVE


def run_download(args, plan, site):
    out = Path(plan["out"])
    show = plan.get("show") or "Show"
    items = plan["items"]
    template = plan.get("template", "{show} - S{season:02}E{episode:02}{ext}")
    layout = plan.get("layout", "flat")
    reserve = max(0, int(plan.get("minimum_free_bytes", configured_reserve_bytes())))
    todo = []
    for it in items:
        v = ic.Variant(name=it["name"], url=it["url"], size=it.get("size", 0), season=it.get("season"),
                       episode=it.get("episode"), episode_end=it.get("episode_end"),
                       attrs=ic.Attrs(**it.get("attrs", {})) if it.get("attrs") else ic.parse_attrs(it["name"])[0],
                       title=it.get("title", ""))
        folder = out.joinpath(*ic.save_subdir(show, it.get("season"), layout))
        todo.append((it, folder, folder / ic.target_name(v, show, template)))
    log(f"Show: {show} | {len(todo)} file(s) | saving to: {out.resolve()}\n")

    if args.links_only:
        links = [it["url"] for it, _, _ in todo]
        out.mkdir(parents=True, exist_ok=True)
        (out / "links.txt").write_text("\n".join(links) + "\n", encoding="utf-8")
        (out / "links_names.tsv").write_text(
            "\n".join(f"{it['url']}\t{d.name}" for it, _, d in todo) + "\n", encoding="utf-8")
        for it, _, d in todo:
            log(f"[EP {ep_tag(it)}] {d.name}\n  -> link saved")
        log(f"\nDirect links saved to {out / 'links.txt'} (the site may ask Free Download Manager for a robot check;"
            f" if so use this program instead)")
        return 0

    try:
        out.mkdir(parents=True, exist_ok=True)
        free = shutil.disk_usage(out).free
    except OSError as e:
        log(f"Cannot save into this folder ({out}): {e}")
        return 2
    need = sum(it.get("size", 0) for it, f, d in todo if not already_have(f, it, d))
    if need and free < need:
        log(f"Not enough free space for everything: need about {ic.fmt_size(need)}, free {ic.fmt_size(free)}.")
        log("It will download as many episodes as fit, in order, and stop when the disk is full.\n")

    results = []
    disk_full = False
    for pos, (it, folder, dest) in enumerate(todo):
        tag = ep_tag(it)
        if not already_have(folder, it, dest):
            part = dest.with_name(dest.name + ".part")
            have_part = part.stat().st_size if part.exists() else 0
            try:
                free = shutil.disk_usage(out).free
            except OSError:
                free = None
            size = it.get("size", 0)
            if free is not None and size and free - reserve < max(0, size - have_part):
                reserve_label = ic.fmt_size(reserve) if reserve else "disabled"
                log(f"[EP {tag}] not enough free space (needs {ic.fmt_size(size)}, free {ic.fmt_size(free)}, minimum reserve {reserve_label}) - stopping here.")
                log("Change Settings > Minimum free disk space (set 0 MB to disable the reserve), or choose another download drive.")
                for it2, f2, d2 in todo[pos:]:
                    if not already_have(f2, it2, d2):
                        results.append((ep_tag(it2), "NOSPACE", ""))
                disk_full = True
                break
        log(f"[EP {tag}] {dest.name}")
        log(f"  source: {it['name']} ({ic.fmt_size(it.get('size', 0))})")
        try:
            folder.mkdir(parents=True, exist_ok=True)
            if already_have(folder, it, dest):
                log("  already downloaded, skipping")
                results.append((tag, "SKIPPED", ""))
                continue
            for attempt in (1, 2):
                try:
                    fetch_file(site, it, dest)
                    break
                except W.BrowserClosed:
                    if attempt == 2:
                        raise
                    log("  the browser window was closed - opening it again")
                    site.ctx = None
                    site.ensure_browser()
            mb = dest.stat().st_size / 1024 ** 2
            log(f"  -> OK ({mb:.0f} MB)")
            results.append((tag, "OK", ""))
        except NonRetryable as e:
            log(f"  -> FAILED: {e}")
            results.append((tag, "FAILED", str(e)))
        except SiteError as e:
            log(f"  -> FAILED: {e}")
            results.append((tag, "FAILED", str(e)))
        except W.BrowserClosed:
            log("  -> FAILED: the browser window was closed")
            results.append((tag, "FAILED", "browser closed"))
        except OSError as e:
            if getattr(e, "errno", None) == 28 or "space" in str(e).lower():
                reserve_label = ic.fmt_size(reserve) if reserve else "disabled"
                log(f"  -> the disk is full - stopping here (configured minimum free space: {reserve_label}).")
                log("Change Settings > Minimum free disk space, set it to 0 MB to disable the reserve, or choose another drive.")
                for it2, f2, d2 in todo[pos:]:
                    if not already_have(f2, it2, d2):
                        results.append((ep_tag(it2), "NOSPACE", ""))
                disk_full = True
                break
            log(f"  -> FAILED: {e}")
            results.append((tag, "FAILED", str(e)))

    ok = [r for r in results if r[1] == "OK"]
    skipped = [r for r in results if r[1] == "SKIPPED"]
    bad = [r for r in results if r[1] == "FAILED"]
    nospace = [r for r in results if r[1] == "NOSPACE"]
    lines = ["", "=" * 50, f"Done: {len(ok)} downloaded, {len(skipped)} already there, {len(bad)} failed."]
    if disk_full:
        lines.append(f"STOPPED: the disk is full. {len(nospace)} episode(s) were NOT downloaded: "
                     + ", ".join(t for t, _, _ in nospace))
        lines.append("Free some space (or choose another folder) and run it again - finished episodes are skipped.")
    if bad:
        lines.append("Episodes that need attention:")
        lines += [f"  {t}: {why}" for t, _, why in bad]
        lines.append("Run it again - finished episodes are skipped and partial files continue.")
    elif not disk_full:
        lines.append("All episodes done.")
    rep = "\n".join(lines)
    log(rep)
    try:
        (out / "report_111477.txt").write_text(rep, encoding="utf-8")
    except OSError:
        pass
    return 1 if (bad or disk_full) else 0


# =============================================================================
# Audio language of each version: read the first bytes of ONE episode per version
# =============================================================================
LAST_TRACKS = ""
HEAD_BYTES = (2 * 1024 ** 2, 6 * 1024 ** 2)
FAKE_FTYP = (16).to_bytes(4, "big") + b"ftypisom" + b"\0" * 4


class Refused(Exception):
    pass


def read_range(site, url, start, length):
    """Read `length` bytes at `start` (HTTP Range). Never downloads more than that. Raises Refused."""
    # Improvement 4: check cooldown before range reads (audio probing)
    if cooldown.is_cooled_down(url):
        raise Refused("rate limited - waiting for cooldown to expire")
    headers = {"User-Agent": site.ua, "Referer": ic.origin_of(url) + "/", "Range": f"bytes={start}-{start + length - 1}"}
    try:
        r = requests.get(url, headers=headers, cookies=site.cookies or None, stream=True, timeout=(15, 45))
    except requests.RequestException as e:
        raise Refused(str(e))
    try:
        ctype = r.headers.get("content-type", "")
        if r.status_code == 429 or (r.status_code in (403, 503) and "html" in ctype):
            snippet = next(r.iter_content(8000), b"").decode("utf-8", "ignore")
            if is_banned(r.status_code, snippet):
                raise RateLimited(ban_message(snippet))
            raise Refused(f"HTTP {r.status_code}")
        if r.status_code >= 400 or "text/html" in ctype:
            raise Refused(f"HTTP {r.status_code}")
        if start > 0 and r.status_code != 206:
            raise Refused("the server ignores partial reads")
        buf = bytearray()
        for chunk in r.iter_content(65536):
            buf += chunk
            if len(buf) >= length:
                break
        return bytes(buf[:length])
    finally:
        r.close()


RANGE_JS = """async ([url, start, len]) => {
  try {
    const r = await fetch(url, {headers: {Range: `bytes=${start}-${start + len - 1}`}, credentials: 'include'});
    if (!r.ok) return {status: r.status};
    if ((r.headers.get('content-type') || '').includes('text/html')) return {status: r.status, html: true};
    const reader = r.body.getReader();
    const chunks = []; let got = 0;
    while (got < len) { const x = await reader.read(); if (x.done) break; chunks.push(x.value); got += x.value.length; }
    try { await reader.cancel(); } catch (e) {}
    const n = Math.min(got, len), buf = new Uint8Array(n); let o = 0;
    for (const c of chunks) { const t = Math.min(c.length, n - o); buf.set(c.subarray(0, t), o); o += t; if (o >= n) break; }
    let bin = '';
    for (let i = 0; i < n; i += 32768) bin += String.fromCharCode.apply(null, buf.subarray(i, i + 32768));
    return {status: r.status, b64: btoa(bin)};
  } catch (e) { return {status: 0, error: String(e)}; }
}"""


def read_range_browser(site, url, start, length):
    """Same as read_range, but done by the real browser (its own network stack + cookies): used when the
    plain download is refused with 403. Only `length` bytes are ever read - the rest is cancelled."""
    import base64
    site.ensure_browser()
    page = site.page
    if ic.origin_of(url) not in (page.url or ""):
        site.clearance(ic.dir_url(ic.origin_of(url), *ic.classify_url(url).segments[:-1]),
                       "the site asks for a robot check")
        page = site.page
    res = page.evaluate(RANGE_JS, [url, start, length])
    DLOG(f"browser range read: status={res.get('status')} err={res.get('error')} html={res.get('html')} "
         f"bytes={len(res.get('b64', '')) * 3 // 4}")
    if res.get("status") not in (200, 206) or "b64" not in res:
        raise Refused(f"browser read: HTTP {res.get('status')} {res.get('error') or ''}".strip())
    if start > 0 and res["status"] != 206:
        raise Refused("the server ignores partial reads")
    return base64.b64decode(res["b64"])


def read_any(site, url, start, length):
    if not getattr(site, "range_in_browser", False):
        try:
            return read_range(site, url, start, length)
        except Refused as e:
            DLOG(f"plain range read refused ({e}) - using the browser for the language check")
            site.range_in_browser = True
    return read_range_browser(site, url, start, length)


def probe_one(site, url, size):
    """-> (status, text): status 'ok' | 'unknown'; text like 'Hebrew' ('' when the file does not say)."""
    for want in HEAD_BYTES:
        buf = read_any(site, url, 0, want)
        tracks, need = ic.audio_tracks(buf, size)
        if need:                         # mp4 with the 'moov' box further into the file
            chunk = read_any(site, url, need[0], need[1])
            tracks, _ = ic.audio_tracks(FAKE_FTYP + chunk, 0)
            if tracks is None:
                break
        if tracks is not None:
            txt = ic.audio_summary(tracks)
            global LAST_TRACKS
            LAST_TRACKS = ", ".join((c or "no tag") + (f" '{n}'" if n else "") for c, n in tracks) or "no audio track found"
            return ("ok" if txt else "unknown"), txt
        if len(buf) < want:              # the whole file was shorter than the read: nothing more to read
            break
    return "unknown", ""


def run_langs(args, site):
    global LAST_TRACKS
    items = ic.load_json(args.langs)
    out = {}
    log(f"Checking the audio language of {len(items)} version(s) (only the first bytes of one file each) ...")
    refused = 0
    for it in items:
        site.throttle(1.5)
        LAST_TRACKS = ""
        try:
            for attempt in (1, 2):
                try:
                    status, txt = probe_one(site, it["url"], it.get("size", 0))
                    break
                except Refused as e:
                    if attempt == 2:
                        raise
                    DLOG(f"langs: refused ({e}), asking the browser for clearance")
                    site.clearance(ic.dir_url(ic.origin_of(it["url"]), *ic.classify_url(it["url"]).segments[:-1]),
                                   "the site asks for a robot check")
        except Refused as e:
            refused += 1
            status, txt = "failed", ""
            log(f"  could not read the start of {it['url'].rsplit('/', 1)[-1]}: {e}")
        except RateLimited as e:
            log("ERROR: " + str(e))
            out["_blocked"] = {"status": "blocked", "langs": ""}
            break
        out[it["key"]] = {"status": status, "langs": txt}
        if txt:
            log(f"  {it['key']}: {txt}")
        else:
            log(f"  {it['key']}: the file does not say (audio tracks: {LAST_TRACKS or 'could not be read'})")
        if args.json_out:
            ic.dump_json(args.json_out, out)
    if args.json_out:
        ic.dump_json(args.json_out, out)
    return 0


# =============================================================================
# Probe (diagnostics for when a download does not work)
# =============================================================================
def run_probe(args, site):
    url = args.probe
    info = ic.classify_url(url)
    rep = []

    def say(s=""):
        rep.append(s)
        log(s)

    say(f"PROBE {url}")
    target = url
    if info.kind != "file":
        data = collect(site, url, {1} if info.kind == "show" else None)
        first = next((v for s in data["seasons"] for v in s["variants"]), None)
        if not first:
            say("no files found")
            return 1
        target = first["url"]
        say(f"first file: {first['name']}")
    for label, cookies in (("plain, no cookies", None), ("plain + browser cookies", site.cookies or None)):
        if label.endswith("cookies") and not site.cookies:
            site.clearance(ic.dir_url(ic.origin_of(target), *ic.classify_url(target).segments[:-1]),
                           "probing: getting browser cookies")
            cookies = site.cookies or None
        try:
            r = requests.get(target, headers={"User-Agent": site.ua, "Range": "bytes=0-1023",
                                              "Referer": ic.origin_of(target) + "/"},
                             cookies=cookies, timeout=30, stream=True)
            say(f"{label}: HTTP {r.status_code} type={r.headers.get('content-type')} "
                f"len={r.headers.get('content-length')} range={r.headers.get('content-range')} "
                f"cf-mitigated={r.headers.get('cf-mitigated')}")
            r.close()
        except requests.RequestException as e:
            say(f"{label}: error {e}")
    say(f"cookies: {sorted(site.cookies)}")
    say("=> direct download " + ("MAY work" if "HTTP 206" in "\n".join(rep) else "does NOT work without the browser"))
    Path(args.out or ".").mkdir(parents=True, exist_ok=True)
    report_dir = Path(args.out) if args.out else Path(os.environ.get("WITDL_LOG_DIR") or ".")
    report_dir.mkdir(parents=True, exist_ok=True)
    (report_dir / "probe_report.txt").write_text("\n".join(rep), encoding="utf-8")
    return 0


# =============================================================================
def build_parser():
    ap = argparse.ArgumentParser(description="Downloader for 'Index of' file sites (a.111477.xyz)")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--find", help="show name to look for")
    g.add_argument("--list", help="show/season URL to list")
    g.add_argument("--download", help="plan.json written by the window app")
    g.add_argument("--auto", help="show/season URL: list, choose and download in one go")
    g.add_argument("--probe", help="diagnose how downloads from this URL behave")
    g.add_argument("--tmdb-match", help="json file with a TMDB reference (written by the window app): find its folders")
    g.add_argument("--langs", help="json file [{key,url,size}]: read the audio language of each file's first bytes")
    ap.add_argument("--category", default="auto", help="auto | " + " | ".join(ic.CATEGORIES))
    ap.add_argument("--year", type=int)
    ap.add_argument("--deep", action="store_true", help="--tmdb-match: also read directories that are not saved yet")
    ap.add_argument("--origin", default=ic.DEFAULT_ORIGIN)
    ap.add_argument("--json-out", help="where to write the JSON result (--find / --list)")
    ap.add_argument("--seasons", default="", help="--auto / --list: seasons to use, e.g. 1,2 (default all)")
    ap.add_argument("--episodes", default="", help="--auto: episodes to use, e.g. 1-6 (default all)")
    ap.add_argument("--profile", default="balanced", choices=sorted(ic.PROFILES))
    ap.add_argument("--min-res", type=int, default=720)
    ap.add_argument("--container", default="", choices=["", "mkv", "mp4"])
    ap.add_argument("--groups", default="", help="preferred release groups, comma separated")
    ap.add_argument("--strict", action="store_true", help="never mix releases inside a season")
    ap.add_argument("--template", default="{show} - S{season:02}E{episode:02}{ext}",
                    help="file name template, or 'original' to keep the site's names")
    ap.add_argument("--layout", default="flat", choices=["flat", "plex"])
    ap.add_argument("--out", help="output folder")
    ap.add_argument("--links-only", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--wait", type=int, default=180, help="seconds to wait for a robot check (default 180)")
    ap.add_argument("--show-browser", action="store_true")
    ap.add_argument("--browser", default="auto", choices=["auto"] + W.BROWSER_DEFAULT_ORDER)
    ap.add_argument("--detailed-log", action="store_true")
    return ap


MODE_ARGS = ("find", "list", "download", "auto", "probe", "tmdb_match", "langs")


def run():
    parser = build_parser()
    args = parser.parse_args()
    for m in MODE_ARGS:                      # an explicitly given but blank value must not silently do nothing and exit 0
        v = getattr(args, m)
        if v is not None and not str(v).strip():
            parser.error(f"--{m.replace('_', '-')} needs a value (e.g. a show or season link / file name), but it was empty.")
    G.args = args
    G.hidden_mode = not args.show_browser
    W.start_command_reader()
    if args.detailed_log:
        DLOG.enable(Path(args.out or ".") / "debug_111477")
    site = Site(args)
    code = 0
    try:
        if args.find:
            hits = find_show(site, args.find, args.category, args.year, args.origin)
            log(f"{len(hits)} match(es)")
            for h in hits:
                log(f"  {h['score']:5.1f}  [{h['category']}] {h['name']}  ({h['how']})")
            if args.json_out:
                ic.dump_json(args.json_out, hits)
        elif args.tmdb_match:
            ref = ic.load_json(args.tmdb_match)
            res = match_tmdb(site, ref, args.category, args.deep, args.origin)
            log(f"{len(res['hits'])} match(es)")
            for h in res["hits"]:
                log(f"  {h['score']:5.1f}  [{h['category']}] {h['name']}  ({h['how']})")
            if args.json_out:
                ic.dump_json(args.json_out, res)
        elif args.list:
            data = collect(site, args.list, parse_ranges(args.seasons))
            n = sum(len(s["variants"]) for s in data["seasons"])
            log(f"{data['show']}: {len(data['seasons'])} season(s), {n} file(s)")
            if args.json_out:
                ic.dump_json(args.json_out, data)
        elif args.download:
            code = run_download(args, ic.load_json(args.download), site)
        elif args.auto:
            data = collect(site, args.auto, parse_ranges(args.seasons))
            prof = ic.Profile(name=args.profile, min_res=args.min_res, container=args.container,
                              groups=[g for g in args.groups.split(",") if g], strict=args.strict)
            eps_wanted = parse_ranges(args.episodes)
            items = []
            for s in data["seasons"]:
                eps = data_to_eps(s)
                if eps_wanted:
                    eps = {k: v for k, v in eps.items() if k[1] in eps_wanted}
                ch = ic.select_season(eps, prof)
                for c in ch:
                    log(f"S{c.season:02}E{c.episode or 0:02}  "
                        + (c.chosen.label() if c.chosen else "MISSING") + (f"   <- {'; '.join(c.flags)}" if c.flags else ""))
                items += ic.plan_items(ch)
            plan = {"show": data["show"], "out": args.out or os.environ.get("WITDL_DOWNLOADS_DIR") or "downloads", "items": items,
                    "template": args.template, "layout": args.layout}
            if args.dry_run:
                log(f"\n(dry run) {len(items)} files, about {ic.fmt_size(sum(i['size'] for i in items))}")
            else:
                code = run_download(args, plan, site)
        elif args.probe:
            code = run_probe(args, site)
        elif args.langs:
            code = run_langs(args, site)
    except SiteError as e:
        log(f"ERROR: {e}")
        code = 1
    finally:
        site.close()
    return code


def main():
    try:
        sys.exit(run())
    except SystemExit:
        raise
    except KeyboardInterrupt:
        print("\nStopped by user.", flush=True)
        sys.exit(130)
    except Exception as e:
        print(f"\nUNEXPECTED ERROR: {W.friendly_error(e)}", flush=True)
        try:
            Path("crash_111477.log").write_text(traceback.format_exc(), encoding="utf-8")
            print("Details saved in crash_111477.log - please send that file.", flush=True)
        except OSError:
            pass
        sys.exit(1)


if __name__ == "__main__":
    main()
