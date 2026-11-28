"""
library_manager.py - Local media library scanner and manager.

Features:
  - Strictly read-only file scanner (never alters, moves, or deletes files).
  - Robust regex pattern parser for video filenames (SxxExx, Season x Episode y, [Group] Anime - 01, etc.).
  - Supports MKV, MP4, AVI, WEBM, TS, M4V.
  - Groups files into shows, seasons, and episodes.
  - Calculates missing episodes and completion status.
  - Asynchronous non-blocking background scanning with real-time progress callbacks.
  - Database persistence in SQLite.
"""
import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional, Any, Callable, Tuple

import db

logger = logging.getLogger("library_manager")

SUPPORTED_EXTENSIONS = {".mkv", ".mp4", ".avi", ".webm", ".ts", ".m4v"}

# Filename parsing regexes
# 1. Standard: Show.Name.S01E05.mkv or Show Name - S01E05-E06.mkv
P_SEASON_EP = re.compile(
    r"^(?P<title>.+?)[._ -]+[Ss](?P<season>\d{1,2})[._ -]*[Ee](?P<ep>\d{1,3})(?:-[Ee]?(?P<ep_end>\d{1,3}))?",
    re.I
)
# 2. Season word: Show Name Season 1 Episode 5.mkv
P_SEASON_WORD = re.compile(
    r"^(?P<title>.+?)[._ -]+Season[._ -]*(?P<season>\d{1,2})[._ -]+Episode[._ -]*(?P<ep>\d{1,3})",
    re.I
)
# 3. Anime style: [ReleaseGroup] Show Name - 05 [1080p].mkv or Show Name - 05.mkv
P_ANIME_EP = re.compile(
    r"^(?:\[(?P<group>[^\]]+)\][._ -]*)?(?P<title>.+?)[._ -]+(?:-\s*)?(?:[Ee]p?(?:isode)?[._ -]*)?(?P<ep>\d{1,3})(?:\s*\[|\s*\(|\.|\s*$)",
    re.I
)
# 4. Folder season context: inside /Season 1/ -> 05 - Episode Title.mkv or E05.mkv
P_EP_ONLY = re.compile(
    r"^(?:[Ee]p?(?:isode)?[._ -]*)?(?P<ep>\d{1,3})(?:-[Ee]?(?P<ep_end>\d{1,3}))?[._ -]*(?P<rest>.*)$",
    re.I
)


def clean_title(raw: str) -> str:
    s = re.sub(r"[._]+", " ", raw).strip()
    # Strip trailing resolution / source tags if left over
    s = re.sub(r"\b(1080p|720p|480p|2160p|4k|bluray|web-dl|webrip|hdtv|x264|x265|hevc|av1)\b.*$", "", s, flags=re.I).strip()
    return s.strip(" -")


def parse_video_filename(filename: str, parent_folder: str = "") -> Optional[Dict[str, Any]]:
    """
    Extract title, season, episode, and episode_end from filename and optional folder context.
    Returns: {"title": str, "season": int, "episode": int, "episode_end": int or None} or None
    """
    stem, ext = os.path.splitext(filename)
    if ext.lower() not in SUPPORTED_EXTENSIONS:
        return None

    # Check for season in parent folder (e.g. "Season 2" or "S02")
    folder_season = 1
    m_folder = re.search(r"\b(?:Season|S)[._ -]*(\d{1,2})\b", parent_folder, re.I)
    if m_folder:
        folder_season = int(m_folder.group(1))

    # Match 1: SxxExx
    m1 = P_SEASON_EP.match(stem)
    if m1:
        title = clean_title(m1.group("title"))
        season = int(m1.group("season"))
        ep = int(m1.group("ep"))
        ep_end = int(m1.group("ep_end")) if m1.group("ep_end") else None
        return {"title": title, "season": season, "episode": ep, "episode_end": ep_end, "ext": ext}

    # Match 2: Season X Episode Y
    m2 = P_SEASON_WORD.match(stem)
    if m2:
        title = clean_title(m2.group("title"))
        season = int(m2.group("season"))
        ep = int(m2.group("ep"))
        return {"title": title, "season": season, "episode": ep, "episode_end": None, "ext": ext}

    # Match 3: Anime style
    m3 = P_ANIME_EP.match(stem)
    if m3:
        title = clean_title(m3.group("title"))
        # If anime title is just numbers or empty, fallback
        if title:
            ep = int(m3.group("ep"))
            return {"title": title, "season": folder_season, "episode": ep, "episode_end": None, "ext": ext}

    # Match 4: Pure episode under season folder
    m4 = P_EP_ONLY.match(stem)
    if m4 and folder_season:
        ep = int(m4.group("ep"))
        ep_end = int(m4.group("ep_end")) if m4.group("ep_end") else None
        title = clean_title(parent_folder)
        return {"title": title, "season": folder_season, "episode": ep, "episode_end": ep_end, "ext": ext}

    # If it's a video file without explicit episode, treat as movie or single release
    return {
        "title": clean_title(stem),
        "season": 1,
        "episode": 1,
        "episode_end": None,
        "ext": ext
    }


