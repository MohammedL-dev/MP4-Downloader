"""
app_backend.py - everything the new window needs, with NO GUI toolkit inside.

  * Settings        : settings.json (same keys as the old Tk window, so saved preferences survive)
  * JobTracker      : turns the plain-text output of witanime_dl.py / index_dl.py into structured progress
  * Api             : the object the HTML front-end talks to (pywebview js_api, or the dev server)

The downloading engines (witanime_dl.py, index_dl.py, index_core.py) are NOT changed: like the old
window, this module starts them as separate processes and reads what they print.
"""
import codecs
import json
import logging
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import importlib.util
from pathlib import Path

import index_core as ic
import tmdb_client
import wit_search
from witanime_gui import (APP_DIR, BROWSER_CHOICES, HOSTS, IS_WIN, NO_WINDOW, URL_RE, LineFeeder,
                          console_python, kill_tree)
import db
import history_sync
import security
from profiles import UserPreferences, select_best_version
from queue_manager import QueueManager
from watchlist_manager import WatchlistManager
from library_manager import LibraryManager
from subtitle_manager import (SubtitleManager, inspect_embedded_subtitles, normalize_lang,
                              parse_lang_from_filename)
from mediaserver_client import MediaServerClient

logger = logging.getLogger("app_backend")


APP_VERSION = "2.1.9"
SETTINGS_PATH = Path(os.environ.get("WITDL_SETTINGS") or (APP_DIR / "settings.json"))
SCRIPT_WIT = Path(os.environ.get("WITDL_ENGINE_WIT") or (APP_DIR / "witanime_dl.py"))
SCRIPT_IDX = Path(os.environ.get("WITDL_ENGINE_IDX") or (APP_DIR / "index_dl.py"))
PLAN_FILE = Path(os.environ.get("WITDL_PLAN_FILE") or (APP_DIR / "plan_111477.json"))
SESSION_FILE = Path(os.environ.get("WITDL_SESSION") or (APP_DIR / "session.json"))
SESSION_VERSION = 1

DEFAULT_PRIORITY = ["mediafire", "workupload", "gofile", "wahmi", "mp4upload", "hexload"]
SERVER_INFO = {
    "mediafire": ("Mediafire", "Starts right away.", False),
    "workupload": ("Workupload", "Starts right away.", False),
    "gofile": ("Gofile", "Starts right away. No percentage while downloading.", False),
    "wahmi": ("Wahmi", "Makes you wait about 60 seconds first. Other episodes keep going meanwhile.", False),
    "mp4upload": ("Mp4upload", "Experimental", True),
    "hexload": ("Hexload", "Experimental", True),
}
NAMING = {"clean": "{show} - S{season:02}E{episode:02}{ext}", "original": "original"}
CATEGORY_LABELS = {"anime": "Anime", "tvs": "TV series", "kdrama": "Korean drama", "asiandrama": "Asian drama",
                   "movies": "Movie", "misc": "Other"}

DEFAULTS = {
    "source": "wit", "theme": "light", "show_ratings": True,
    "wizard_completed": False,
    "batch_size": 7,
    "minimum_free_disk_space_mb": 300,
    # WitAnime
    "wit_query": "", "wit_recent_searches": [], "url": "", "wit_mode": "onward", "start": "", "end": "", "quality": "FHD", "allow_lower": False,
    "server_checks": {k: (k not in ("mp4upload", "hexload")) for k in DEFAULT_PRIORITY},
    "server_priority": DEFAULT_PRIORITY, "parallel": 3, "unzip": True, "keep_zip": False,
    "links_only": False, "detailed": False, "show_browser": False, "browser": "auto",
    "dir": str(Path.home() / "Downloads" / "WitAnime"),
    # 111477
    "idx_query": "", "idx_category": "auto", "idx_naming": NAMING["clean"], "idx_layout": "flat",
    "dir_idx": str(Path.home() / "Downloads" / "Series"),
    "idx_links_only": False, "idx_detailed": False,
    "auto_audio_check": False,
    "update_dismissed_version": "",
    # Smart Profiles & Preferences
    "profile": "balanced",
    "pref_min_res": 720,
    "pref_target_res": 1080,
    "pref_codec": "x265",
    "pref_container": "mkv",
    "pref_audio": "",
    "pref_groups": [],
    "pref_consistent": True,
    # Subtitles
    "sub_auto": False,
    "sub_langs": ["en", "ar"],
    "sub_provider": "opensubtitles",
    "sub_api_key_enc": "",
    # Media Server
    "ms_type": "plex",
    "ms_url": "",
    "ms_token_enc": "",
    "ms_library_id": "",
    "ms_auto_refresh": False,
    # Library Folders
    "lib_folders": [str(Path.home() / "Downloads" / "WitAnime"), str(Path.home() / "Downloads" / "Series")],
}

# old window stored the priority as the label of a drop-down; map it to the new ordered list
_OLD_ORDERS = {
    "Mediafire, Workupload, Gofile, Wahmi": DEFAULT_PRIORITY,
    "Workupload first": ["workupload", "mediafire", "gofile", "wahmi", "mp4upload", "hexload"],
    "Gofile first": ["gofile", "mediafire", "workupload", "wahmi", "mp4upload", "hexload"],
    "Wahmi first": ["wahmi", "mediafire", "workupload", "gofile", "mp4upload", "hexload"],
}

# ---------------------------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------------------------
def save_error_text(e):
    """Short, actionable, path-free explanation of why settings.json could not be written."""
    import errno
    if isinstance(e, PermissionError):
        return "Permission denied: the settings file or its folder is read-only. Move the program to a folder you can write to."
    if isinstance(e, FileNotFoundError):
        return "The folder for the settings file no longer exists."
    if getattr(e, "errno", None) == errno.ENOSPC or "no space" in str(e).lower():
        return "The disk is full, so the settings could not be saved."
    return f"The settings could not be written to disk ({type(e).__name__})."


class Settings:
    save_error = ""                      # "" = the last write succeeded; otherwise why it failed

    def __init__(self, path=SETTINGS_PATH):
        self.path, self.lock = Path(path), threading.Lock()
        self.data = self._load()
        if getattr(self, "_needs_minimum_free_space_migration", False):
            self.update({"minimum_free_disk_space_mb": self.data["minimum_free_disk_space_mb"]})

    def _load(self):
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(saved, dict):
                saved = {}
        except Exception:
            saved = {}
        self._needs_minimum_free_space_migration = "minimum_free_disk_space_mb" not in saved
        d = json.loads(json.dumps(DEFAULTS))
        d.update({k: v for k, v in saved.items() if k in DEFAULTS or k in ("idx_layout",)})
        d["server_checks"] = {**DEFAULTS["server_checks"], **(saved.get("server_checks") or {})}
        if "server_priority" not in saved and saved.get("server_order") in _OLD_ORDERS:
            d["server_priority"] = list(_OLD_ORDERS[saved["server_order"]])
        pr = [s for s in d["server_priority"] if s in DEFAULT_PRIORITY]
        d["server_priority"] = pr + [s for s in DEFAULT_PRIORITY if s not in pr]
        if "wit_mode" not in saved:
            d["wit_mode"] = "range" if (str(saved.get("start", "")).strip() or str(saved.get("end", "")).strip()) else "onward"
        try:
            d["minimum_free_disk_space_mb"] = max(0, min(1048576, int(d["minimum_free_disk_space_mb"])))
        except Exception:
            d["minimum_free_disk_space_mb"] = 300
        try:
            d["parallel"] = max(1, min(8, int(d["parallel"])))
        except Exception:
            d["parallel"] = 3
        if d["quality"] not in ("FHD", "HD", "SD"):
            d["quality"] = "FHD"
        if d["source"] not in ("wit", "idx"):
            d["source"] = "wit"
        if d["theme"] not in ("light", "dark", "system"):
            d["theme"] = "light"
        self._extra = {k: v for k, v in saved.items() if k not in d}      # keep unknown keys untouched
        return d

    def update(self, patch):
        with self.lock:
            for k, v in (patch or {}).items():
                if k in DEFAULTS:
                    if k == "minimum_free_disk_space_mb":
                        try: v = max(0, min(1048576, int(v)))
                        except (TypeError, ValueError): v = 300
                    self.data[k] = v
            tmp = self.path.with_suffix(".tmp")
            try:
                tmp.write_text(json.dumps({**self._extra, **self.data}, indent=1, ensure_ascii=False), encoding="utf-8")
                tmp.replace(self.path)          # atomic: the old file stays intact if anything above fails
                self.save_error = ""
            except Exception as e:
                self.save_error = save_error_text(e)
                try:
                    tmp.unlink()
                except OSError:
                    pass
            # In-memory values always reflect what the person just chose for this session; `save_error` says whether they reached the disk.
            return dict(self.data)

    def get(self, key, default=None):
        with self.lock:
            return self.data.get(key, default)

    def snapshot(self):
        with self.lock:
            return json.loads(json.dumps(self.data))


# ---------------------------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------------------------
def pretty_title(slug):
    s = re.sub(r"[-_]+", " ", slug or "").strip()
    return " ".join(w.capitalize() if w.islower() else w for w in s.split()) or slug


def fmt_size(n):
    return ic.fmt_size(n) if n else ""


def _nearest_existing(p: Path):
    p = p.expanduser()
    while not p.exists():
        if p.parent == p:
            return None
        p = p.parent
    return p


_BAD_PATH = re.compile(r'[<>"|?*\x00-\x1f]')


def validate_folder(path):
    path = (path or "").strip()
    if not path:
        return {"ok": False, "message": "Choose a folder where the files will be saved."}
    p = Path(path).expanduser()
    tail = str(p)[2:] if IS_WIN and re.match(r"^[A-Za-z]:", str(p)) else str(p)
    if _BAD_PATH.search(tail):
        return {"ok": False, "message": "This folder name contains characters Windows does not allow."}
    if p.exists() and not p.is_dir():
        return {"ok": False, "message": "That path is a file, not a folder."}
    base = _nearest_existing(p)
    if base is None or not base.is_dir():
        return {"ok": False, "message": "That drive or location does not exist."}
    if not os.access(str(base), os.W_OK):
        return {"ok": False, "message": "You do not have permission to save files here."}
    try:
        free = shutil.disk_usage(str(base)).free
    except OSError:
        free = None
    exists = p.exists()
    return {"ok": True, "exists": exists, "free": free, "free_text": fmt_size(free) if free else "",
            "message": ("" if exists else "This folder does not exist yet - it will be created.")}


def ep_tag(it):
    """Same tag the 111477 engine prints in '[EP S01E01]' (kept in sync with index_dl.ep_tag)."""
    if it.get("episode") is None:
        return "FILE"
    t = f"S{(it.get('season') or 0):02}E{it['episode']:02}"
    if it.get("episode_end") and it["episode_end"] != it["episode"]:
        t += f"-E{it['episode_end']:02}"
    return t


def compress(nums):
    out, i = [], 0
    while i < len(nums):
        j = i
        while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
            j += 1
        out.append(f"E{nums[i]:02}" if i == j else f"E{nums[i]:02}-E{nums[j]:02}")
        i = j + 1
    return ", ".join(out)


# ---------------------------------------------------------------------------------------------
# Output -> structured progress
# ---------------------------------------------------------------------------------------------
STAGES = {
    "preparing": "Preparing",
    "searching": "Searching for download links",
    "contacting": "Contacting server",
    "countdown": "Waiting for server",
    "downloading": "Downloading",
    "extracting": "Extracting",
    "verifying": "Verifying download",    # Improvement 10
}
FRIENDLY_RESULT = {
    "DEAD": "The file has been removed from the download server.",
    "NOT AVAILABLE": "This quality is not offered on the servers you selected.",
    "NOT FOUND": "The episode page does not exist on the website.",
    "FAILED": "Every selected server failed for this episode.",
    "TIMEOUT": "The server took too long to answer.",
    "ERROR": "Something went wrong with this episode.",
    "STOPPED": "Stopped before it finished.",
    "NOSPACE": "There was not enough free disk space.",
}
_RES_RE = re.compile(r"^(?:\[EP (?P<ep>\S+)\])?\s*-> (?P<st>[A-Z][A-Z ]*[A-Z]|[a-z][^:(]*?)(?:: (?P<d>.*)| \((?P<mb>\d+) MB\))?\s*$")
_PROG_RE = re.compile(r"(\d+(?:\.\d+)?)\s*MB\s*(?:(\d+(?:\.\d+)?)\s*%)?")


