"""Local, read-only media library scanner and index.

The scanner only reads media files.  It indexes media by show/movie rather than
by the directory containing the first file, so flat download folders and
season-based folders both work correctly.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

import db

logger = logging.getLogger("library_manager")

SUPPORTED_EXTENSIONS = {".mkv", ".mp4", ".avi", ".webm", ".ts", ".m4v", ".mov", ".mpg", ".mpeg"}
VALID_CATEGORIES = {"anime", "tv", "movie"}
SEASON_DIR = re.compile(r"^(?:season|series|s)[ ._-]*\d{1,2}$", re.I)

P_SEASON_EP = re.compile(
    r"^(?P<title>.+?)[._ -]+[Ss](?P<season>\d{1,2})[._ -]*[Ee](?P<ep>\d{1,3})(?:-[Ee]?(?P<ep_end>\d{1,3}))?",
    re.I,
)
P_SEASON_WORD = re.compile(
    r"^(?P<title>.+?)[._ -]+Season[._ -]*(?P<season>\d{1,2})[._ -]+Episode[._ -]*(?P<ep>\d{1,3})",
    re.I,
)
P_ANIME_EP = re.compile(
    r"^(?:\[(?P<group>[^\]]+)\][._ -]*)?(?P<title>.+?)[._ -]+(?:-\s*)?(?:[Ee]p?(?:isode)?[._ -]*)?(?P<ep>\d{1,3})(?:\s*\[|\s*\(|\.|\s*$)",
    re.I,
)
P_EP_ONLY = re.compile(
    r"^(?:[Ee]p?(?:isode)?[._ -]*)?(?P<ep>\d{1,3})(?:-[Ee]?(?P<ep_end>\d{1,3}))?[._ -]*(?P<rest>.*)$",
    re.I,
)


def clean_title(raw: str) -> str:
    value = re.sub(r"[._]+", " ", str(raw or "")).strip()
    value = re.sub(
        r"\b(2160p|1080p|720p|480p|4k|bluray|web-dl|webrip|hdtv|x264|x265|hevc|av1)\b.*$",
        "",
        value,
        flags=re.I,
    ).strip()
    return value.strip(" -._")


def _season_folder_name(value: str) -> bool:
    return bool(SEASON_DIR.match(str(value or "").strip()))


def parse_video_filename(filename: str, parent_folder: str = "") -> Optional[Dict[str, Any]]:
    """Parse common TV/anime filenames; otherwise classify a video as a movie."""
    stem, ext = os.path.splitext(filename)
    if ext.lower() not in SUPPORTED_EXTENSIONS:
        return None

    folder_match = re.search(r"\b(?:Season|Series|S)[._ -]*(\d{1,2})\b", parent_folder, re.I)
    folder_season = int(folder_match.group(1)) if folder_match else None

    m = P_SEASON_EP.match(stem)
    if m:
        title = clean_title(m.group("title"))
        if title:
            return {
                "title": title, "season": int(m.group("season")), "episode": int(m.group("ep")),
                "episode_end": int(m.group("ep_end")) if m.group("ep_end") else None,
                "ext": ext, "is_episode": True,
            }

    m = P_SEASON_WORD.match(stem)
    if m:
        title = clean_title(m.group("title"))
        if title:
            return {"title": title, "season": int(m.group("season")), "episode": int(m.group("ep")),
                    "episode_end": None, "ext": ext, "is_episode": True}

    # A bare number is meaningful only inside a clearly named season folder.
    if folder_season is not None:
        m = P_EP_ONLY.match(stem)
        if m:
            return {"title": clean_title(parent_folder), "season": folder_season,
                    "episode": int(m.group("ep")),
                    "episode_end": int(m.group("ep_end")) if m.group("ep_end") else None,
                    "ext": ext, "is_episode": True}

    # Anime-style filenames such as "[Group] Show - 05 [1080p]".
    # Avoid interpreting a four-digit year as an episode number.
    m = P_ANIME_EP.match(stem)
    if m:
        title = clean_title(m.group("title"))
        episode = int(m.group("ep"))
        if title and 0 < episode <= 999:
            return {"title": title, "season": folder_season or 1, "episode": episode,
                    "episode_end": None, "ext": ext, "is_episode": True}

    return {"title": clean_title(stem), "season": 1, "episode": 1, "episode_end": None,
            "ext": ext, "is_episode": False}


def _path_is_within(path: str, root: str) -> bool:
    try:
        return os.path.commonpath([os.path.normcase(os.path.abspath(path)),
                                   os.path.normcase(os.path.abspath(root))]) == os.path.normcase(os.path.abspath(root))
    except (ValueError, OSError):
        return False


def _normal_title(value: str) -> str:
    return re.sub(r"\s+", " ", clean_title(value)).casefold()


def _safe_key_title(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", _normal_title(value)).strip("-")
    return slug[:90] or "media"


def _category_for(category_hint: str, path: str, parsed: Dict[str, Any]) -> str:
    parts = [p.casefold() for p in Path(path).parts]
    if any(p in {"movie", "movies", "film", "films"} for p in parts):
        return "movie"
    if any(p in {"anime", "witanime", "animes"} for p in parts):
        return "anime"
    if any(p in {"tv", "tvs", "series", "shows", "kdrama", "asiandrama", "drama"} for p in parts):
        return "tv"
    # A destination may contain both films and episodic downloads.  The folder
    # hint applies to episodes, but must not turn a standalone movie into a show.
    if not parsed.get("is_episode"):
        return "movie"
    hint = str(category_hint or "auto").lower()
    if hint in {"anime", "tv"}:
        return hint
    return "tv"


def _folder_identity(scan_root: Path, file_parent: Path, title: str) -> tuple[str, str]:
    """Return (unique DB identity, user-facing folder path)."""
    current = file_parent
    season_parent = None
    while True:
        if _season_folder_name(current.name):
            season_parent = current.parent
            break
        if current == scan_root or current.parent == current:
            break
        current = current.parent

    if season_parent is not None:
        show_dir = season_parent
        return str(show_dir.resolve()), str(show_dir.resolve())

    try:
        relative_parts = file_parent.resolve().relative_to(scan_root.resolve()).parts
    except (ValueError, OSError):
        relative_parts = ()

    if relative_parts:
        show_dir = scan_root / relative_parts[0]
        return str(show_dir.resolve()), str(show_dir.resolve())

    # Multiple shows may share one flat destination directory.  Store a stable
    # logical key while displaying the real destination directory in the UI.
    root_text = str(scan_root.resolve())
    return f"{root_text}::flat::{_safe_key_title(title)}", root_text


class LibraryManager:
    def __init__(self, db_path=None):
        self.db_path = db_path
        self.lock = threading.RLock()
        self.scanning = False
        self.scan_error = ""
        self.last_scan_result: Dict[str, Any] = {}
        self.scan_progress = {"scanned_files": 0, "found_shows": 0, "current_dir": "", "total_files": 0}

    def get_items(self, category: Optional[str] = None, search_query: str = "") -> List[Dict[str, Any]]:
        conn = db.get_connection(self.db_path)
        try:
            sql = "SELECT * FROM library_items WHERE 1=1"
            params: list[Any] = []
            if category and category != "all":
                sql += " AND category = ?"
                params.append(category)
            if search_query:
                sql += " AND title LIKE ?"
                params.append(f"%{search_query.strip()}%")
            sql += " ORDER BY title COLLATE NOCASE ASC;"

            items = []
            for row in conn.execute(sql, params).fetchall():
                item = dict(row)
                counts = conn.execute(
                    "SELECT COUNT(DISTINCT season || ':' || episode), COUNT(DISTINCT season) "
                    "FROM library_episodes WHERE item_id = ?", (item["id"],)
                ).fetchone()
                item["episode_count"] = int(counts[0] or 0)
                item["season_count"] = int(counts[1] or 0)
                missing = self._compute_missing_episodes(item["id"], conn=conn)
                item["missing_episodes"] = missing
                item["missing_count"] = sum(len(values) for values in missing.values())
                item["path"] = item["folder_path"].split("::flat::", 1)[0]
                items.append(item)
            return items
        finally:
            conn.close()

    def get_item_episodes(self, item_id: int) -> List[Dict[str, Any]]:
        conn = db.get_connection(self.db_path)
        try:
            rows = conn.execute(
                "SELECT * FROM library_episodes WHERE item_id = ? ORDER BY season ASC, episode ASC;",
                (item_id,),
            ).fetchall()
            episodes: list[Dict[str, Any]] = []
            present: Dict[int, set[int]] = {}
            for row in rows:
                item = dict(row)
                try:
                    item["subtitles"] = json.loads(item.pop("subtitles_json", "[]") or "[]")
                except (TypeError, ValueError):
                    item["subtitles"] = []
                season = int(item.get("season") or 1)
                episode = int(item.get("episode") or 1)
                present.setdefault(season, set()).update(range(episode, int(item.get("episode_end") or episode) + 1))
                item.update({
                    "season_number": season,
                    "episode_number": episode,
                    "file_name": Path(item.get("file_path") or "").name,
                    "is_missing": False,
                })
                episodes.append(item)

            for season, numbers in present.items():
                if not numbers:
                    continue
                for missing in sorted(set(range(1, max(numbers) + 1)) - numbers):
                    episodes.append({"season_number": season, "episode_number": missing,
                                     "is_missing": True, "file_path": "", "file_name": "Missing Episode",
                                     "title": "Missing Episode", "subtitles": []})
            episodes.sort(key=lambda e: (e.get("season_number", 1), e.get("episode_number", 1),
                                         bool(e.get("is_missing"))))
            return episodes
        finally:
            conn.close()

    def _compute_missing_episodes(self, item_id: int, conn=None) -> Dict[str, List[int]]:
        owned = conn is None
        connection = conn or db.get_connection(self.db_path)
        try:
            rows = connection.execute(
                "SELECT season, episode, episode_end FROM library_episodes WHERE item_id = ? ORDER BY season, episode;",
                (item_id,),
            ).fetchall()
            seasons: Dict[int, set[int]] = {}
            for row in rows:
                season = int(row["season"] or 1)
                start = int(row["episode"] or 1)
                end = int(row["episode_end"] or start)
                seasons.setdefault(season, set()).update(range(start, end + 1))
            missing = {}
            for season, numbers in seasons.items():
                if numbers:
                    gaps = sorted(set(range(1, max(numbers) + 1)) - numbers)
                    if gaps:
                        missing[f"Season {season}"] = gaps
            return missing
        finally:
            if owned:
                connection.close()

    @staticmethod
    def _normalise_folder_specs(folder_paths: Iterable[Any], default_category: str) -> list[dict[str, str]]:
        specs: list[dict[str, str]] = []
        seen: set[str] = set()
        for entry in folder_paths or []:
            if isinstance(entry, dict):
                raw_path = entry.get("path") or entry.get("folder") or ""
                category = entry.get("category") or default_category
            elif isinstance(entry, (tuple, list)) and entry:
                raw_path = entry[0]
                category = entry[1] if len(entry) > 1 else default_category
            else:
                raw_path, category = entry, default_category
            raw_path = str(raw_path or "").strip()
            if not raw_path:
                continue
            path = str(Path(raw_path).expanduser().resolve())
            marker = os.path.normcase(path)
            if marker in seen:
                continue
            seen.add(marker)
            specs.append({"path": path, "category": str(category or "auto").lower()})
        return specs

    def scan_directories(self, folder_paths: Iterable[Any], category: str = "auto",
                         on_progress: Optional[Callable] = None):
        specs = self._normalise_folder_specs(folder_paths, category)
        valid = [spec for spec in specs if Path(spec["path"]).is_dir()]
        if not valid:
            requested = [spec["path"] for spec in specs]
            return {"ok": False, "error": ("No library folders are available to scan. Set your download folders in Settings, "
                                               "then try again." if not requested else
                                               "None of the configured library folders exists. Check the download folders in Settings.")}

        with self.lock:
            if self.scanning:
                return {"ok": False, "error": "A library scan is already in progress."}
            self.scanning = True
            self.scan_error = ""
            self.last_scan_result = {}
            self.scan_progress = {"scanned_files": 0, "found_shows": 0, "current_dir": "", "total_files": 0}

        def worker():
            try:
                self.last_scan_result = self._run_scan(valid, category="auto", on_progress=on_progress)
            except Exception as exc:  # preserve the old index if a scan fails
                logger.exception("Media library scan failed")
                self.scan_error = f"Library scan failed: {exc}"
                self.last_scan_result = {"ok": False, "error": self.scan_error}
            finally:
                with self.lock:
                    self.scanning = False

        thread = threading.Thread(target=worker, daemon=True, name="LibraryScanner")
        thread.start()
        return {"ok": True, "started": True, "folders": len(valid)}

    def _run_scan(self, folder_specs: List[Any], category: str = "auto",
                  on_progress: Optional[Callable] = None) -> Dict[str, Any]:
        # Keep the original private method call shape used by project diagnostics/tests.
        if callable(category) and on_progress is None:
            on_progress, category = category, "auto"
        folder_specs = self._normalise_folder_specs(folder_specs, category)
        total_scanned = 0
        discovered: Dict[str, Dict[str, Any]] = {}
        scanned_roots = [str(Path(spec["path"]).resolve()) for spec in folder_specs]
        discovered_paths: set[str] = set()

        for spec in folder_specs:
            scan_root = Path(spec["path"]).resolve()
            category_hint = spec.get("category", "auto")
            for root, dirs, files in os.walk(str(scan_root), followlinks=False):
                dirs[:] = [d for d in dirs if d.casefold() not in {
                    "$recycle.bin", "system volume information", "@eadir", "sample", "samples", ".git",
                    "__pycache__", "index_cache", "cache", "temp", "tmp"
                }]
                current_dir = Path(root)
                self.scan_progress["current_dir"] = root
                for filename in files:
                    if Path(filename).suffix.lower() not in SUPPORTED_EXTENSIONS:
                        continue
                    full_path = str((current_dir / filename).resolve())
                    if full_path in discovered_paths:
                        continue
                    discovered_paths.add(full_path)
                    total_scanned += 1
                    try:
                        file_size = os.path.getsize(full_path)
                    except OSError:
                        logger.debug("Could not stat library file %s", full_path)
                        continue

                    parsed = parse_video_filename(filename, current_dir.name)
                    if not parsed or not parsed.get("title"):
                        continue
                    identity, display_path = _folder_identity(scan_root, current_dir, parsed["title"])
                    if current_dir.name and _season_folder_name(current_dir.name):
                        parsed_title = clean_title(current_dir.name)
                        if parsed["title"].casefold() == parsed_title.casefold():
                            parsed["title"] = clean_title(Path(display_path).name) or parsed["title"]
                    title = clean_title(parsed["title"])
                    if not title:
                        continue
                    cat = _category_for(category_hint, full_path, parsed)
                    key = f"{cat}:{identity.casefold()}:{_normal_title(title)}"
                    show = discovered.setdefault(key, {
                        "category": cat, "title": title, "folder_path": identity,
                        "display_path": display_path, "episodes": {}, "total_size": 0,
                    })
                    # Keep one database record per actual file. If the same file is
                    # encountered through overlapping configured roots, it is skipped.
                    show["episodes"][full_path] = {
                        "season": int(parsed.get("season") or 1),
                        "episode": int(parsed.get("episode") or 1),
                        "episode_end": parsed.get("episode_end"),
                        "title": title,
                        "file_path": full_path,
                        "file_size": file_size,
                        "container": Path(filename).suffix.lstrip(".").upper(),
                    }
                    show["total_size"] += file_size
                    self.scan_progress.update({"scanned_files": total_scanned, "found_shows": len(discovered)})
                    if on_progress and total_scanned % 15 == 0:
                        on_progress(total_scanned, len(discovered), root)

        now = time.time()
        removed_files = 0
        with db._write_lock:
            conn = db.get_connection(self.db_path)
            try:
                # Remove entries for files that no longer exist in folders included
                # in this scan. Files outside those roots remain untouched.
                old_rows = conn.execute("SELECT file_path, item_id FROM library_episodes;").fetchall()
                affected_item_ids: set[int] = set()
                for old in old_rows:
                    old_path = str(old["file_path"] or "")
                    if any(_path_is_within(old_path, scan_root) for scan_root in scanned_roots):
                        affected_item_ids.add(int(old["item_id"]))
                        if old_path not in discovered_paths:
                            conn.execute("DELETE FROM library_episodes WHERE file_path = ?", (old_path,))
                            removed_files += 1

                # Old scanner versions could leave empty/incorrectly grouped cards.
                # Include legacy item records whose folder identity belongs to a
                # scanned root, even when their episode rows have since moved.
                for old_item in conn.execute("SELECT id, folder_path FROM library_items").fetchall():
                    display_path = str(old_item["folder_path"] or "").split("::flat::", 1)[0]
                    if any(_path_is_within(display_path, scan_root) for scan_root in scanned_roots):
                        affected_item_ids.add(int(old_item["id"]))

                for show in discovered.values():
                    episodes = list(show["episodes"].values())
                    conn.execute(
                        """INSERT INTO library_items (
                               category, title, folder_path, total_episodes, downloaded_episodes,
                               total_size, status, last_scanned
                           ) VALUES (?, ?, ?, ?, ?, ?, 'incomplete', ?)
                           ON CONFLICT(folder_path) DO UPDATE SET
                               title = excluded.title, category = excluded.category,
                               total_episodes = excluded.total_episodes,
                               downloaded_episodes = excluded.downloaded_episodes,
                               total_size = excluded.total_size, last_scanned = excluded.last_scanned;""",
                        (show["category"], show["title"], show["folder_path"], len(episodes), len(episodes),
                         show["total_size"], now),
                    )
                    row = conn.execute("SELECT id FROM library_items WHERE folder_path = ?", (show["folder_path"],)).fetchone()
                    if not row:
                        continue
                    item_id = int(row["id"])
                    for episode in episodes:
                        conn.execute(
                            """INSERT INTO library_episodes (
                                   item_id, season, episode, episode_end, title, file_path,
                                   file_size, container, subtitles_json
                               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, '[]')
                               ON CONFLICT(file_path) DO UPDATE SET
                                   item_id = excluded.item_id, season = excluded.season,
                                   episode = excluded.episode, episode_end = excluded.episode_end,
                                   title = excluded.title, file_size = excluded.file_size,
                                   container = excluded.container;""",
                            (item_id, episode["season"], episode["episode"], episode["episode_end"],
                             episode["title"], episode["file_path"], episode["file_size"], episode["container"]),
                        )

                for stale_id in affected_item_ids:
                    conn.execute(
                        "DELETE FROM library_items WHERE id = ? AND NOT EXISTS "
                        "(SELECT 1 FROM library_episodes WHERE item_id = ?)", (stale_id, stale_id)
                    )

                # Keep metadata counts in sync even when files were moved between show folders.
                conn.execute(
                    """UPDATE library_items SET
                           downloaded_episodes = (SELECT COUNT(*) FROM library_episodes e WHERE e.item_id = library_items.id),
                           total_episodes = (SELECT COUNT(*) FROM library_episodes e WHERE e.item_id = library_items.id),
                           total_size = COALESCE((SELECT SUM(file_size) FROM library_episodes e WHERE e.item_id = library_items.id), 0),
                           status = CASE WHEN EXISTS (
                               SELECT 1 FROM library_episodes e WHERE e.item_id = library_items.id
                           ) THEN 'incomplete' ELSE 'complete' END
                       WHERE id IN (SELECT DISTINCT item_id FROM library_episodes);"""
                )
                conn.commit()
            finally:
                conn.close()

        self.scan_progress.update({"scanned_files": total_scanned, "found_shows": len(discovered), "current_dir": "Complete"})
        if on_progress:
            on_progress(total_scanned, len(discovered), "Complete")
        return {"ok": True, "scanned_files": total_scanned, "found_items": len(discovered),
                "removed_files": removed_files, "folders_scanned": len(folder_specs)}