class LibraryManager:
    def __init__(self, db_path=None):
        self.db_path = db_path
        self.lock = threading.RLock()
        self.scanning = False
        self.scan_progress = {"scanned_files": 0, "found_shows": 0, "current_dir": ""}

    def get_items(self, category: Optional[str] = None, search_query: str = "") -> List[Dict[str, Any]]:
        conn = db.get_connection(self.db_path)
        try:
            sql = "SELECT * FROM library_items WHERE 1=1"
            params = []
            if category and category != "all":
                sql += " AND category = ?"
                params.append(category)
            if search_query:
                sql += " AND title LIKE ?"
                params.append(f"%{search_query.strip()}%")
            sql += " ORDER BY title ASC;"

            cur = conn.execute(sql, params)
            items = []
            for r in cur.fetchall():
                d = dict(r)
                # Fetch missing episodes for this show
                d["missing_episodes"] = self._compute_missing_episodes(d["id"])
                items.append(d)
            return items
        finally:
            conn.close()

    def get_item_episodes(self, item_id: int) -> List[Dict[str, Any]]:
        conn = db.get_connection(self.db_path)
        try:
            cur = conn.execute(
                "SELECT * FROM library_episodes WHERE item_id = ? ORDER BY season ASC, episode ASC;",
                (item_id,)
            )
            eps = []
            for r in cur.fetchall():
                d = dict(r)
                try:
                    d["subtitles"] = json.loads(d.pop("subtitles_json") or "[]")
                except Exception:
                    d["subtitles"] = []
                eps.append(d)
            return eps
        finally:
            conn.close()

    def _compute_missing_episodes(self, item_id: int) -> Dict[str, List[int]]:
        """Identify missing episodes per season (e.g. {'Season 1': [3, 4]})."""
        conn = db.get_connection(self.db_path)
        try:
            cur = conn.execute(
                "SELECT season, episode, episode_end FROM library_episodes WHERE item_id = ? ORDER BY season, episode;",
                (item_id,)
            )
            seasons: Dict[int, set] = {}
            for r in cur.fetchall():
                sn = r["season"]
                ep = r["episode"]
                ep_end = r["episode_end"] or ep
                seasons.setdefault(sn, set()).update(range(ep, ep_end + 1))

            missing: Dict[str, List[int]] = {}
            for sn, eps in seasons.items():
                if not eps:
                    continue
                min_ep = min(eps)
                max_ep = max(eps)
                # Missing episodes between 1 and max_ep
                full_range = set(range(1, max_ep + 1))
                gaps = sorted(list(full_range - eps))
                if gaps:
                    missing[f"Season {sn}"] = gaps
            return missing
        finally:
            conn.close()

    def scan_directories(self, folder_paths: List[str], category: str = "anime", on_progress: Optional[Callable] = None):
        """
        Scan folders asynchronously and update library metadata.
        Strictly READ-ONLY: never renames, moves, or deletes any file.
        """
        with self.lock:
            if self.scanning:
                return {"ok": False, "error": "Scan already in progress"}
            self.scanning = True

        def worker():
            try:
                self._run_scan(folder_paths, category, on_progress)
            finally:
                with self.lock:
                    self.scanning = False

        t = threading.Thread(target=worker, daemon=True, name="LibraryScanner")
        t.start()
        return {"ok": True}

    def _run_scan(self, folder_paths: List[str], category: str, on_progress: Optional[Callable]):
        total_scanned = 0
        shows_found: Dict[str, Dict[str, Any]] = {}

        for folder in folder_paths:
            p = Path(folder).expanduser()
            if not p.is_dir():
                continue

            for root, _, files in os.walk(str(p)):
                self.scan_progress["current_dir"] = root
                parent_name = os.path.basename(root)

                for f in files:
                    ext = os.path.splitext(f)[1].lower()
                    if ext not in SUPPORTED_EXTENSIONS:
                        continue

                    total_scanned += 1
                    file_path = os.path.join(root, f)
                    try:
                        file_size = os.path.getsize(file_path)
                    except OSError:
                        file_size = 0

                    parsed = parse_video_filename(f, parent_name)
                    if not parsed or not parsed["title"]:
                        continue

                    title = parsed["title"]
                    # Group by title and base folder
                    show_key = f"{category}:{title.lower()}"
                    if show_key not in shows_found:
                        shows_found[show_key] = {
                            "category": category,
                            "title": title,
                            "folder_path": root if parent_name.lower().startswith("season") else os.path.dirname(file_path),
                            "episodes": [],
                            "total_size": 0,
                        }

                    shows_found[show_key]["episodes"].append({
                        "season": parsed["season"],
                        "episode": parsed["episode"],
                        "episode_end": parsed["episode_end"],
                        "title": parsed["title"],
                        "file_path": file_path,
                        "file_size": file_size,
                        "container": parsed["ext"].lstrip(".").upper(),
                    })
                    shows_found[show_key]["total_size"] += file_size

                    if on_progress and total_scanned % 15 == 0:
                        on_progress(total_scanned, len(shows_found), root)

        # Persist shows into database
        now = time.time()
        with db._write_lock:
            conn = db.get_connection(self.db_path)
            try:
                for show in shows_found.values():
                    # Check or insert library_item
                    cur = conn.execute(
                        """
                        INSERT INTO library_items (
                            category, title, folder_path, total_episodes, downloaded_episodes,
                            total_size, status, last_scanned
                        ) VALUES (?, ?, ?, ?, ?, ?, 'incomplete', ?)
                        ON CONFLICT(folder_path) DO UPDATE SET
                            title = excluded.title,
                            category = excluded.category,
                            total_size = excluded.total_size,
                            downloaded_episodes = excluded.downloaded_episodes,
                            last_scanned = excluded.last_scanned;
                        """,
                        (show["category"], show["title"], show["folder_path"],
                         len(show["episodes"]), len(show["episodes"]),
                         show["total_size"], now)
                    )
                    # Get item_id
                    cur = conn.execute("SELECT id FROM library_items WHERE folder_path = ?;", (show["folder_path"],))
                    row = cur.fetchone()
                    if not row:
                        continue
                    item_id = row[0]

                    # Insert episodes
                    for ep in show["episodes"]:
                        conn.execute(
                            """
                            INSERT INTO library_episodes (
                                item_id, season, episode, episode_end, title,
                                file_path, file_size, container, subtitles_json
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, '[]')
                            ON CONFLICT(file_path) DO UPDATE SET
                                file_size = excluded.file_size,
                                container = excluded.container;
                            """,
                            (item_id, ep["season"], ep["episode"], ep["episode_end"],
                             ep["title"], ep["file_path"], ep["file_size"], ep["container"])
                        )
                conn.commit()
            finally:
                conn.close()

        if on_progress:
            on_progress(total_scanned, len(shows_found), "Complete")