def explain_error(status, detail, raw_text=None):
    """
    Transforms any technical failure into a human-friendly diagnosis:
    Returns dict:
      - title: Short friendly headline
      - what_happened: Clear explanation of what went wrong in plain language
      - safety: Reassurance about file safety
      - action: Actionable next step for the user
      - can_retry: Boolean indicating whether retrying may resolve the issue
      - technical: Raw error message / technical diagnostics
    """
    raw = (raw_text or detail or str(status)).strip()
    low = raw.lower()

    # 1. Rate limiting / Cloudflare 1015 / 429
    if "1015" in low or "rate limited" in low or "429" in low or "too many requests" in low:
        return {
            "title": "Slow Down: Website Limiting Requests",
            "what_happened": "The website is temporarily limiting requests. Please wait a bit before trying again.",
            "safety": "Your files are safe. Already completed episodes were saved to your folder and won't be re-downloaded.",
            "action": "Please wait about 15 to 30 minutes before downloading again so the site limitation clears automatically.",
            "can_retry": True,
            "technical": raw
        }

    # 2. Disk space full
    if ("disk" in low and ("full" in low or "space" in low)) or "no space" in low or "errno 28" in low or status == "NOSPACE":
        return {
            "title": "Drive Out of Space",
            "what_happened": "There was not enough free disk space.",
            "safety": "All your existing downloads and files are completely safe.",
            "action": "Free up some space on your drive or choose a different folder in Settings, then click Retry.",
            "can_retry": True,
            "technical": raw
        }

    # 3. Connection / Network errors
    if any(k in low for k in ("no internet", "did not answer", "connection error", "timeout", "network", "getaddrinfo", "timed out", "unreachable")) or status == "TIMEOUT":
        return {
            "title": "Internet Connection Interrupted",
            "what_happened": "The website did not answer. Check your internet connection.",
            "safety": "Your files are safe. Completed episodes are preserved and interrupted files will resume.",
            "action": "Check your internet connection or Wi-Fi, then click Retry to continue.",
            "can_retry": True,
            "technical": raw
        }

    # 4. Robot check / Captcha / Turnstile
    if "robot check" in low or "captcha" in low or "turnstile" in low or "challenge" in low:
        return {
            "title": "Verification Needed",
            "what_happened": "A robot check was not completed in time.",
            "safety": "Your downloads are safe and your progress is saved.",
            "action": "Click Retry. When the browser window pops up, complete the verification box so the download can proceed.",
            "can_retry": True,
            "technical": raw
        }

    # 5. Helper browser closed
    if "browser window" in low and "closed" in low:
        return {
            "title": "Browser Helper Was Closed",
            "what_happened": "The browser window was closed during the download.",
            "safety": "Your downloaded files are completely safe.",
            "action": "Click Retry to restart the download. You can minimize the helper window, but avoid closing it.",
            "can_retry": True,
            "technical": raw
        }

    # 6. Archive unzipping error
    if "could not unzip" in low or "damaged zip" in low:
        return {
            "title": "Could Not Extract Archive",
            "what_happened": "Downloaded, but the ZIP file could not be extracted. The ZIP was kept.",
            "safety": "The original ZIP file is preserved safely in your download folder so no data was lost.",
            "action": "You can open and extract the file manually from your download folder, or click Retry to download again.",
            "can_retry": True,
            "technical": raw
        }

    # 7. Permission / Access denied
    if "permission denied" in low or "access is denied" in low or "winerror 5" in low:
        return {
            "title": "Folder Permission Issue",
            "what_happened": "Windows would not let the program write to this folder.",
            "safety": "None of your files were modified or damaged. Existing downloads remain completely safe.",
            "action": "Please choose a standard folder like your Downloads or Videos folder in Settings, then click Retry.",
            "can_retry": True,
            "technical": raw
        }

    # 8. File removed or dead link
    if status == "DEAD" or "removed" in low or "deleted" in low or "404" in low:
        return {
            "title": "File Not Found on Server",
            "what_happened": "The file has been removed from the download server.",
            "safety": "All other episodes and existing files are safe.",
            "action": "Try selecting a different download server or resolution in Settings, or try another source.",
            "can_retry": False,
            "technical": raw
        }

    # 9. Quality not available
    if status == "NOT AVAILABLE" or "quality is not offered" in low or ("quality" in low and "unavailable" in low):
        return {
            "title": "Quality Not Available",
            "what_happened": "This quality is not offered on the servers you selected.",
            "safety": "All your existing downloads remain safe.",
            "action": "Turn on 'If a quality is not available, use a lower one' in Settings or select HD / SD, then retry.",
            "can_retry": True,
            "technical": raw
        }

    if status == "NOT FOUND":
        return {
            "title": "Episode Page Not Found",
            "what_happened": "The episode page does not exist on the website.",
            "safety": "All your existing downloads remain safe.",
            "action": "Check if the series is still available on the site, or try searching with another name.",
            "can_retry": False,
            "technical": raw
        }

    if status == "FAILED":
        return {
            "title": "Download Failed on All Servers",
            "what_happened": "Every selected server failed for this episode.",
            "safety": "Completed episodes remain safely stored on your computer.",
            "action": "Try enabling additional download servers in Settings and retry.",
            "can_retry": True,
            "technical": raw
        }

    if status == "STOPPED":
        return {
            "title": "Download Stopped",
            "what_happened": "Stopped before it finished.",
            "safety": "Any episodes that completed before stopping were saved safely.",
            "action": "Click Run again or Resume whenever you are ready.",
            "can_retry": True,
            "technical": raw
        }

    # 10. Default / Generic fallback
    fb = FRIENDLY_RESULT.get(status, "This episode could not be downloaded.")
    return {
        "title": "Download Issue",
        "what_happened": fb,
        "safety": "Your files are safe. Any completed episodes have already been saved to your download folder.",
        "action": "Click Retry to try again, or check the diagnostic details below if the problem persists.",
        "can_retry": True,
        "technical": raw
    }


def friendly_failure(status, detail):
    return explain_error(status, detail, detail)["what_happened"]


def find_episode_file(dest_dir, ep_id, title=""):
    """Locate the actual downloaded media file on disk for a given episode."""
    if not dest_dir:
        return None
    try:
        base = Path(dest_dir).expanduser().resolve()
        if not base.exists() or not base.is_dir():
            return None
        ep_str = str(ep_id).strip()
        ep_num = int(ep_str) if ep_str.isdigit() else None
        if ep_num is not None:                   # WitAnime files are always "E05 - name": match that exactly first
            exact = history_sync.find_episode_file("wit", base, 1, ep_num)
            if exact:
                return exact
        exts = {".mkv", ".mp4", ".avi", ".webm", ".ts"}
        # Check files in dest and one level down
        cands = [p for p in base.glob("*") if p.is_file()]
        for sub in base.glob("*"):
            if sub.is_dir():
                cands.extend([p for p in sub.glob("*") if p.is_file()])
        for p in cands:
            if p.suffix.lower() in exts:
                nl = p.name.lower()
                stem = p.stem.lower()
                if ep_num is not None:
                    if (f"e{ep_num:02d}" in nl or f"e{ep_num}" in nl or
                            f"episode {ep_num}" in nl or f"ep {ep_num}" in nl or
                            f"s01e{ep_num:02d}" in nl or
                            re.search(rf"(?:^|[^\d])0*{ep_num}(?:[^\d]|$)", stem)):
                        return str(p)
                elif ep_str.lower() in nl:
                    return str(p)
    except Exception:
        pass
    return None


def _episode_keys_from_filename(stem, source, folder_season=None):
    """Map an on-disk filename to every covered episode key.

    The parsing lives in history_sync so the "on disk" marks and the history scan can never disagree.
    """
    span = history_sync.parse_episode_span(stem, source, folder_season)
    if span is None:
        return set()
    season, first, last = span
    return history_sync.disk_keys(source, [{"season": season, "episode": first, "episode_end": last}])


class JobTracker:
    """Feed it the engine's output line by line; ask it for a JSON-friendly snapshot."""

    def __init__(self, source, title, quality_label, dest, episodes=None, links_only=False, subtitle=""):
        self.lock = threading.RLock()
        self.source, self.title, self.subtitle = source, title, subtitle
        self.quality_label, self.dest, self.links_only = quality_label, str(dest), links_only
        self.eps, self.order = {}, []
        for e in (episodes or []):
            self.add_episode(e["id"], e["label"], e.get("size"), e.get("title", ""))
        self.current = None
        self.stage = "preparing"
        self.stage_text = "Preparing"
        self.robot = False
        self.browser_visible = None
        self.status = "running"
        self.stopping = False
        self.exit_code = None
        self.errors = []
        self.disk_full = False
        self.log, self.seq = [], 0
        self.started, self.ended = time.time(), None
        self.samples = []              # (time, MB) of the file being downloaded now
        self.mb = self.percent = self.speed = None
        self.links_note = ""
        self.show_id = ""
        self.on_episode_complete = None

    # -- building blocks --------------------------------------------------------------------------
    def add_episode(self, ep_id, label, size=None, title=""):
        if ep_id not in self.eps:
            self.eps[ep_id] = {"id": ep_id, "label": label, "title": title, "status": "pending", "stage": "",
                               "detail": "", "friendly": "", "server": "", "size": size or None}
            self.order.append(ep_id)

    def _ep(self, ep_id):
        if ep_id not in self.eps:
            self.add_episode(ep_id, f"Episode {ep_id}")
        return self.eps[ep_id]

    def _set_current(self, ep_id, stage="searching"):
        self.current = ep_id
        e = self._ep(ep_id)
        if e["status"] in ("pending", "active"):
            e["status"] = "active"
        self._stage(stage, ep_id)

    def _stage(self, code, ep_id=None, text=None):
        ep_id = ep_id or self.current
        self.stage = code
        self.stage_text = text or STAGES.get(code, code)
        if ep_id and ep_id in self.eps and self.eps[ep_id]["status"] in ("pending", "active"):
            self.eps[ep_id]["stage"] = code
            self.eps[ep_id]["stage_text"] = self.stage_text
        if code != "downloading":
            self.samples, self.mb, self.percent, self.speed = [], None, None, None

    def _finish_ep(self, ep_id, status, detail=""):
        e = self._ep(ep_id)
        status = status.strip()
        e["detail"] = detail or ""
        m = re.match(r"^(\w+)/(\w+):", detail or "")
        if m:
            e["server"] = m.group(2)
        if status in ("OK", "SKIPPED") and "could not unzip" in (detail or "").lower():
            e["status"], e["friendly"] = "attention", friendly_failure("OK", detail)
        elif status == "OK":
            e["status"] = "completed"
        elif status == "SKIPPED":
            e["status"], e["friendly"] = "skipped", "Already downloaded earlier."
        elif status == "STOPPED":
            e["status"], e["friendly"] = "stopped", friendly_failure(status, detail)
        else:
            e["status"], e["friendly"] = "failed", friendly_failure(status.upper(), detail)
        if e["status"] in ("failed", "attention", "stopped"):
            e["error_info"] = explain_error(status.upper() if status else "ERROR", detail)
        else:
            e["error_info"] = None
        e["stage"] = ""
        if e["status"] == "completed" and not self.links_only and callable(self.on_episode_complete):
            try:
                self.on_episode_complete(ep_id, dict(e))
            except Exception as ex:
                logger.warning("Could not record completed episode %s: %s", ep_id, ex)
        if self.current == ep_id:
            self.robot = False
            self.samples, self.mb, self.percent, self.speed = [], None, None, None
        return e

    # -- feeding ------------------------------------------------------------------------------------
    def feed_line(self, line):
        with self.lock:
            self.seq += 1
            self.log.append((self.seq, line))
            if len(self.log) > 3000:
                del self.log[:500]
            self._parse(line)

    def feed_progress(self, text):
        with self.lock:
            m = _PROG_RE.search(text)
            if m:
                self.robot = False
                if self.stage != "downloading":
                    self._stage("downloading")
                mb = float(m.group(1))
                now = time.time()
                self.mb = mb
                self.percent = float(m.group(2)) if m.group(2) else None
                self.samples = [(t, v) for t, v in self.samples if now - t <= 6] + [(now, mb)]
                if len(self.samples) >= 2 and self.samples[-1][0] - self.samples[0][0] >= 1.0 \
                        and self.samples[-1][1] >= self.samples[0][1]:
                    dt = self.samples[-1][0] - self.samples[0][0]
                    self.speed = (self.samples[-1][1] - self.samples[0][1]) / dt      # MB per second
                if self.current:
                    e = self._ep(self.current)
                    e["mb"], e["percent"] = self.mb, self.percent
            elif "saving the file" in text.lower() and self.current:
                self._stage("downloading")

    def _parse(self, line):
        s = line.rstrip()
        t = s.strip()
        low = t.lower()
        if not t or set(t) <= set("=-"):
            return
        # engine headers ---------------------------------------------------------------------------
        m = re.match(r"Anime: (\S+) \| episodes (\d+)-(\d+) \| quality (\S+)", t)
        if m and self.source == "wit":
            lo, hi = int(m.group(2)), int(m.group(3))
            for n in range(lo, min(hi, lo + 999) + 1):
                self.add_episode(str(n), f"Episode {n}")
            self._stage("searching", None, "Getting ready")
            return
        if t.startswith(("Show:", "Saving to:")):
            return
        # per-episode lines --------------------------------------------------------------------------
        m = re.match(r"^\[EP (\S+)\]\s*(.*)$", s)
        if m:
            ep_id, rest = m.group(1), m.group(2).strip()
            rl = rest.lower()
            r = _RES_RE.match("-> " + rest[3:]) if rest.startswith("->") else None
            if r:
                self._finish_ep(ep_id, r.group("st"), r.group("d") or "")
                return
            if self.source == "wit":
                if rest == "":
                    self.robot = False
                    self._set_current(ep_id, "searching")
                elif "trying the next server" in rl:
                    self._set_current(ep_id, "searching")
                elif "timer finished" in rl or rl.startswith("downloading"):
                    self._set_current(ep_id, "downloading")
                    self.robot = False
                elif re.match(r"wahmi (ok|failed|dead|timeout|error)", rl):
                    pass                                    # the final "-> STATUS" line says the same
            else:
                if "not enough free space" in rl:
                    self.disk_full = True
                    self._finish_ep(ep_id, "NOSPACE", rest)
                    return
                if rl.startswith("->"):
                    return
                self.robot = False
                self._set_current(ep_id, "downloading")
                if rest and rest != "link saved":
                    self._ep(ep_id)["file"] = rest
            return
        # lines that belong to the current episode ---------------------------------------------------
        r = _RES_RE.match(s.lstrip()) if t.startswith("->") else None
        if r and self.current:
            st, d = r.group("st"), r.group("d") or ""
            if "disk is full" in st.lower() or "disk is full" in low:
                self.disk_full = True
                self._finish_ep(self.current, "NOSPACE", "the disk is full")
            elif st == "link saved":
                self._finish_ep(self.current, "OK", "link saved")
            else:
                self._finish_ep(self.current, st if st.isupper() else st.upper(), d or (f"{r.group('mb')} MB" if r.group("mb") else ""))
            return
        if "already downloaded, skipping" in low and self.current:
            self._finish_ep(self.current, "SKIPPED", s.strip())
            return
        if re.match(r"trying \S+ / \S+", t) and self.current:
            q, srv = re.match(r"trying (\S+) / (\S+)", t).groups()
            self._ep(self.current)["server"] = srv
            self._ep(self.current)["quality_used"] = q
            self._stage("contacting", None, f"Contacting {SERVER_INFO.get(srv, (srv,))[0]}")
            return
        if "wahmi countdown started" in low or "waiting for the wahmi countdown" in low:
            self._stage("countdown", None, "Waiting for server (Wahmi countdown, about 60 s)")
            return
        if "downloading (no progress bar" in low or low.startswith("downloading"):
            self.robot = False
            self._stage("downloading")
            return
        if "unzipping" in low:
            self._stage("extracting")
            return
        if "robot check" in low or "opened for you" in low:
            self.robot = True
            return
        if t.startswith("[browser window:"):
            self.browser_visible = "shown" in low
            return
        if "stopped by user" in low:
            self.stopping = True
            return
        if "starting the browser" in low:
            self._stage("preparing", None, "Starting the browser")
            return
        if low.startswith(("error:", "unexpected error", "could not", "no internet", "cannot save",
                           "the link must", "not enough free space for everything")):
            if not low.startswith("not enough free space for everything"):
                self.errors.append(t)
            return
        if low.startswith("stopped: the disk is full"):
            self.disk_full = True

    # -- finish ---------------------------------------------------------------------------------------
    def finish(self, code, stopped=False):
        """Improvement 8: Every operation ends in an explicit terminal state."""
        with self.lock:
            self.exit_code, self.ended, self.robot = code, time.time(), False
            self.samples, self.mb, self.percent, self.speed = [], None, None, None
            for e in self.eps.values():
                if e["status"] == "active":
                    e["status"], e["stage"] = "stopped", ""
                    e["friendly"] = "Stopped before it finished."
                elif e["status"] == "pending" and code is not None and code != 0 and not stopped and not self.stopping:
                    # Improvement 8: pending episodes after a crash get a clear status
                    e["status"], e["stage"] = "stopped", ""
                    e["friendly"] = "The download engine stopped before reaching this episode."
            c = self.counts()
            if stopped or self.stopping and code not in (0,):
                self.status = "stopped"
            elif self.links_only and code == 0:
                self.status = "completed"
            elif c["failed"] or c["attention"] or c["stopped"] or self.disk_full:
                self.status = "needs_attention" if (c["completed"] or c["skipped"]) else "failed"
            elif code not in (0, None):
                self.status = "failed"
            elif c["pending"] and c["total"]:
                self.status = "needs_attention"
            else:
                self.status = "completed"
            self.stage, self.stage_text = "done", {
                "completed": "Completed", "needs_attention": "Finished - some episodes need attention",
                "failed": "Failed", "stopped": "Stopped"}[self.status]
            self.current = None

    def counts(self):
        c = {"total": len(self.eps), "completed": 0, "skipped": 0, "failed": 0, "attention": 0,
             "stopped": 0, "active": 0, "pending": 0}
        for e in self.eps.values():
            c[e["status"]] += 1
        return c

    def headline_error(self):
        if not self.errors:
            return None
        raw = self.errors[-1]
        info = explain_error("ERROR", raw, raw)
        return {
            "friendly": info["what_happened"],
            "technical": raw,
            "title": info["title"],
            "safety": info["safety"],
            "action": info["action"],
            "can_retry": info["can_retry"]
        }

    def snapshot(self, log_from=0):
        with self.lock:
            c = self.counts()
            done = c["completed"] + c["skipped"] + c["failed"] + c["attention"] + c["stopped"]
            cur = self.eps.get(self.current) if self.current else None
            waiting = [e["id"] for e in self.eps.values() if e["status"] == "active" and e.get("stage") == "countdown"
                       and e["id"] != self.current]
            ep_list = []
            for i in self.order:
                e_copy = dict(self.eps[i])
                if e_copy["status"] in ("completed", "skipped") and not e_copy.get("file_path"):
                    found = find_episode_file(self.dest, e_copy["id"], self.title)
                    if found:
                        e_copy["file_path"] = found
                ep_list.append(e_copy)
            return {
                "source": self.source, "title": self.title, "subtitle": self.subtitle,
                "quality": self.quality_label, "dest": self.dest, "links_only": self.links_only,
                "status": self.status, "stage": self.stage, "stage_text": self.stage_text,
                "current": self.current, "current_label": cur["label"] if cur else None,
                "episodes": ep_list, "counts": c, "done": done,
                "robot_check": self.robot, "browser_visible": self.browser_visible,
                "mb": self.mb, "percent": self.percent,
                "speed": round(self.speed, 2) if self.speed is not None else None,
                "waiting_countdown": waiting, "error": self.headline_error(), "disk_full": self.disk_full,
                "started": self.started, "ended": self.ended, "exit_code": self.exit_code,
                "log": [[n, l] for n, l in self.log if n > log_from], "seq": self.seq,
            }


