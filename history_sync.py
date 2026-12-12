"""history_sync.py - look at the folders where episodes are supposed to be and report what is really there.

The download history (db.py) remembers every episode that was downloaded, even after its file is deleted.
This module is the other half: it reads the show folders on disk so that

  * an episode that is already on disk but was never written to the history (downloaded by an older version,
    "already downloaded, skipping", copied in by hand, ...) can be added to it, and
  * the app can tell "on disk now" from "downloaded earlier, file since deleted".

Nothing here touches the database or the network; it only lists folders and parses file names.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

import index_core as ic

VIDEO_SUFFIXES = {".mkv", ".mp4", ".avi", ".webm", ".m4v", ".ts", ".mov", ".wmv", ".mpg", ".mpeg"}
MAX_DEPTH = 3                      # show folder -> season folder -> (one spare level)

# The WitAnime engine always names its files "E05 - <name>.<ext>". Trust that prefix before anything else:
# the generic parser would read "E10 - Ben 10 Alien Force S01E01.mp4" as episode 1.
_WIT_NAME = re.compile(r"^E(\d{1,4})\s*-\s", re.I)
_FALLBACK_E = re.compile(r"(?:^|[^\w])(?:e|ep|episode)[ ._-]*(\d{1,4})(?!\d)", re.I)
_FALLBACK_TAIL = re.compile(r"[-_ ](\d{1,4})$")


def parse_episode_span(stem, source, folder_season=None):
    """File name (without extension) -> (season, first_episode, last_episode), or None if it is not an episode.

    WitAnime episodes are always season 1. 111477 names are read with the same parser the indexer uses, with the
    containing "Season NN" folder as context for names such as "Episode 04.mkv".
    """
    name = str(stem or "")
    if source == "wit":
        m = _WIT_NAME.match(name)
        if m:
            n = int(m.group(1))
            return 1, n, n
    parsed = ic.parse_name(name, folder_season=folder_season)
    if parsed.episode is not None:
        season = parsed.season if parsed.season is not None else folder_season
        season = int(season) if season is not None else 1
        first = int(parsed.episode)
        last = int(parsed.episode_end) if parsed.episode_end is not None else first
        return (1 if source == "wit" else season), first, max(first, last)
    m = _FALLBACK_E.search(name) or _FALLBACK_TAIL.search(name)
    if m:
        n = int(m.group(1))
        season = 1 if source == "wit" or folder_season is None else int(folder_season)
        return season, n, n
    return None


def episode_keys(source, season, first, last):
    """Every history key a file covers. WitAnime: "5". 111477: "2:5"."""
    if source == "wit":
        return [str(n) for n in range(first, last + 1)]
    return [f"{season}:{n}" for n in range(first, last + 1)]


def disk_keys(source, found):
    """The keys the UI compares against (111477 also accepts the bare episode number, as before)."""
    keys = set()
    for item in found:
        for n in range(item["episode"], item["episode_end"] + 1):
            if source == "wit":
                keys.add(str(n))
            else:
                keys.add(f"{item['season']}:{n}")
                keys.add(str(n))
    return keys


def scan_show_folder(source, root, max_depth=MAX_DEPTH):
    """Finished video files below `root` -> [{season, episode, episode_end, path, size, mtime}], oldest first.

    Partial downloads (".part"), empty files and anything that is not a video are ignored. If two files cover the
    same episode the newest one is reported.
    """
    root = Path(root)
    found = {}
    try:
        if not root.is_dir():
            return []
    except OSError:
        return []
    root_season = ic.season_number(root.name)

    def walk(folder, depth, season):
        try:
            entries = list(os.scandir(folder))
        except OSError:
            return
        for entry in entries:
            try:
                if entry.is_dir(follow_symlinks=False):
                    if depth < max_depth:
                        sub = ic.season_number(entry.name)
                        walk(entry.path, depth + 1, sub if sub is not None else season)
                    continue
                if not entry.is_file():
                    continue
                suffix = os.path.splitext(entry.name)[1].lower()
                if suffix not in VIDEO_SUFFIXES:
                    continue
                stat = entry.stat()
                if stat.st_size <= 0:
                    continue
                span = parse_episode_span(os.path.splitext(entry.name)[0], source, season)
            except OSError:
                continue
            if span is None:
                continue
            s, first, last = span
            item = {"season": s, "episode": first, "episode_end": last, "path": entry.path,
                    "size": stat.st_size, "mtime": stat.st_mtime}
            old = found.get((s, first, last))
            if old is None or item["mtime"] > old["mtime"]:
                found[(s, first, last)] = item

    walk(str(root), 0, root_season)
    return sorted(found.values(), key=lambda i: (i["season"], i["episode"], i["mtime"]))


def find_episode_file(source, root, season, episode, hint_name=""):
    """Path of the finished file for one episode below `root`, or None. `hint_name` is the engine's file name."""
    hint = str(hint_name or "").strip()
    if hint:
        try:
            direct = Path(root) / hint
            if direct.is_file() and direct.stat().st_size > 0:
                return str(direct)
        except OSError:
            pass
    for item in scan_show_folder(source, root):
        if item["season"] == int(season) and item["episode"] <= int(episode) <= item["episode_end"]:
            return item["path"]
    return None


def _same(a, b):
    try:
        return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))
    except (OSError, ValueError):
        return False


def candidate_folders(base_dir, names, hint=None, stored_paths=()):
    """Every existing folder where this show's episodes may live, best guess first, without duplicates.

    base_dir      the download folder from Settings (may be empty)
    names         show title / id / slug; each is tried as-is and in its Windows-safe form
    hint          the folder the interface expects
    stored_paths  paths remembered in the history (a folder, or the video file itself)

    The download folder itself is never returned: scanning it would mix every show together.
    """
    base = str(base_dir or "").strip()
    out = []

    def add(p):
        if not p:
            return
        try:
            path = Path(p).expanduser()
            if not path.is_dir():
                return
            if base and _same(path, base):
                return
            if path.parent == path:                      # a drive root
                return
        except (OSError, ValueError):
            return
        if not any(_same(path, q) for q in out):
            out.append(path)

    add(hint)
    if base:
        for name in names:
            name = str(name or "").strip()
            if not name or re.match(r"^https?://", name, re.I):
                continue
            add(Path(base) / ic.safe_filename(name))
            add(Path(base) / name)
    for stored in stored_paths:
        if not stored:
            continue
        try:
            p = Path(stored)
            if p.is_file():
                p = p.parent
            while ic.season_number(p.name) is not None and p.parent != p:
                p = p.parent                             # ".../Show/Season 02" -> ".../Show"
        except (OSError, ValueError):
            continue
        add(p)
    return out