# ---------------------------------------------------------------------------------------------
# One engine process (download or helper) with a reader thread
# ---------------------------------------------------------------------------------------------
class EngineProc:
    def __init__(self, cmd, on_line, on_progress, on_exit, env_extra=None):
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
        if (APP_DIR / "browsers").exists() or "PLAYWRIGHT_BROWSERS_PATH" not in os.environ:
            env["PLAYWRIGHT_BROWSERS_PATH"] = str(APP_DIR / "browsers")
        env.update(env_extra or {})
        self.proc = subprocess.Popen(cmd, cwd=str(APP_DIR), env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, creationflags=NO_WINDOW)
        self.on_exit = on_exit
        self.feeder = LineFeeder(on_line, on_progress)
        self.killed = False
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()
        threading.Thread(target=self._watch, daemon=True, name="EngineProcWatch").start()

    def _watch(self):
        """Report the exit as soon as the downloader process ends.

        The reader only sees EOF when EVERY holder of the pipe is gone; a browser/ffmpeg child that outlives the
        downloader would keep it open and the queue would never move on to the next item. So wait for the process
        itself, give the reader a short grace period to drain its output, then finish."""
        code = self.proc.wait()
        self._reader.join(timeout=3.0)
        for f in (self.proc.stdout, self.proc.stdin):
            try:
                f.close()
            except Exception:
                pass
        try:
            self.on_exit(code, self.killed)
        except Exception as e:
            logger.error("Engine exit handler failed: %s", e, exc_info=True)

    def _read(self):
        dec = codecs.getincrementaldecoder("utf-8")("replace")
        try:
            while True:
                chunk = os.read(self.proc.stdout.fileno(), 4096)
                if not chunk:
                    break
                self.feeder.feed(dec.decode(chunk))
            self.feeder.feed(dec.decode(b"", final=True))
            if self.feeder.line.strip():
                self.feeder._newline()
        except Exception as e:
            self.feeder.on_line(f"[reader error] {e}")

    def send(self, text):
        try:
            self.proc.stdin.write(text.encode())
            self.proc.stdin.flush()
            return True
        except Exception:
            return False

    def kill(self):
        self.killed = True
        kill_tree(self.proc)


# ---------------------------------------------------------------------------------------------
# The API the front-end calls
# ---------------------------------------------------------------------------------------------
class Api:
    """Every public method returns a JSON-friendly dict and never raises."""

    def __init__(self, window_getter=None):
        self.settings = Settings()
        self._get_window = window_getter or (lambda: None)
        self._lock = threading.RLock()
        self.job = None            # JobTracker of the last/current download
        self.job_proc = None
        self.helper = {"id": 0, "kind": None, "running": False, "message": "", "robot_check": False,
                       "done": False, "result": None}
        self.helper_proc = None
        self.helper_log = []
        self.idx = {"data": None, "scope": None, "versions": [], "order": [], "absolute": False, "num_season": None,
                    "audio": {}, "tried": set(), "failed": set(), "checking": False}
        self._tmp = Path(tempfile.mkdtemp(prefix="witanime_"))
        self.queue_mgr = QueueManager(post_complete_hook=self._on_download_complete,
                                       episode_complete_hook=self._record_queue_episode_history)
        self.watchlist_mgr = WatchlistManager(queue_mgr=self.queue_mgr)
        self.watchlist_mgr.start_auto_checker()
        self.library_mgr = LibraryManager()
        self._start_history_watcher()

    # ------------------------------------------------------------------------------------------ app
    def _guard(fn):
        def wrapper(self, *a, **k):
            try:
                return fn(self, *a, **k)
            except Exception as e:      # the UI must never see a Python traceback
                return {"ok": False, "error": f"Unexpected problem: {e}"}
        wrapper.__name__ = fn.__name__
        wrapper.__doc__ = fn.__doc__
        return wrapper

    def _setup_problem(self, script):
        missing = [n for n in ("playwright", "requests") if importlib.util.find_spec(n) is None]
        if missing or not Path(script).exists():
            return ("Some program parts are missing (" + ", ".join(missing or [Path(script).name]) +
                    "). Close the program and start it with 'Start WitAnime Downloader.bat' (or run 'Repair setup.bat').")
        return None

    @_guard
    def get_state(self):
        st = self.settings.snapshot()
        return {"ok": True, "settings": st, "version": APP_VERSION, "is_windows": IS_WIN, "app_dir": str(APP_DIR),
                "naming": NAMING, "defaults": {k: DEFAULTS[k] for k in ("server_checks", "server_priority", "parallel", "unzip")},
                "servers": [{"id": k, "label": SERVER_INFO[k][0], "note": SERVER_INFO[k][1],
                             "experimental": SERVER_INFO[k][2]} for k in DEFAULT_PRIORITY],
                "browsers": [{"id": v, "label": l} for l, v in BROWSER_CHOICES],
                "setup_problem": self._setup_problem(SCRIPT_WIT) or self._setup_problem(SCRIPT_IDX),
                "busy": self._busy()}

    @_guard
    def save_settings(self, patch):
        st = self.settings.update(patch)
        return {"ok": True, "settings": st, "saved": not self.settings.save_error, "save_error": self.settings.save_error}

    @_guard
    def reset_settings(self):
        with self.settings.lock:
            self.settings.data = json.loads(json.dumps(DEFAULTS))
        st = self.settings.update({})
        return {"ok": True, "settings": st, "saved": not self.settings.save_error, "save_error": self.settings.save_error}

    @_guard
    def is_wizard_completed(self):
        return {"ok": True, "completed": bool(self.settings.get("wizard_completed", False))}

    @_guard
    def complete_wizard(self, prefs=None):
        p = prefs or {}
        patch = {"wizard_completed": True}
        if "dir" in p and p["dir"]:
            d = str(p["dir"]).strip()
            patch["dir"] = d
            if not p.get("dir_idx"):
                patch["dir_idx"] = str(Path(d) / "Series")
        if "dir_idx" in p and p["dir_idx"]:
            patch["dir_idx"] = str(p["dir_idx"]).strip()
        if "quality" in p and p["quality"]:
            patch["quality"] = p["quality"]
        if "allow_lower" in p:
            patch["allow_lower"] = bool(p["allow_lower"])
        if "idx_layout" in p and p["idx_layout"]:
            patch["idx_layout"] = p["idx_layout"]
        if "idx_naming" in p and p["idx_naming"]:
            patch["idx_naming"] = p["idx_naming"]
        if "batch_size" in p:
            try:
                patch["batch_size"] = int(p["batch_size"])
            except (ValueError, TypeError):
                pass
        if "pref_audio" in p:
            patch["pref_audio"] = str(p["pref_audio"]).strip()
        if "sub_auto" in p:
            patch["sub_auto"] = bool(p["sub_auto"])
        if "sub_langs" in p and isinstance(p["sub_langs"], list):
            patch["sub_langs"] = p["sub_langs"]
        if "pref_target_res" in p:
            try:
                patch["pref_target_res"] = int(p["pref_target_res"])
            except (ValueError, TypeError):
                pass
        st = self.settings.update(patch)
        return {"ok": True, "settings": st, "saved": not self.settings.save_error,
                "save_error": self.settings.save_error}

    @_guard
    def reset_wizard(self):
        st = self.settings.update({"wizard_completed": False})
        return {"ok": True, "settings": st, "saved": not self.settings.save_error}

    @_guard
    def validate_folder(self, path):
        return {"ok": True, **validate_folder(path)}

    @_guard
    def validate_wit_url(self, url):
        m = URL_RE.search((url or "").strip())
        if not m:
            return {"ok": True, "valid": False}
        slug, ep = m.group(1), int(m.group(2))
        return {"ok": True, "valid": True, "slug": slug, "title": pretty_title(slug), "episode": ep}

    @_guard
    def paste(self):
        """Read the clipboard on the Python side (works even where the web view blocks clipboard access)."""
        text = ""
        try:
            if IS_WIN:
                r = subprocess.run(["powershell", "-NoProfile", "-Command", "Get-Clipboard -Raw"],
                                   capture_output=True, text=True, timeout=6, creationflags=NO_WINDOW,
                                   encoding="utf-8", errors="replace")
                text = (r.stdout or "").strip()
            else:
                for cmd in (["wl-paste", "-n"], ["xclip", "-selection", "clipboard", "-o"], ["pbpaste"]):
                    if shutil.which(cmd[0]):
                        text = subprocess.run(cmd, capture_output=True, text=True, timeout=4).stdout.strip()
                        break
        except Exception:
            text = ""
        return {"ok": bool(text), "text": text.splitlines()[0].strip() if text else ""}

    @_guard
    def browse_folder(self, current=""):
        w = self._get_window()
        if w is None:
            return {"ok": False, "error": "No window"}
        import webview
        start = current if current and Path(current).expanduser().exists() else str(Path.home())
        res = w.create_file_dialog(webview.FOLDER_DIALOG, directory=start)
        if res:
            return {"ok": True, "path": str(res[0] if isinstance(res, (list, tuple)) else res)}
        return {"ok": False, "cancelled": True}

    @_guard
    def open_folder(self, path):
        target = Path(path or ".").expanduser()
        base = target if target.exists() else _nearest_existing(target)
        if base is None:
            return {"ok": False, "error": "That folder does not exist yet."}
        if IS_WIN:
            os.startfile(str(base))   # noqa
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(base)])
        else:
            subprocess.Popen(["xdg-open", str(base)])
        return {"ok": True, "opened": str(base)}

    @_guard
    def open_file(self, path):
        if not path:
            return {"ok": False, "error": "No file path provided."}
        target = Path(path).expanduser().resolve()
        if not target.exists() or not target.is_file():
            return {"ok": False, "error": f"The file '{target.name}' does not exist on disk."}
        if IS_WIN:
            os.startfile(str(target))
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(target)])
        else:
            subprocess.Popen(["xdg-open", str(target)])
        return {"ok": True, "opened": str(target)}

    # ------------------------------------------------------------------------------------- polling
    def _busy(self):
        return bool((self.job_proc and self.job and self.job.status == "running") or self.helper["running"])

    @_guard
    def poll(self, log_from=0):
        with self._lock:
            helper = dict(self.helper)
            audio = {k: dict(v) for k, v in self._audio_view().items()}
        job = self.job.snapshot(log_from) if self.job else None
        # Improvement 4: include cooldown status for both sources
        import cooldown as _cd
        cd_wit = _cd.cooldown_info("witanime.site")
        cd_idx = _cd.cooldown_info("111477.xyz")
        cooldowns = {}
        if cd_wit:
            cooldowns["wit"] = {"remaining": cd_wit["remaining"], "reason": cd_wit.get("reason", ""),
                                "estimated": cd_wit.get("estimated", True)}
        if cd_idx:
            cooldowns["idx"] = {"remaining": cd_idx["remaining"], "reason": cd_idx.get("reason", ""),
                                "estimated": cd_idx.get("estimated", True)}
        # Include active queue tracker if available and no manual job is running
        active_q_tracker = self.queue_mgr.active_tracker if hasattr(self, "queue_mgr") else None
        if not job and active_q_tracker:
            job = active_q_tracker.snapshot(log_from)

        queue_items = self.queue_mgr.get_all() if hasattr(self, "queue_mgr") else []
        active_qid = self.queue_mgr.active_item_id if hasattr(self, "queue_mgr") else None
        lib_scanning = self.library_mgr.scanning if hasattr(self, "library_mgr") else False

        # Unread notifications count
        notif_count = 0
        try:
            conn = db.get_connection()
            cur = conn.execute("SELECT COUNT(*) FROM notifications WHERE read = 0;")
            notif_count = cur.fetchone()[0]
            conn.close()
        except Exception:
            pass

        return {"ok": True, "job": job, "helper": helper, "audio": audio, "helper_log": self.helper_log[-40:],
                "download_running": bool((job and job["status"] == "running") or (hasattr(self, "queue_mgr") and self.queue_mgr.active_proc)),
                "cooldowns": cooldowns, "queue": queue_items, "active_queue_id": active_qid,
                "library_scanning": lib_scanning, "library_rev": getattr(self, "_library_rev", 0),
                "notifications_count": notif_count}

    # -------------------------------------------------------------------------------- WitAnime start
    @_guard
    def wit_start(self, o):
        problem = self._setup_problem(SCRIPT_WIT)
        if problem:
            return {"ok": False, "error": problem}
        if self._download_running():
            return {"ok": False, "error": "A download is already running. Wait for it to finish or stop it first.",
                    "code": "busy"}
        m = URL_RE.search((o.get("url") or "").strip())
        if not m:
            return {"ok": False, "field": "url",
                    "error": "That does not look like a WitAnime episode link. It should look like https://witanime.site/watch/anime-name/1"}
        url, slug = m.group(0), m.group(1)
        start = end = None
        episodes = None
        if o.get("episodes"):
            try:
                episodes = sorted({int(x) for x in o["episodes"] if int(x) >= 1})
                if episodes:
                    start = episodes[0]
                    end = episodes[-1]
            except (ValueError, TypeError):
                episodes = None
        if not episodes and o.get("mode") == "range":
            try:
                start = int(o["start"]) if str(o.get("start", "")).strip() else None
                end = int(o["end"]) if str(o.get("end", "")).strip() else None
            except ValueError:
                return {"ok": False, "field": "range", "error": "Episode numbers must be whole numbers, for example 1 and 12."}
            if (start is not None and start < 1) or (end is not None and end < 1):
                return {"ok": False, "field": "range", "error": "Episode numbers start at 1."}
            if start and end and end < start:
                return {"ok": False, "field": "range", "error": "'To' must not be smaller than 'From'."}
        servers = [s for s in o.get("priority", DEFAULT_PRIORITY) if (o.get("servers") or {}).get(s)]
        if not servers:
            return {"ok": False, "field": "servers", "error": "Turn on at least one download server (Advanced settings)."}
        try:
            parallel = max(1, min(8, int(o.get("parallel", 3))))
        except ValueError:
            parallel = 3
        v = validate_folder(o.get("dir"))
        if not v["ok"]:
            return {"ok": False, "field": "dir", "error": v["message"]}
        out_dir = Path(o["dir"]).expanduser() / slug
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            return {"ok": False, "field": "dir", "error": f"Cannot use this folder: {e}"}
        from witanime_gui import build_command
        cmd = build_command(console_python(), url, start, end, o.get("quality", "FHD"), ",".join(servers), out_dir,
                            bool(o.get("allow_lower")), bool(o.get("links_only")), bool(o.get("detailed")),
                            o.get("browser", "auto"), bool(o.get("unzip", True)), bool(o.get("keep_zip")),
                            bool(o.get("show_browser")), parallel, episodes=episodes)
        cmd[2] = str(SCRIPT_WIT)
        self.settings.update({k: o[k] for k in ("url", "quality", "allow_lower", "parallel", "unzip", "keep_zip", "links_only",
                                                "detailed", "show_browser", "browser", "dir") if k in o})
        if episodes:
            rng = f"{len(episodes)} episodes" if len(episodes) > 3 else f"episodes {', '.join(str(e) for e in episodes)}"
        else:
            rng = ("from the linked episode onward" if start is None and end is None else
                   f"episodes {start or 'link'}-{end or 'last'}")
        shown = " ".join(str(o.get("title") or "").split())[:200] or pretty_title(slug)     # real title from the search
        tr = JobTracker("wit", shown, o.get("quality", "FHD"), out_dir, links_only=bool(o.get("links_only")),
                        subtitle=f"WitAnime - {rng}")
        tr.slug = slug
        tr.show_id = slug
        tr.episodes_list = episodes or []
        tr.poster_url = str(o.get("poster_url") or "")
        tr.media_type = "anime"
        return self._launch_job(tr, cmd)

    # ------------------------------------------------------------------------- WitAnime search
    @_guard
    def wit_search(self, query):
        """Search WitAnime by title/keyword. Returns result cards (poster, title, type, year, rating).

        Improvement 2: New searches supersede old ones (via token in the UI).
        Improvement 4: Reports cooldown status.
        """
        q = wit_search.clean_query(query)
        if not q:
            return {"ok": False, "field": "query", "error": "Type an anime name or keyword to search."}
        self.settings.update({"wit_query": q})
        try:
            r = wit_search.search(q)
        except wit_search.SiteError as e:
            return {"ok": False, "error": str(e), "code": e.code}
        # Improvement 1: include status info for the UI
        result = {"ok": True, **r}
        if r.get("_stale"):
            result["_stale"] = True
        return result

    @_guard
    def wit_open(self, kind, slug):
        """Open the chosen result's page (/anime/SLUG) and return its details and episode numbers.
        `watch_url` is the first episode link - the same kind of link the downloader always used."""
        try:
            a = wit_search.load_anime(kind, slug)
        except wit_search.SiteError as e:
            return {"ok": False, "error": str(e), "code": e.code}
        return {"ok": True, "anime": a}

    @_guard
    def wit_find(self, query, live=False):
        """First search results for the WitAnime source, from ONE anime metadata API (Tenrai; AniList only as a
        labelled failover). Choosing a result goes through wit_resolve. Never raises, never blocks indefinitely:
        every provider call has its own timeout."""
        import library_metadata
        q = wit_search.clean_query(query)
        if len(q) < 2:
            return {"ok": False, "field": "query", "error": "Type at least two letters of an anime title."}
        self.settings.update({"wit_query": q})
        try:
            r = library_metadata.search_anime_primary(q, allow_failover=not live)
        except Exception as e:                                 # a provider bug must not become a hung spinner
            return {"ok": False, "error": f"The anime database search failed: {e}", "code": "metadata_error"}
        if r.get("unavailable"):
            return {"ok": False, "code": "metadata_unavailable", "query": q,
                    "error": "The anime databases could not be reached. You can still search WitAnime directly.",
                    "details": r.get("errors", [])}
        return {"ok": True, **r}

    @_guard
    def wit_resolve(self, meta):
        """Resolve a metadata entry (a card from wit_find, or {title, aliases, year}) to the exact WitAnime page and
        open it. status: resolved (with `anime`), ambiguous / not_found (with candidates for the user), or error."""
        import wit_resolver
        if not isinstance(meta, dict):
            return {"ok": False, "error": "Choose an anime first."}
        r = wit_resolver.resolve(meta)
        out = {"ok": True, **{k: v for k, v in r.items() if k != "attempts"}, "attempts": r.get("attempts", [])[-12:]}
        if r.get("status") == "resolved":
            try:
                out["anime"] = wit_search.load_anime(r.get("kind", "anime"), r["slug"])
            except wit_search.SiteError as e:
                if e.code == "notfound":                      # a stale cached page that vanished: resolve afresh next time
                    wit_resolver.cache_touch(wit_resolver.cache_key(meta), delete=True)
                return {"ok": False, "error": str(e), "code": e.code}
        elif r.get("status") == "error":
            out.update(ok=False)
        return out

    @_guard
    def wit_choose(self, meta, kind, slug):
        """The user picked one WitAnime page from the candidate list: remember it (provenance 'manual') and open it."""
        import wit_resolver
        try:
            anime = wit_search.load_anime(kind, slug)
        except wit_search.SiteError as e:
            return {"ok": False, "error": str(e), "code": e.code}
        if isinstance(meta, dict) and meta:
            wit_resolver.remember_choice(meta, slug, kind)
        return {"ok": True, "anime": anime}

    @_guard
    def wit_image(self, url):
        """A poster as a data: URI. The site may refuse images requested without its Referer, which a
        window opened from a local file cannot send - so the program fetches them itself."""
        cache = self.__dict__.setdefault("_img_cache", {})
        if url in cache:
            return {"ok": True, "data": cache[url]}
        try:
            data = wit_search.fetch_image(url)
        except wit_search.SiteError as e:
            return {"ok": False, "error": str(e)}
        if len(cache) > 200:
            cache.clear()
        cache[url] = data
        return {"ok": True, "data": data}

    # ---------------------------------------------------------------------------------- job control
    def _download_running(self):
        return bool(self.job and self.job.status == "running" and self.job_proc)

    def _launch_job(self, tracker, cmd, env_extra=None):
        self._stop_helper(only_kind="langs")
        if self.helper["running"]:
            return {"ok": False, "error": "Please wait a moment - the app is still reading the list of episodes.", "code": "busy"}

        tracker.on_episode_complete = lambda ep_id, ep: self._record_tracker_episode_history(tracker, ep_id, ep)

        def on_exit(code, killed):
            tracker.finish(code, stopped=killed)
            self.job_proc = None
            # Each finished episode was already written one by one. This also picks up files the engine skipped
            # because they were already on disk, so nothing that is really there stays unrecorded.
            self._sync_tracker_history(tracker)
            # Subtitles remain a post-job task.
            if code == 0 and not killed:
                try:
                    self._download_subtitles_for_tracker(tracker)
                except Exception as ex:
                    logger.warning(f"Post-job completion hook error: {ex}")

        try:
            self.job = tracker
            self.job_proc = EngineProc(cmd, tracker.feed_line, tracker.feed_progress, on_exit, env_extra=env_extra)
        except Exception as e:
            self.job = None
            return {"ok": False, "error": f"Cannot start the download engine: {e}"}
        return {"ok": True}

    def _record_tracker_episode_history(self, tracker, ep_id, ep_state):
        """Persist one episode immediately after the engine reports a successful completion."""
        if not tracker or tracker.links_only or (ep_state or {}).get("status") != "completed":
            return False
        poster_url = str(getattr(tracker, "poster_url", "") or "")
        media_type = str(getattr(tracker, "media_type", "") or "")
        hint = str((ep_state or {}).get("file") or "")
        if tracker.source == "wit":
            match = re.search(r"\d+", str(ep_id))
            if not match: return False
            episode = int(match.group(0))
            show_id = str(getattr(tracker, "show_id", "") or getattr(tracker, "slug", "") or tracker.title)
            file_path = str((ep_state or {}).get("file_path") or
                            history_sync.find_episode_file("wit", tracker.dest, 1, episode, hint) or tracker.dest)
            write = lambda: db.record_download("wit", show_id, tracker.title, 1, episode, str(episode), file_path,
                                               poster_url=poster_url, media_type=media_type or "anime")
        elif tracker.source == "idx":
            match = re.search(r"S(\d+)E(\d+)", str(ep_id), re.I)
            if not match: return False
            season, episode = int(match.group(1)), int(match.group(2))
            item = next((it for it in getattr(tracker, "items_list", []) if ep_tag(it) == str(ep_id)), {})
            show_id = str(getattr(tracker, "show_id", "") or tracker.title)
            file_path = str((ep_state or {}).get("file_path") or
                            history_sync.find_episode_file("idx", tracker.dest, season, episode, hint) or tracker.dest)
            write = lambda: db.record_download("idx", show_id, tracker.title, season, episode,
                                               f"{season}:{episode}", file_path, item.get("episode_end"),
                                               poster_url=poster_url, media_type=media_type or "tv")
        else:
            return False
        ok = write()
        for _ in range(2):                       # a locked database is usually free a moment later
            if ok:
                break
            time.sleep(0.5)
            ok = write()
        if not ok:
            logger.error("History write failed for %s episode %s", tracker.title, ep_id)
        return ok

    # ------------------------------------------------------------------ history <-> files on disk
    HISTORY_RECHECK_SECONDS = 600

    def _scan_and_sync_history(self, source, show_id, title, hint=None, aliases=None, stored_paths=(),
                               poster_url="", media_type="", record=True):
        """Look in the folders where this show's episodes live and record every finished file the history lacks.

        Returns (files_found, episodes_added). Never raises: a problem here must not break a download or a page.
        """
        found, added = [], 0
        try:
            st = self.settings.snapshot()
            base = st.get("dir_idx" if source == "idx" else "dir", "")
            names = [title, db.canonical_show_id(source, show_id), show_id, *(aliases or [])]
            merged = {}
            for folder in history_sync.candidate_folders(base, names, hint, stored_paths):
                for item in history_sync.scan_show_folder(source, folder):
                    sig = (item["season"], item["episode"], item["episode_end"])
                    if sig not in merged or item["mtime"] > merged[sig]["mtime"]:
                        merged[sig] = item
            found = sorted(merged.values(), key=lambda i: (i["season"], i["episode"]))
            if record and found:
                added = db.sync_disk_episodes(source, show_id, title, found, aliases=aliases,
                                              poster_url=poster_url, media_type=media_type)
        except Exception as ex:
            logger.warning("Could not check the files of %s: %s", title or show_id, ex)
        return found, added

    def _sync_tracker_history(self, tracker):
        if not tracker or tracker.links_only or tracker.source not in ("wit", "idx") or not tracker.dest:
            return
        if getattr(tracker, "media_type", "") == "movie":
            return
        self._scan_and_sync_history(
            tracker.source, str(getattr(tracker, "show_id", "") or tracker.title), tracker.title, hint=tracker.dest,
            poster_url=str(getattr(tracker, "poster_url", "") or ""), media_type=str(getattr(tracker, "media_type", "") or ""))

    @_guard
    def reconcile_history(self):
        """Re-check every remembered show: finished files found where they belong are added to the history.

        History rows are never removed here, so an episode whose file was deleted stays "downloaded".
        """
        added = 0
        for show in db.list_history_shows():
            if show["media_type"] == "movie":
                continue
            _, n = self._scan_and_sync_history(show["source"], show["show_id"], show["show_title"],
                                               aliases=[show["show_title"]], stored_paths=show["paths"])
            added += n
        return {"ok": True, "added": added}

    def _start_history_watcher(self):
        """Check the history against the disk shortly after start-up and then every few minutes."""
        self._history_stop = threading.Event()
        if os.environ.get("WITDL_NO_HISTORY_WATCH") == "1":
            return

        def loop():
            if self._history_stop.wait(15):          # let the window open first
                return
            while True:
                try:
                    self.reconcile_history()
                except Exception as ex:
                    logger.debug("History re-check failed: %s", ex)
                if self._history_stop.wait(self.HISTORY_RECHECK_SECONDS):
                    return

        threading.Thread(target=loop, name="history-recheck", daemon=True).start()

    def _record_queue_episode_history(self, item, tracker, ep_id, ep_state):
        return self._record_tracker_episode_history(tracker, ep_id, ep_state)

    @_guard
    def stop(self):
        if self.job_proc:
            if self.job:
                self.job.stopping = True
            self.job_proc.kill()
            return {"ok": True}
        return {"ok": False, "error": "Nothing is running."}

    @_guard
    def toggle_browser(self):
        p = self.job_proc or self.helper_proc
        if p and p.send("toggle\n"):
            return {"ok": True}
        return {"ok": False, "error": "The browser window is not running right now."}

    @_guard
    def clear_job(self):
        if self._download_running():
            return {"ok": False, "error": "A download is running."}
        self.job = None
        return {"ok": True}


    def _record_tracker_history(self, tracker):
        if not tracker or not tracker.source:
            return
        poster_url = str(getattr(tracker, "poster_url", "") or "")
        media_type = str(getattr(tracker, "media_type", "") or "")
        if tracker.source == "wit":
            slug = getattr(tracker, "slug", "") or tracker.title
            eps = getattr(tracker, "episodes_list", [])
            if eps:
                for ep in eps:
                    db.record_download("wit", slug, tracker.title, 1, int(ep), str(ep), str(tracker.dest),
                                       poster_url=poster_url, media_type=media_type or "anime")
            elif tracker.order:
                for ep_id in tracker.order:
                    m = re.search(r"\d+", str(ep_id))
                    ep = int(m.group(0)) if m else 1
                    db.record_download("wit", slug, tracker.title, 1, ep, str(ep), str(tracker.dest),
                                       poster_url=poster_url, media_type=media_type or "anime")
        elif tracker.source == "idx":
            show_id = tracker.title
            items = getattr(tracker, "items_list", None)
            if items:
                for it in items:
                    s = it.get("season") if it.get("season") is not None else 1
                    ep = it.get("episode") if it.get("episode") is not None else 1
                    key = f"{s}:{ep}"
                    db.record_download("idx", show_id, tracker.title, s, ep, key, str(tracker.dest), it.get("episode_end"),
                                       poster_url=poster_url, media_type=media_type or "tv")
            elif tracker.order:
                for tag in tracker.order:
                    m = re.search(r"S(\d+)E(\d+)", str(tag), re.I)
                    if m:
                        s, ep = int(m.group(1)), int(m.group(2))
                        db.record_download("idx", show_id, tracker.title, s, ep, f"{s}:{ep}", str(tracker.dest),
                                           poster_url=poster_url, media_type=media_type or "tv")

    @staticmethod
    def _season_for_video(video_path, root):
        """Return the season encoded in a containing Season folder, if present."""
        root = Path(root).resolve()
        for parent in (Path(video_path).parent, *Path(video_path).parent.parents):
            if parent.resolve() == root.parent:
                break
            season = ic.season_number(parent.name)
            if season is not None:
                return season
            if parent.resolve() == root:
                break
        return None

    def _download_selected_subtitles(self, show_title, dest, languages, native_subtitles=None, plan=None):
        """Copy matching 111477 sidecars first, then use the configured provider as fallback.

        Native files are matched by season/episode and selected language; no sidecar is
        attached to an episode merely because it happens to be the only file in the folder.
        Existing language sidecars are always preserved.
        """
        langs = list(dict.fromkeys(normalize_lang(str(x)) for x in (languages or []) if str(x).strip()))
        if not langs or not dest:
            return
        root = Path(dest).expanduser()
        if not root.is_dir():
            return

        st = self.settings.snapshot()
        sm = SubtitleManager(
            api_key=security.unprotect(st.get("sub_api_key_enc", "")),
            provider=st.get("sub_provider", "opensubtitles")
        )
        native_subtitles = list(native_subtitles or [])
        video_exts = {".mkv", ".mp4", ".avi", ".webm", ".m4v", ".ts"}
        subtitle_exts = {"srt", "ass", "ssa", "sub", "vtt"}

        # Use the selected plan as the source of truth for original filenames that
        # do not contain SxxExx markers (for example "Episode 04.mkv").
        planned_episodes = {}
        if isinstance(plan, dict):
            template = plan.get("template", "original")
            layout = plan.get("layout", "flat")
            plan_show = plan.get("show") or show_title
            for item in plan.get("items", []):
                try:
                    season_num = int(item.get("season") if item.get("season") is not None else 1)
                    episode_num = int(item.get("episode"))
                    attrs = ic.Attrs(**(item.get("attrs") or {}))
                    variant = ic.Variant(
                        name=item.get("name", ""), url=item.get("url", ""),
                        size=item.get("size", 0), season=season_num, episode=episode_num,
                        episode_end=item.get("episode_end"), attrs=attrs, title=item.get("title", "")
                    )
                    subdirs = ic.save_subdir(plan_show, season_num, layout)[1:]
                    expected = root.joinpath(*subdirs, ic.target_name(variant, plan_show, template)).resolve()
                    planned_episodes[expected] = (season_num, episode_num, item.get("episode_end") or episode_num)
                except (TypeError, ValueError, KeyError):
                    continue

        for video in sorted(p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in video_exts):
            planned = planned_episodes.get(video.resolve())
            if planned:
                season, episode, episode_end = planned
            else:
                folder_season = self._season_for_video(video, root)
                parsed_video = ic.parse_name(video.name, folder_season=folder_season)
                season = parsed_video.season if parsed_video.season is not None else folder_season
                episode = parsed_video.episode
                episode_end = parsed_video.episode_end or episode
            if episode is None or season is None:
                logger.debug("Skipping subtitle lookup for unnumbered video: %s", video.name)
                continue

            # Protect subtitles already beside the video, regardless of their format.
            satisfied = set()
            for lang in langs:
                if any(video.parent.glob(f"{video.stem}.{lang}.*")):
                    satisfied.add(lang)

            for sub in native_subtitles:
                lang = sub.get("language") or parse_lang_from_filename(sub.get("name", ""))
                if not lang:
                    continue
                lang = normalize_lang(str(lang))
                if lang not in langs or lang in satisfied:
                    continue

                sub_season = sub.get("season")
                sub_episode = sub.get("episode")
                parsed_sub = ic.parse_name(sub.get("name", ""), folder_season=season)
                if sub_episode is None:
                    sub_episode = parsed_sub.episode
                if sub_season is None:
                    sub_season = parsed_sub.season
                try:
                    sub_season = int(sub_season) if sub_season is not None else season
                    sub_episode = int(sub_episode) if sub_episode is not None else None
                except (TypeError, ValueError):
                    continue
                if sub_season != season or sub_episode is None or not (episode <= sub_episode <= episode_end):
                    continue

                url = str(sub.get("url") or "").strip()
                if not re.match(r"^https?://", url, re.I):
                    continue
                ext = str(sub.get("format") or Path(sub.get("name", "")).suffix.lstrip("."))
                ext = ext.lstrip(".").lower()
                if ext not in subtitle_exts:
                    continue
                target = video.with_name(f"{video.stem}.{lang}.{ext}")
                if target.exists():
                    satisfied.add(lang)
                    continue
                try:
                    response = sm.session.get(url, timeout=15)
                    content = getattr(response, "content", b"")
                    if getattr(response, "status_code", 0) != 200 or not content:
                        logger.warning("Native subtitle request failed for %s (%s)", sub.get("name", "subtitle"),
                                       getattr(response, "status_code", "no response"))
                        continue
                    target.write_bytes(content)
                    satisfied.add(lang)
                except Exception as ex:
                    logger.warning("Could not save native subtitle %s: %s", sub.get("name", "subtitle"), ex)

            # Only query the external provider for requested languages not already supplied.
            missing = [lang for lang in langs if lang not in satisfied]
            if missing and sm.api_key:
                try:
                    sm.download_subtitle_for_video(str(video), show_title, season=season,
                                                   episode=episode, languages=missing)
                except Exception as ex:
                    logger.warning("Failed external subtitle lookup for %s: %s", video, ex)

    def _download_subtitles_for_tracker(self, tracker):
        if getattr(tracker, "source", None) != "idx":
            return  # WitAnime episodes already carry their built-in subtitles.
        self._download_selected_subtitles(
            tracker.title, tracker.dest, getattr(tracker, "sub_langs", []),
            getattr(tracker, "native_subtitles", []), getattr(tracker, "subtitle_plan", None)
        )

    def _auto_refresh_library(self):
        """Rescan the library folders after a download so new episodes show up without a manual rescan.

        If a scan is already running it may have missed the new files, so wait for it and scan once more."""
        if getattr(self, "_library_refresh_pending", False):
            return
        self._library_refresh_pending = True

        def run():
            try:
                for _ in range(120):                          # wait up to ~2 min for a running scan
                    if not self.library_mgr.scanning:
                        break
                    time.sleep(1.0)
                res = self.library_scan()
                if isinstance(res, dict) and res.get("ok"):
                    time.sleep(0.5)
                    while self.library_mgr.scanning:
                        time.sleep(0.5)
                self._library_rev = getattr(self, "_library_rev", 0) + 1
            except Exception as ex:
                logger.debug("Automatic library refresh failed: %s", ex)
            finally:
                self._library_refresh_pending = False

        threading.Thread(target=run, daemon=True, name="LibraryAutoRefresh").start()

    def _on_download_complete(self, item):
        try:
            self._auto_refresh_library()
        except Exception as e:
            logger.debug("Could not schedule library refresh: %s", e)
        st = self.settings.snapshot()
        # 1. Add explicitly selected 111477 subtitles after queued downloads complete.
        # Older queue items may not have per-job language selections, so retain the
        # global auto-download preference as a backwards-compatible fallback.
        if item.get("source") == "idx" and item.get("dest_dir"):
            try:
                payload = json.loads(item.get("payload_json", "{}"))
                languages = payload.get("sub_langs")
                if languages is None and st.get("sub_auto"):
                    languages = st.get("sub_langs", ["en", "ar"])
                if languages:
                    self._download_selected_subtitles(
                        item.get("title", ""), item["dest_dir"], languages,
                        payload.get("native_subtitles", []),
                        payload.get("plan") if isinstance(payload.get("plan"), dict) else None
                    )
            except Exception as e:
                logger.warning("Queued subtitle post-processing failed: %s", e)

        # 2. Media server auto-refresh
        if st.get("ms_auto_refresh") and st.get("ms_url"):
            try:
                ms = MediaServerClient(
                    server_type=st.get("ms_type", "plex"),
                    server_url=st.get("ms_url", ""),
                    encrypted_token=st.get("ms_token_enc", "")
                )
                ms.refresh_library(st.get("ms_library_id"))
            except Exception as e:
                pass

    def shutdown(self):
        self._save_session()
        stop = getattr(self, "_history_stop", None)
        if stop is not None:
            stop.set()
        if hasattr(self, "queue_mgr") and self.queue_mgr:
            self.queue_mgr.stop_scheduler()
        if hasattr(self, "watchlist_mgr") and self.watchlist_mgr:
            self.watchlist_mgr.stop_auto_checker()
        for p in (self.helper_proc, self.job_proc):
            if p:
                try:
                    p.kill()
                except Exception:
                    pass
        shutil.rmtree(self._tmp, ignore_errors=True)

    def _save_session(self):
        """Improvement 9: Persist user selections to survive restart (without auto-starting downloads)."""
        try:
            session = {
                "_version": SESSION_VERSION,
                "source": self.settings.data.get("source", "wit"),
                "wit_query": self.settings.data.get("wit_query", ""),
                "idx_query": self.settings.data.get("idx_query", ""),
                "idx_category": self.settings.data.get("idx_category", "auto"),
            }
            tmp = SESSION_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(session, indent=1, ensure_ascii=False), encoding="utf-8")
            tmp.replace(SESSION_FILE)
        except Exception:
            pass

    @_guard
    def get_session(self):
        """Improvement 9: Return saved session for the UI to restore selections (no auto-start)."""
        try:
            data = json.loads(SESSION_FILE.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or data.get("_version") != SESSION_VERSION:
                return {"ok": True, "session": None}
            return {"ok": True, "session": data}
        except Exception:
            return {"ok": True, "session": None}

    # ------------------------------------------------------------------------------------- helpers
    def _start_helper(self, kind, args, browser="auto", show_browser=False):
        problem = self._setup_problem(SCRIPT_IDX)
        if problem:
            return {"ok": False, "error": problem}
        if self._download_running():
            return {"ok": False, "error": "A download is running. Wait for it to finish first.", "code": "busy"}
        if self.helper["running"]:
            self._stop_helper()
        cmd = [console_python(), "-u", str(SCRIPT_IDX)] + args + ["--browser", browser]
        if show_browser:
            cmd.append("--show-browser")
        with self._lock:
            hid = self.helper["id"] + 1
            self.helper = {"id": hid, "kind": kind, "running": True, "message": "Starting...", "robot_check": False,
                           "done": False, "result": None}
            self.helper_log = []

        def on_line(line):
            self.helper_log.append(line)
            low = line.lower()
            with self._lock:
                if self.helper["id"] != hid:
                    return
                if "robot check" in low or "opened for you" in low:
                    self.helper["robot_check"] = True
                else:
                    self.helper["robot_check"] = False
                    if not low.lstrip().startswith(("error", "could not")) or True:
                        self.helper["message"] = line.strip()

        def on_progress(text):
            with self._lock:
                if self.helper["id"] == hid:
                    self.helper["message"] = text.strip()

        def on_exit(code, killed):
            with self._lock:
                if self.helper["id"] != hid:
                    return
                self.helper_proc = None
            res = self._helper_result(kind, code, killed, hid)
            with self._lock:
                if self.helper["id"] == hid:
                    self.helper.update(running=False, done=True, result=res, robot_check=False)

        try:
            self.helper_proc = EngineProc(cmd, on_line, on_progress, on_exit)
        except Exception as e:
            self.helper.update(running=False, done=True, result={"kind": kind, "error": str(e)})
            return {"ok": False, "error": f"Cannot start the search engine: {e}"}
        return {"ok": True, "id": hid}

    def _stop_helper(self, only_kind=None):
        h = self.helper
        if h["running"] and self.helper_proc and (only_kind is None or h["kind"] == only_kind):
            self.helper_proc.kill()
            for _ in range(40):                      # give the exit handler a moment
                if not self.helper["running"]:
                    break
                time.sleep(0.05)

    def _last_problem(self):
        tail = [l.strip() for l in self.helper_log if l.strip() and not l.strip().startswith(("=", "-"))]
        for l in reversed(tail):
            if l.lower().startswith(("error", "could not", "no internet", "that ", "give the link", "unexpected")):
                return l
        return tail[-1] if tail else ""

    def _helper_result(self, kind, code, killed, hid):
        f = self._tmp / f"{kind}_{hid}.json"
        if killed:
            return {"kind": kind, "cancelled": True}
        if kind == "find":
            try:
                hits = json.loads(f.read_text(encoding="utf-8"))
            except Exception:
                hits = []
            return {"kind": "find", "candidates": [
                {"name": h["name"], "url": h["url"], "category": h["category"],
                 "category_label": CATEGORY_LABELS.get(h["category"], h["category"]), "score": h.get("score", 0)}
                for h in hits], "problem": self._last_problem() if not hits else ""}
        if kind == "match":
            try:
                res = json.loads(f.read_text(encoding="utf-8"))
            except Exception:
                res = {"hits": [], "searched": [], "skipped": []}
            return {"kind": "match", "candidates": [self._match_card(h) for h in res.get("hits", [])],
                    "searched": res.get("searched", []), "skipped": res.get("skipped", []),
                    "skipped_labels": [CATEGORY_LABELS.get(c, c) for c in res.get("skipped", [])],
                    "problem": self._last_problem() if not res.get("hits") else ""}
        if kind == "list":
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
            except Exception:
                data = None
            if not data or not data.get("seasons"):
                return {"kind": "list", "error": self._last_problem() or "No episodes could be read from there."}
            with self._lock:
                self.idx.update(data=data, scope=None, versions=[], order=[], audio={}, tried=set(), failed=set(),
                                checking=False)
            return {"kind": "list", **self._show_summary(data)}
        if kind == "langs":
            self._langs_done(f, hid)
            return {"kind": "langs"}
        return {"kind": kind}

    # ----------------------------------------------------------------------------------- 111477
    @staticmethod
    def _season_label(s):
        n = s["number"]
        return "Specials" if n == 0 else f"Season {n}" if n is not None else s["name"]

    def _show_summary(self, data):
        seasons = []
        for s in data["seasons"]:
            seasons.append({"number": s["number"], "label": self._season_label(s), "files": len(s["variants"])})
        return {"show": data["show"], "url": data.get("url"), "category": data.get("category"),
                "category_label": CATEGORY_LABELS.get(data.get("category"), ""),
                "movie_mode": bool(data.get("movie_mode")), "seasons": seasons}

    @_guard
    def idx_find(self, query, category="auto", browser="auto", show_browser=False):
        q = (query or "").strip()
        if not q:
            return {"ok": False, "error": "Type a show name or paste a link first."}
        requested_category = str(category or "auto").strip().lower()
        # The index site has no separate Anime directory. Search all index
        # categories for anime, but preserve the user's Anime preference in Settings.
        index_category = "auto" if requested_category == "anime" else requested_category
        self.settings.update({"idx_query": q, "idx_category": requested_category, "browser": browser})
        if q.lower().startswith("http"):
            return self.idx_load(q, browser, show_browser)
        out = self._tmp / f"find_{self.helper['id'] + 1}.json"
        return self._start_helper("find", ["--find", q, "--category", index_category or "auto", "--json-out", str(out)],
                                  browser, show_browser)

    @_guard
    def idx_load(self, url, browser="auto", show_browser=False):
        out = self._tmp / f"list_{self.helper['id'] + 1}.json"
        return self._start_helper("list", ["--list", url, "--json-out", str(out)], browser, show_browser)

    @_guard
    def idx_cancel(self):
        self._stop_helper()
        return {"ok": True}

    # ------------------------------------------------------------------ TMDB -> 111477 (new workflow)
    @staticmethod
    def _match_card(h):
        size = h.get("size") or 0
        return {"name": h["name"], "url": h["url"], "category": h["category"],
                "category_label": CATEGORY_LABELS.get(h["category"], h["category"]), "score": h.get("score", 0),
                "how": h.get("how", ""), "year": h.get("year") or 0, "kind": h.get("kind", "Folder"),
                "ext": h.get("ext", ""), "size_label": ic.fmt_size(size) if size else "", "files": h.get("files")}

    @_guard
    def tmdb_search(self, query, check_anime=False):
        """Search TMDB only. Anime catalogue searches use anime_search instead."""
        q = tmdb_client.clean_query(query)
        if len(q) < 2:
            return {"ok": False, "field": "query", "error": "Type at least two letters of a title."}
        self.settings.update({"idx_query": q})
        try:
            r = tmdb_client.search(q)
        except tmdb_client.TmdbError as e:
            return {"ok": False, "error": str(e), "code": e.code}
        return {"ok": True, "query": q, **r}

    @_guard
    def anime_search(self, query):
        """Search Tenrai and AniList in independent result groups for Anime."""
        import library_metadata
        q = str(query or "").strip()
        if len(q) < 2:
            return {"ok": False, "field": "query", "error": "Type at least two letters of an anime title."}
        self.settings.update({"idx_query": q, "idx_category": "anime"})
        return {"ok": True, "query": q, **library_metadata.search_anime_catalogues(q)}

    @_guard
    def tmdb_related(self, media_type, tmdb_id, collection_id=None):
        """Fetch TMDB movie collection parts or TV/movie recommendations."""
        try:
            if collection_id and media_type == "movie":
                return {"ok": True, "kind": "collection", **tmdb_client.collection(collection_id)}
            return {"ok": True, "kind": "recommendations", "items": tmdb_client.recommendations(media_type, tmdb_id)}
        except tmdb_client.TmdbError as e:
            return {"ok": False, "error": str(e), "code": e.code}

    @_guard
    def anime_recommendations(self, title, aliases=None):
        """Get anime recommendations from Tenrai/MAL and AniList, without TMDB matching."""
        import library_metadata
        clean_aliases = [str(value).strip() for value in (aliases or []) if str(value or "").strip()]
        return library_metadata.get_anime_recommendations(str(title or ""), aliases=clean_aliases)

    @_guard
    def download_history_all(self, limit=500):
        return {"ok": True, "items": db.get_all_download_history(limit)}

    @_guard
    def history_set_poster(self, source, show_id, poster_url, media_type=""):
        """Store a TMDB poster selected for a history show; only TMDB image URLs are accepted."""
        from urllib.parse import urlparse
        parsed = urlparse(str(poster_url or ""))
        if parsed.scheme != "https" or parsed.netloc != tmdb_client.IMG_HOST:
            return {"ok": False, "error": "Only TMDB poster URLs can be saved."}
        ok = db.set_download_history_poster(source, show_id, poster_url, media_type)
        return {"ok": bool(ok)}

    @_guard
    def tmdb_image(self, url):
        cache = self.__dict__.setdefault("_tmdb_img_cache", {})
        if url in cache:
            return {"ok": True, "data": cache[url]}
        try:
            data = tmdb_client.fetch_poster(url)
        except tmdb_client.TmdbError as e:
            return {"ok": False, "error": str(e)}
        if len(cache) > 200:
            cache.clear()
        cache[url] = data
        return {"ok": True, "data": data}

    @_guard
    def tmdb_pick(self, media_type, tmdb_id, category="auto", deep=False, browser="auto", show_browser=False):
        """The user chose a TMDB card: read its details (titles, year, type) and look for the matching folders on
        111477 in the background. The candidates come back through poll() as helper.result (kind "match")."""
        if str(category or "auto").strip().lower() == "anime":
            return {"ok": False, "error": "Anime search does not use TMDB. Search directly with the Anime category selected."}
        try:
            ref = tmdb_client.reference(media_type, tmdb_id)
        except tmdb_client.TmdbError as e:
            return {"ok": False, "error": str(e), "code": e.code}
        self.settings.update({"idx_category": category, "browser": browser})
        out = self._tmp / f"match_{self.helper['id'] + 1}.json"
        refp = self._tmp / f"ref_{self.helper['id'] + 1}.json"
        ic.dump_json(refp, ref)
        args = ["--tmdb-match", str(refp), "--category", category or "auto", "--json-out", str(out)]
        if deep:
            args.append("--deep")
        r = self._start_helper("match", args, browser, show_browser)
        if not r.get("ok"):
            return r
        return {"ok": True, "ref": ref, "id": r.get("id")}

    def _scope_variants(self, scope):
        data = self.idx["data"]
        variants = []
        for s in data["seasons"]:
            if scope == "all" or s["number"] == scope:
                variants += [ic.Variant.from_dict(v) for v in s["variants"]]
        return variants

    @staticmethod
    def _key_str(k):
        return f"{'' if k[0] is None else k[0]}:{k[1]}"

    @staticmethod
    def _key_tuple(s):
        a, b = s.split(":")
        return (int(a) if a != "" else None, int(b))

    @_guard
    def idx_versions(self, scope="all", browser="auto", show_browser=False):
        """List the release versions of one season (or all seasons)."""
        data = self.idx["data"]
        if not data:
            return {"ok": False, "error": "Find a show first."}
        sc = "all" if scope in ("all", None) else int(scope)
        scope_variants = self._scope_variants(sc)
        versions = ic.build_versions(scope_variants)
        order = sorted({k for v in versions for k in v.episodes}, key=lambda k: (k[0] or 0, k[1] or 0))
        # Offer a mixed-release version only if no single release covers every indexed episode.
        # It is built from existing files only; episode numbers absent from every release are not invented.
        if order and versions:
            st = self.settings.snapshot()
            profile = ic.Profile(
                name=str(st.get("profile", "balanced")),
                min_res=int(st.get("pref_min_res", 720)),
                target_res=int(st.get("pref_target_res", 1080)),
                container=str(st.get("pref_container", "") or "").lower(),
                groups=list(st.get("pref_groups") or []),
                strict=False,
                consistent=bool(st.get("pref_consistent", True)),
            )
            combined = ic.build_combined_version(scope_variants, profile)
            if combined is not None:
                versions.insert(0, combined)
        seasons = sorted({k[0] for k in order}, key=lambda x: x or 0)
        absolute = len(seasons) > 1
        num_season = seasons[0] if len(seasons) == 1 else (None if sc == "all" else sc)
        with self._lock:
            self.idx.update(scope=sc, versions=versions, order=order, absolute=absolute, num_season=num_season)
        out = []
        for v in versions:
            a = v.sample().attrs
            nums = v.ep_numbers(None if absolute else (num_season if num_season is not None else None))
            nse = len({k[0] for k in v.episodes})
            combined = bool(getattr(v, "_is_combined", False))
            out.append({
                "id": self._vkey(v), "resolution": 0 if combined else (a.resolution or 0),
                "source": "Combined across releases" if combined else a.source,
                "codec": "Best available per episode" if combined else a.codec,
                "container": "" if combined else (a.container or "").upper(),
                "group": "Mixed release groups" if combined else a.group,
                "audio_tag": "Mixed" if combined else a.audio, "hdr": "" if combined else a.hdr,
                "combined": combined,
                "episodes": len(v.episodes), "complete": len(v.episodes) == len(order),
                "coverage": ("All found episodes" if combined else (compress(nums) if not absolute else f"{len(v.episodes)} episodes in {nse} seasons")),
                "avg_size": v.avg_size(), "avg_text": fmt_size(v.avg_size()),
                "total_size": v.total_size(), "total_text": fmt_size(v.total_size()),
            })
        res = {"ok": True, "scope": sc, "absolute": absolute, "movie_mode": bool(data.get("movie_mode")),
               "total_episodes": len(order), "versions": out,
               "hint": ("Numbers count all seasons in a row (30, 31 or 40-45). You can also write S1E2, S3E10, S1E2-S1E5, "
                        "or S2 for a whole season." if absolute else "Examples: 1-12 or 1,3,5-8")}
        # Improvement 7: only auto-check audio if the setting is enabled
        if self.settings.data.get("auto_audio_check", False):
            self._start_audio_check(browser, show_browser)
        return res

    @_guard
    def idx_check_audio(self, browser="auto", show_browser=False):
        """Manually trigger audio language detection (Improvement 7)."""
        if not self.idx["versions"]:
            return {"ok": False, "error": "Find a show and pick a season first."}
        self._start_audio_check(browser, show_browser)
        return {"ok": True}

    @staticmethod
    def _vkey(ver):
        return "|".join(str(x) for x in ver.key)

    def _find_version(self, vid):
        return next((v for v in self.idx["versions"] if self._vkey(v) == vid), None)

    @_guard
    def idx_episodes(self, version_id):
        """Every episode that exists in this season/scope, marking the ones this version does not have."""
        ver = self._find_version(version_id)
        if ver is None:
            return {"ok": False, "error": "Choose a version first."}
        absolute = self.idx["absolute"]
        eps = []
        for i, k in enumerate(self.idx["order"], 1):
            have = ver.episodes.get(k)
            eps.append({"key": self._key_str(k), "season": k[0], "episode": k[1], "position": i,
                        "available": have is not None, "size": have.size if have else 0,
                        "title": have.title if have else "", "multi": bool(have and have.episode_end and have.episode_end != k[1])})
        return {"ok": True, "absolute": absolute, "episodes": eps}

    @_guard
    def idx_parse_spec(self, text):
        """The 'custom range' box: 1-12, 1,3,5-8, S1E2-S1E5, S2 ... (same rules as before)."""
        if not self.idx["order"]:
            return {"ok": False, "error": "Choose a season first."}
        try:
            keys, missing = ic.parse_selection(text, self.idx["order"], self.idx["absolute"], self.idx["num_season"])
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "all": keys is None, "keys": sorted(self._key_str(k) for k in (keys or [])),
                "missing": missing}

    def _describe(self, vs):
        per = {}
        for v in vs:
            per.setdefault(v.season, []).extend(range(v.episode, (v.episode_end or v.episode) + 1))
        parts = []
        for sn in sorted(per, key=lambda x: x or 0):
            parts.append((f"S{sn}: " if len(per) > 1 or self.idx["absolute"] else "") + compress(sorted(set(per[sn]))))
        return "   ".join(parts)

    @_guard
    def idx_summary(self, version_id, keys):
        ver = self._find_version(version_id)
        if ver is None:
            return {"ok": False, "error": "Choose a version first."}
        kt = {self._key_tuple(k) for k in (keys or [])}
        vs = ic.pick_selection(ver, kt)
        have = {(v.season, n) for v in vs for n in range(v.episode, (v.episode_end or v.episode) + 1)}
        missing = [self._key_str(k) for k in sorted(kt - have, key=lambda k: (k[0] or 0, k[1] or 0))]
        return {"ok": True, "files": len(vs), "episodes": len(have), "size": sum(v.size for v in vs),
                "size_text": fmt_size(sum(v.size for v in vs)), "describe": self._describe(vs), "missing": missing,
                "sized": all(v.size for v in vs) if vs else True}

    # -- audio language ------------------------------------------------------------------------------
    def _audio_view(self):
        out = {}
        a = self.idx
        for v in a["versions"]:
            k = self._vkey(v)
            if k in a["failed"]:
                out[k] = {"state": "failed", "text": "Could not read", "langs": []}
            elif k in a["audio"]:
                txt = a["audio"][k]
                langs = [x.strip() for x in re.split(r"[,/;+]", txt) if x.strip()] if txt else []
                out[k] = ({"state": "known", "text": ", ".join(langs), "langs": langs} if txt
                          else {"state": "unknown", "text": "Unknown", "langs": []})
            elif k in a["tried"] and a["checking"]:
                out[k] = {"state": "checking", "text": "Checking...", "langs": []}
            else:
                out[k] = {"state": "pending", "text": "Not checked yet", "langs": []}
        return out

    def _start_audio_check(self, browser, show_browser):
        a = self.idx
        if self.helper["running"] or self._download_running() or not a["versions"]:
            return
        todo = [v for v in a["versions"] if not getattr(v, "_is_combined", False)
                and self._vkey(v) not in a["tried"] and v.episodes]
        if not todo:
            return
        items = [{"key": self._vkey(v), "url": v.sample().url, "size": v.sample().size} for v in todo]
        hid = self.helper["id"] + 1
        infile, outfile = self._tmp / f"langs_in_{hid}.json", self._tmp / f"langs_{hid}.json"
        ic.dump_json(infile, items)
        with self._lock:
            a["tried"].update(i["key"] for i in items)
            a["checking"] = True
            a["_langs_keys"] = [i["key"] for i in items]
        r = self._start_helper("langs", ["--langs", str(infile), "--json-out", str(outfile)], browser, show_browser)
        if not r["ok"]:
            with self._lock:
                a["checking"] = False
                a["failed"].update(i["key"] for i in items)
                a["tried"].difference_update(i["key"] for i in items)

    def _langs_done(self, outfile, hid):
        a = self.idx
        keys = a.get("_langs_keys", [])
        try:
            res = ic.load_json(outfile)
        except Exception:
            res = {}
        blocked = "_blocked" in res
        with self._lock:
            a["checking"] = False
            for k in keys:
                r = res.get(k)
                if not r or r.get("status") == "failed":
                    a["failed"].add(k)
                    a["audio"].pop(k, None)
                    if blocked or not r:
                        a["tried"].discard(k)
                else:
                    a["failed"].discard(k)
                    a["audio"][k] = r.get("langs", "")

    # -- start the 111477 download ---------------------------------------------------------------------
    @_guard
    def idx_start(self, o):
        problem = self._setup_problem(SCRIPT_IDX)
        if problem:
            return {"ok": False, "error": problem}
        if self._download_running():
            return {"ok": False, "error": "A download is already running. Wait for it to finish or stop it first.",
                    "code": "busy"}
        data = self.idx["data"]
        ver = self._find_version(o.get("version_id", ""))
        if not data or ver is None:
            return {"ok": False, "error": "Pick a show, a season and a version first."}
        kt = {self._key_tuple(k) for k in (o.get("keys") or [])}
        vs = ic.pick_selection(ver, kt)
        if not vs:
            return {"ok": False, "error": "No episodes are selected."}
        v = validate_folder(o.get("dir"))
        if not v["ok"]:
            return {"ok": False, "field": "dir", "error": v["message"]}
        base = Path(o["dir"]).expanduser()
        items, seen = [], set()
        for x in vs:
            if x.url in seen:
                continue
            seen.add(x.url)
            items.append({"season": x.season, "episode": x.episode, "episode_end": x.episode_end, "name": x.name,
                          "url": x.url, "size": x.size, "title": x.title, "attrs": ic.asdict(x.attrs)})
        links_only = bool(o.get("links_only"))
        min_free_mb = max(0, int(self.settings.get("minimum_free_disk_space_mb", 300) or 0))
        min_free_bytes = min_free_mb * 1024 * 1024
        if not links_only and not o.get("accept_low_space"):
            try:
                base.mkdir(parents=True, exist_ok=True)
                free = shutil.disk_usage(base).free
                need = sum(i.get("size", 0) for i in items)
                if need and free < need + min_free_bytes:
                    fit = acc = 0
                    for i in items:
                        acc += i.get("size", 0)
                        if acc > max(0, free - min_free_bytes):
                            break
                        fit += 1
                    limit_text = f"{min_free_mb} MB" if min_free_mb else "no reserve"
                    return {"ok": False, "code": "low_space", "need": fmt_size(need), "free": fmt_size(free),
                            "minimum_free_mb": min_free_mb, "fit": fit, "total": len(items),
                            "error": f"This batch needs about {fmt_size(need)} and the drive has {fmt_size(free)} free. Your Minimum free disk space setting is {limit_text}. Change it in Settings (set 0 MB to disable the reserve), choose another drive, or reduce the selection."}
            except OSError:
                pass
        plan = {"show": data["show"], "show_id": data.get("url") or data["show"],
                "minimum_free_bytes": min_free_bytes, "out": str(base), "items": items,
                "template": NAMING.get(o.get("naming"), o.get("naming") or NAMING["clean"]),
                "layout": o.get("layout", "flat")}
        try:
            base.mkdir(parents=True, exist_ok=True)
            ic.dump_json(PLAN_FILE, plan)
        except Exception as e:
            return {"ok": False, "field": "dir", "error": f"Cannot use this folder: {e}"}
        self.settings.update({"dir_idx": str(base), "idx_naming": plan["template"], "idx_layout": plan["layout"],
                              "idx_links_only": links_only, "idx_detailed": bool(o.get("detailed")),
                              "browser": o.get("browser", "auto"), "show_browser": bool(o.get("show_browser"))})
        cmd = [console_python(), "-u", str(SCRIPT_IDX), "--download", str(PLAN_FILE), "--out", str(base),
               "--browser", o.get("browser", "auto")]
        if links_only:
            cmd.append("--links-only")
        if o.get("detailed"):
            cmd.append("--detailed-log")
        if o.get("show_browser"):
            cmd.append("--show-browser")
        eps = []
        for it in items:
            tag = ep_tag(it)
            eps.append({"id": tag, "label": tag if not data.get("movie_mode") else "Movie", "size": it.get("size"),
                        "title": it.get("title", "")})
        dest = base.joinpath(ic.safe_filename(plan["show"]))
        a = ver.sample().attrs
        qlabel = ("Combined releases - best available per episode" if getattr(ver, "_is_combined", False)
                  else " ".join(x for x in (f"{a.resolution}p" if a.resolution else "", a.source, a.codec) if x))
        tr = JobTracker("idx", plan["show"], qlabel, dest, eps, links_only,
                        subtitle="111477 - " + ("1 file" if len(items) == 1 else f"{len(items)} files"))
        tr.items_list = items
        tr.show_id = str(data.get("url") or data.get("show") or tr.title)
        tr.poster_url = str(o.get("poster_url") or "")
        tr.media_type = "movie" if data.get("movie_mode") else "tv"
        tr.sub_langs = o.get("sub_langs", [])
        tr.native_subtitles = list(data.get("subtitles") or [])
        tr.subtitle_plan = plan
        return self._launch_job(tr, cmd, env_extra={"WITDL_MIN_FREE_BYTES": str(min_free_bytes)})


    # -------------------------------------------------------------------------
    # SMART PROFILES
    # -------------------------------------------------------------------------
    @_guard
    def get_profiles(self):
        st = self.settings.snapshot()
        return {
            "ok": True,
            "profiles": [
                {"id": "balanced", "label": "Balanced", "desc": "1080p target resolution, efficient x265 codec, balanced file size."},
                {"id": "best", "label": "Best Quality", "desc": "Highest available resolution, Remux/BluRay source, top source quality."},
                {"id": "smallest", "label": "Smallest Size", "desc": "Smallest download size meeting your minimum resolution requirement."}
            ],
            "current_profile": st.get("profile", "balanced"),
            "preferences": {
                "target_res": st.get("pref_target_res", 1080),
                "min_res": st.get("pref_min_res", 720),
                "codec": st.get("pref_codec", "x265"),
                "container": st.get("pref_container", "mkv"),
                "audio": st.get("pref_audio", ""),
                "consistent": st.get("pref_consistent", True)
            }
        }

    @_guard
    def idx_eval_profile(self, profile_name=None):
        """Evaluate currently loaded 111477 versions against profile & preferences."""
        if not self.idx["versions"]:
            return {"ok": False, "error": "No versions loaded"}
        st = self.settings.snapshot()
        prof_name = profile_name or st.get("profile", "balanced")
        prefs = UserPreferences(
            profile=prof_name,
            target_res=int(st.get("pref_target_res", 1080)),
            min_res=int(st.get("pref_min_res", 720)),
            preferred_codec=st.get("pref_codec", ""),
            preferred_container=st.get("pref_container", ""),
            preferred_audio=st.get("pref_audio", ""),
            consistent=bool(st.get("pref_consistent", True))
        )
        audio_map = self._audio_view()
        v_list = []
        for v in self.idx["versions"]:
            if getattr(v, "_is_combined", False):
                continue  # A mixed set is an optional download plan, not a single source release to rank.
            a = v.sample().attrs
            v_list.append({
                "id": self._vkey(v),
                "resolution": a.resolution or 0,
                "source": a.source,
                "codec": a.codec,
                "container": (a.container or "").upper(),
                "group": a.group,
                "avg_size": v.avg_size(),
                "avg_text": fmt_size(v.avg_size()),
                "complete": len(v.episodes) == len(self.idx["order"])
            })
        eval_res = select_best_version(v_list, prefs, audio_map)
        if not eval_res:
            return {"ok": False, "error": "Could not evaluate versions"}
        return {
            "ok": True,
            "profile": prof_name,
            "chosen_id": eval_res.chosen_id,
            "chosen_label": eval_res.chosen_label,
            "reason": eval_res.reason,
            "matches_all": eval_res.matches_all,
            "alternatives": eval_res.alternatives,
            "details": eval_res.details
        }

    # -------------------------------------------------------------------------
    # AUTOMATIC UPDATES
    # -------------------------------------------------------------------------
    @_guard
    def update_check(self, force=False):
        """Check stable releases; a manual check can show a previously dismissed release again."""
        import updater
        dismissed = "" if force else self.settings.get("update_dismissed_version", "")
        return updater.check_for_update(APP_VERSION, dismissed)

    @_guard
    def update_dismiss(self, version):
        """Do not show the same release prompt again after the user dismisses it."""
        version = str(version or "").strip()[:40]
        saved = self.settings.update({"update_dismissed_version": version})
        return {"ok": not bool(self.settings.save_error), "error": self.settings.save_error,
                "dismissed_version": saved.get("update_dismissed_version", "")}

    @_guard
    def update_install(self, update_info):
        """Download, verify and schedule a data-preserving Windows update."""
        import updater
        result = updater.download_and_launch_update(update_info or {}, APP_VERSION)
        if result.get("ok") and result.get("scheduled"):
            def close_for_update():
                time.sleep(0.8)
                window = self._get_window()
                if window:
                    try:
                        window.destroy()
                    except Exception:
                        pass
            threading.Thread(target=close_for_update, daemon=True, name="witanime-update-close").start()
        return result

    # -------------------------------------------------------------------------
    # PERSISTENT QUEUE
    # -------------------------------------------------------------------------
    @_guard
    def queue_list(self):
        return {"ok": True, "items": self.queue_mgr.get_all()}

    def _add_wit_queue_item(self, o, dedupe_key=None):
        """Create the existing WitAnime queue payload, optionally deduplicated."""
        m = URL_RE.search((o.get("url") or "").strip())
        if not m:
            return {"ok": False, "field": "url", "error": "Invalid WitAnime episode link."}
        url, slug = m.group(0), m.group(1)
        v = validate_folder(o.get("dir"))
        if not v["ok"]:
            return {"ok": False, "field": "dir", "error": v["message"]}
        out_dir = str(Path(o["dir"]).expanduser() / slug)
        shown = " ".join(str(o.get("title") or "").split())[:200] or pretty_title(slug)
        item = {
            "source": "wit",
            "media_type": "anime",
            "title": shown,
            "subtitle": f"WitAnime - {o.get('mode', 'onward')}",
            "poster_url": o.get("poster_url", ""),
            "quality_label": o.get("quality", "FHD"),
            "dest_dir": out_dir,
            "priority": 0,
            "payload": dict(o),
        }
        if dedupe_key:
            item_id, created = self.queue_mgr.add_unique(item, dedupe_key)
        else:
            item_id, created = self.queue_mgr.add(item), True
        return {"ok": True, "id": item_id, "created": created}

    @_guard
    def queue_add_wit(self, o):
        """Add a WitAnime download job to persistent queue."""
        return self._add_wit_queue_item(o, o.get("library_dedupe_key"))

    @_guard
    def queue_add_idx(self, o):
        """Add a 111477 download job to persistent queue."""
        data = self.idx["data"]
        ver = self._find_version(o.get("version_id", ""))
        if not data or ver is None:
            return {"ok": False, "error": "Pick a show, season and version first."}
        kt = {self._key_tuple(k) for k in (o.get("keys") or [])}
        vs = ic.pick_selection(ver, kt)
        if not vs:
            return {"ok": False, "error": "No episodes selected."}
        v = validate_folder(o.get("dir"))
        if not v["ok"]:
            return {"ok": False, "field": "dir", "error": v["message"]}
        base = Path(o["dir"]).expanduser()
        items, seen = [], set()
        for x in vs:
            if x.url in seen:
                continue
            seen.add(x.url)
            items.append({"season": x.season, "episode": x.episode, "episode_end": x.episode_end, "name": x.name,
                          "url": x.url, "size": x.size, "title": x.title, "attrs": ic.asdict(x.attrs)})
        plan = {"show": data["show"], "show_id": data.get("url") or data["show"],
                "minimum_free_bytes": max(0, int(self.settings.get("minimum_free_disk_space_mb", 300) or 0)) * 1024 * 1024,
                "out": str(base), "items": items,
                "template": NAMING.get(o.get("naming"), o.get("naming") or NAMING["clean"]),
                "layout": o.get("layout", "flat")}
        a = ver.sample().attrs
        qlabel = " ".join(x for x in (f"{a.resolution}p" if a.resolution else "", a.source, a.codec) if x)
        dest = str(base.joinpath(ic.safe_filename(plan["show"])))
        queue_item = {
            "source": "idx",
            "media_type": "movie" if data.get("movie_mode") else "tv",
            "title": data["show"],
            "subtitle": f"111477 - {len(items)} files",
            "poster_url": o.get("poster_url", ""),
            "quality_label": qlabel,
            "dest_dir": dest,
            "priority": int(o.get("priority", 0)),
            "payload": {**o, "plan": plan, "native_subtitles": list(data.get("subtitles") or [])}
        }
        dedupe_key = o.get("library_dedupe_key")
        if dedupe_key:
            item_id, created = self.queue_mgr.add_unique(queue_item, str(dedupe_key))
        else:
            item_id, created = self.queue_mgr.add(queue_item), True
        return {"ok": True, "id": item_id, "created": created}

    def _queue_action(self, action, item_id):
        """Apply a state-machine action and say WHY when it is refused (the UI shows this text)."""
        item_id = int(item_id)
        ok, message = self.queue_mgr.can(action, item_id)
        if not ok:
            return {"ok": False, "error": message, "code": "invalid_state"}
        done = getattr(self.queue_mgr, action)(item_id)
        return {"ok": True} if done else {"ok": False, "error": "The queue could not apply that change. Try again."}

    @_guard
    def queue_pause(self, item_id):
        return self._queue_action("pause", item_id)

    @_guard
    def queue_resume(self, item_id):
        return self._queue_action("resume", item_id)

    @_guard
    def queue_cancel(self, item_id):
        return self._queue_action("cancel", item_id)

    @_guard
    def queue_remove(self, item_id):
        """Remove the queue ENTRY only. Downloaded files are never deleted."""
        if not self.queue_mgr.remove(int(item_id)):
            return {"ok": False, "error": "This queue entry no longer exists."}
        return {"ok": True}

    @_guard
    def queue_retry(self, item_id):
        return self._queue_action("retry", item_id)

    @_guard
    def queue_retry_all(self):
        count = self.queue_mgr.retry_all_failed()
        return {"ok": True, "retried": count}

    @_guard
    def queue_clear_finished(self, include_failed=False):
        """Remove completed and cancelled entries (and failed ones when asked). Files on disk are untouched."""
        count = self.queue_mgr.clear_finished(bool(include_failed))
        return {"ok": True, "cleared": count}

    @_guard
    def queue_move(self, item_id, direction):
        return {"ok": self.queue_mgr.move(int(item_id), direction)}

    @_guard
    def queue_clear(self):
        count = self.queue_mgr.clear_completed()
        return {"ok": True, "cleared": count}

    @_guard
    def queue_set_priority(self, item_id, priority):
        return {"ok": self.queue_mgr.set_priority(int(item_id), int(priority))}

    # -------------------------------------------------------------------------
    # WATCHLIST
    # -------------------------------------------------------------------------
    @_guard
    def watchlist_list(self):
        return {"ok": True, "items": self.watchlist_mgr.get_all()}

    @_guard
    def watchlist_add(self, item):
        sid = self.watchlist_mgr.add_show(item)
        return {"ok": True, "id": sid}

    @_guard
    def watchlist_remove(self, show_id):
        return {"ok": self.watchlist_mgr.remove_show(int(show_id))}

    @_guard
    def watchlist_check(self, show_id):
        return self.watchlist_mgr.check_show(int(show_id))

    @_guard
    def watchlist_check_all(self):
        return self.watchlist_mgr.check_all()

    @_guard
    def watchlist_update(self, show_id, auto_check, auto_queue, quality_pref="", audio_pref=""):
        return {"ok": self.watchlist_mgr.update_settings(int(show_id), bool(auto_check), bool(auto_queue), quality_pref, audio_pref)}

    @_guard
    def watchlist_clear_new(self, show_id):
        return {"ok": self.watchlist_mgr.clear_new_episodes(int(show_id))}

    # -------------------------------------------------------------------------
    # LIBRARY
    # -------------------------------------------------------------------------
    @_guard
    def library_list(self, category="all", search=""):
        return {"ok": True, "items": self.library_mgr.get_items(category, search)}

    @_guard
    def library_episodes(self, item_id):
        result = self.library_mgr.enrich_metadata(int(item_id), include_episode_titles=True)
        if result.get("ok") is False:
            return result
        return {"ok": True, "episodes": self.library_mgr.get_item_episodes(int(item_id)),
                "item": result.get("item"), "metadata_warning": result.get("warning", "")}

    @_guard
    def library_enrich_metadata(self, item_id, force=False):
        return self.library_mgr.enrich_metadata(int(item_id), include_episode_titles=False, force=bool(force))

    @_guard
    def library_history_episodes(self, source, show_id, title="", media_type=""):
        return self.library_mgr.enrich_history_metadata(str(source or ""), str(show_id or ""),
                                                        str(title or ""), str(media_type or ""))

    @_guard
    def library_queue_wit(self, show_id, title, poster_url, episodes):
        """Queue the exact selected Library episodes for their saved WitAnime source."""
        import wit_search

        slug = str(show_id or "").strip()
        requested = set()
        try:
            for value in episodes or []:
                number = int(value)
                if isinstance(value, bool) or number < 1 or (isinstance(value, float) and not value.is_integer()):
                    raise ValueError
                requested.add(number)
        except (TypeError, ValueError):
            return {"ok": False, "error": "The selected episode numbers are invalid. Select the episodes again."}
        selected = sorted(requested)
        if not selected:
            return {"ok": False, "error": "Select at least one episode that is not on disk."}
        if not slug or len(slug) > 201 or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._~%-]*", slug):
            return {"ok": False, "error": "This Library title has no valid saved WitAnime source link."}

        try:
            anime = wit_search.load_anime("anime", slug)
        except wit_search.SiteError as exc:
            return {"ok": False, "error": f"Could not verify this title on WitAnime: {exc}"}
        except Exception as exc:
            logger.exception("Could not load WitAnime Library source %s", slug)
            return {"ok": False, "error": f"Could not verify this title on WitAnime: {exc}"}

        available = {int(number) for number in (anime.get("episodes") or []) if str(number).isdigit()}
        unavailable = [number for number in selected if number not in available]
        if unavailable:
            joined = ", ".join(str(number) for number in unavailable[:12])
            return {"ok": False, "error": f"WitAnime no longer lists selected episode(s) {joined}. No download was queued."}

        st = self.settings.snapshot()
        directory = str(st.get("dir") or DEFAULTS["dir"])
        servers = dict(DEFAULTS["server_checks"])
        servers.update(st.get("server_checks") or {})
        priority = [server for server in (st.get("server_priority") or DEFAULT_PRIORITY) if server in DEFAULT_PRIORITY]
        if not priority:
            priority = list(DEFAULT_PRIORITY)
        if not any(servers.get(server) for server in priority):
            return {"ok": False, "error": "Turn on at least one WitAnime download server in Settings before queuing episodes."}

        watch_url = str(anime.get("watch_url") or "").strip()
        if not watch_url:
            return {"ok": False, "error": "WitAnime did not provide a valid episode link. No download was queued."}
        options = {
            "url": watch_url, "slug": slug, "mode": "range", "start": selected[0], "end": selected[-1],
            "episodes": selected, "quality": st.get("quality") or "FHD", "allow_lower": bool(st.get("allow_lower")),
            "servers": servers, "title": str(anime.get("title") or title or "").strip(),
            "priority": priority, "parallel": st.get("parallel", 3), "browser": st.get("browser", "auto"),
            "unzip": bool(st.get("unzip", True)), "keep_zip": bool(st.get("keep_zip")),
            "links_only": bool(st.get("links_only")), "detailed": bool(st.get("detailed")),
            "show_browser": bool(st.get("show_browser")), "dir": directory,
            "poster_url": str(poster_url or anime.get("poster") or ""),
        }
        normalized_dir = os.path.normcase(str(Path(directory).expanduser().resolve(strict=False)))
        dedupe_key = "library:wit:" + json.dumps(
            {"slug": slug, "episodes": selected, "dir": normalized_dir}, sort_keys=True, separators=(",", ":")
        )
        queued = self._add_wit_queue_item(options, dedupe_key)
        if not queued.get("ok"):
            return queued
        queued.update({"anime": anime, "episodes": selected})
        return queued

    @_guard
    def library_delete_episode(self, item_id, episode_id):
        return self.library_mgr.delete_episode(int(item_id), int(episode_id))

    @_guard
    def library_set_category(self, item_id, category):
        return self.library_mgr.set_category(int(item_id), str(category or "auto"))

    @_guard
    def library_scan(self, folders=None, category="auto"):
        st = self.settings.snapshot()
        if folders:
            folder_specs = folders
        else:
            # Always include the current download destinations. The old lib_folders
            # default could remain pointed at the original Downloads paths after a
            # user changed dir/dir_idx in Settings, leaving the Library scanning the
            # wrong (usually empty) folders.
            folder_specs = []
            by_path = {}

            def add_folder(path, folder_category="auto"):
                path = str(path or "").strip()
                if not path:
                    return
                key = os.path.normcase(os.path.abspath(os.path.expanduser(path)))
                existing = by_path.get(key)
                if existing is None:
                    existing = {"path": path, "category": "auto"}
                    by_path[key] = existing
                    folder_specs.append(existing)
                # Folder destinations are storage locations, not reliable media
                # classifiers. Always let title metadata decide Anime vs TV.

            add_folder(st.get("dir"), "auto")
            add_folder(st.get("dir_idx"), "auto")

            # Preserve explicitly customized extra library locations, but ignore
            # the factory defaults because current dir/dir_idx are authoritative.
            default_folders = [
                str(Path.home() / "Downloads" / "WitAnime"),
                str(Path.home() / "Downloads" / "Series"),
            ]
            configured = st.get("lib_folders")
            if isinstance(configured, (list, tuple)):
                for path in configured:
                    if str(path or "").strip() and not any(
                        os.path.normcase(os.path.abspath(os.path.expanduser(str(path)))) ==
                        os.path.normcase(os.path.abspath(os.path.expanduser(default)))
                        for default in default_folders
                    ):
                        add_folder(path, "auto")
        return self.library_mgr.scan_directories(folder_specs, category)

    @_guard
    def library_status(self):
        return {"ok": True, "scanning": self.library_mgr.scanning,
                "progress": dict(self.library_mgr.scan_progress),
                "error": self.library_mgr.scan_error,
                "result": dict(self.library_mgr.last_scan_result)}

    # -------------------------------------------------------------------------
    # SUBTITLES
    # -------------------------------------------------------------------------
    @_guard
    def subtitles_search(self, show_title, season=1, episode=1, languages=None):
        st = self.settings.snapshot()
        sm = SubtitleManager(
            api_key=security.unprotect(st.get("sub_api_key_enc", "")),
            provider=st.get("sub_provider", "opensubtitles")
        )
        langs = languages or st.get("sub_langs", ["en", "ar"])
        subs = sm.search_external_subtitles(show_title, int(season), int(episode), langs)
        return {"ok": True, "subtitles": subs}

    @_guard
    def subtitles_download(self, video_path, show_title, season=1, episode=1, languages=None):
        st = self.settings.snapshot()
        sm = SubtitleManager(
            api_key=security.unprotect(st.get("sub_api_key_enc", "")),
            provider=st.get("sub_provider", "opensubtitles")
        )
        langs = languages or st.get("sub_langs", ["en", "ar"])
        res = sm.download_subtitle_for_video(video_path, show_title, int(season), int(episode), langs)
        return res

    @_guard
    def subtitles_inspect(self, video_path):
        streams = inspect_embedded_subtitles(video_path)
        return {"ok": True, "streams": streams}

    # -------------------------------------------------------------------------
    # MEDIA SERVER (PLEX / JELLYFIN)
    # -------------------------------------------------------------------------
    @_guard
    def mediaserver_test(self, server_type, server_url, token):
        ms = MediaServerClient(server_type=server_type, server_url=server_url)
        ms.set_token(token)
        return ms.test_connection()

    @_guard
    def mediaserver_libraries(self, server_type, server_url, token):
        ms = MediaServerClient(server_type=server_type, server_url=server_url)
        ms.set_token(token)
        return ms.get_libraries()

    @_guard
    def mediaserver_refresh(self, library_id=None):
        st = self.settings.snapshot()
        ms = MediaServerClient(
            server_type=st.get("ms_type", "plex"),
            server_url=st.get("ms_url", ""),
            encrypted_token=st.get("ms_token_enc", "")
        )
        lib_id = library_id or st.get("ms_library_id")
        return ms.refresh_library(lib_id)

    @_guard
    def mediaserver_save(self, server_type, server_url, token, library_id="", auto_refresh=False):
        enc = security.protect(token) if token else ""
        patch = {
            "ms_type": server_type,
            "ms_url": server_url,
            "ms_library_id": library_id,
            "ms_auto_refresh": bool(auto_refresh)
        }
        if token:
            patch["ms_token_enc"] = enc
        return self.save_settings(patch)

    # -------------------------------------------------------------------------
    # SUBTITLE DISCOVERY & DOWNLOAD HISTORY
    # -------------------------------------------------------------------------
    @_guard
    def subtitles_discover(self, show_title, season=1, episodes=None, source="idx"):
        """
        Subtitle discovery for shows:
        - WitAnime: returns built-in Arabic subtitles info, no external prompt.
        - 111477: checks native index files and configured external subtitle providers.
        """
        if source == "wit":
            return {
                "ok": True,
                "source": "wit",
                "found": True,
                "languages": [{
                    "code": "ar",
                    "name": "Arabic",
                    "coverage_text": "Built-in with video",
                    "all_covered": True,
                    "source": "witanime"
                }],
                "message": "WitAnime episodes include built-in Arabic subtitles."
            }

        st = self.settings.snapshot()
        sm = SubtitleManager(
            api_key=security.unprotect(st.get("sub_api_key_enc", "")),
            provider=st.get("sub_provider", "opensubtitles")
        )
        native_subs = self.idx.get("data", {}).get("subtitles", [])
        sc = int(season) if season not in (None, "", "all") else 1
        eps_list = [int(x) for x in episodes] if episodes else None
        return sm.discover_subtitles(show_title, season=sc, episodes=eps_list, native_subtitles=native_subs)

    @_guard
    def disk_space_info(self, folder):
        v = validate_folder(folder)
        if not v["ok"]: return {"ok": False, "error": v["message"]}
        p = Path(folder).expanduser()
        base = _nearest_existing(p) or p
        try:
            usage = shutil.disk_usage(base)
            free = int(usage.free)
            return {"ok": True, "free_bytes": free, "free_label": fmt_size(free), "path": str(base)}
        except OSError as ex:
            return {"ok": False, "error": f"Could not read free space for this drive: {ex}"}

    @_guard
    def get_show_history(self, source, show_id, dest_dir=None, legacy_show_id=None):
        """
        Check download history and on-disk files for a show.
        Distinguishes between:
          1. on_disk: currently present on disk
          2. downloaded: in history database (previously downloaded, e.g. watched and deleted)
          3. unseen: never downloaded

        Every call also looks at the show's folders and records finished files the history did not know about,
        so the history keeps up with what is really on disk.
        """
        st = self.settings.snapshot()
        aliases = [legacy_show_id] if legacy_show_id else []
        try:
            db.merge_history_aliases(source, show_id, aliases)   # one show, one identity
        except Exception as ex:
            logger.debug("Could not merge history aliases: %s", ex)
        before = db.get_download_history(source, show_id, aliases=aliases)
        is_movie = bool(source == "idx" and ((getattr(self, "idx", None) or {}).get("data") or {}).get("movie_mode")) or \
            any(h.get("media_type") == "movie" for h in before)
        title = legacy_show_id or next((h.get("show_title") for h in before if h.get("show_title")), "") or show_id
        found, _ = self._scan_and_sync_history(
            source, show_id, title, hint=dest_dir, aliases=aliases,
            stored_paths=[h.get("file_path") for h in before], record=not is_movie)
        hist = db.get_download_history(source, show_id, aliases=aliases)
        downloaded_map = {h["episode_key"]: h for h in hist}
        on_disk_keys = history_sync.disk_keys(source, found)

        downloaded_keys = set(downloaded_map.keys())
        if source == "idx":
            for entry in hist:
                try:
                    season = int(entry.get("season") if entry.get("season") is not None else 1)
                    first = int(entry.get("episode"))
                    last = int(entry.get("episode_end") or first)
                except (TypeError, ValueError):
                    continue
                for ep in range(first, last + 1):
                    downloaded_keys.add(f"{season}:{ep}")
        keys = sorted(downloaded_keys)
        return {
            "ok": True,
            "source": source,
            "show_id": show_id,
            "downloaded_keys": keys,
            "history_keys": keys,
            "on_disk_keys": sorted(on_disk_keys),
            "history": hist,
            "batch_size": int(st.get("batch_size", 7))
        }

    @_guard
    def unmark_downloaded_episodes(self, source, show_id, episode_keys, legacy_show_id=None):
        aliases = [legacy_show_id] if legacy_show_id else []
        return {"ok": db.unmark_download_history_episodes(source, show_id, episode_keys, aliases=aliases)}

    @_guard
    def clear_show_history(self, source, show_id, legacy_show_id=None):
        ok = db.clear_download_history(source, show_id)
        if legacy_show_id and legacy_show_id != show_id:
            ok = db.clear_download_history(source, legacy_show_id) and ok
        return {"ok": ok}

    # -------------------------------------------------------------------------
    # NOTIFICATIONS
    # -------------------------------------------------------------------------
    @_guard
    def notifications_list(self):
        conn = db.get_connection()
        try:
            cur = conn.execute("SELECT * FROM notifications ORDER BY created_at DESC LIMIT 50;")
            return {"ok": True, "notifications": [dict(r) for r in cur.fetchall()]}
        finally:
            conn.close()

    @_guard
    def notifications_clear(self):
        with db._write_lock:
            conn = db.get_connection()
            try:
                conn.execute("UPDATE notifications SET read = 1;")
                conn.commit()
                return {"ok": True}
            finally:
                conn.close()
