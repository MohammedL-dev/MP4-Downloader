"""Local, read-only media library scanner and index.

The scanner only reads media files.  It indexes media by show/movie rather than
by the directory containing the first file, so flat download folders and
season-based folders both work correctly.
"""
from __future__ import annotations

import json
import logging
import ntpath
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
P_LEADING_EP = re.compile(r"^\s*(?:EP(?:ISODE)?|E)\s*(?P<ep>\d{1,3})(?:\s*[-–]\s*(?:E)?(?P<ep_end>\d{1,3}))?\b", re.I)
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

    # Common WitAnime output: "E07 - [Witanime.com] RZKHIS4S EP 07 FHD".
    # The filename contains no usable show title; use the containing show folder
    # and retain the leading episode number rather than indexing it as a movie.
    m = P_LEADING_EP.match(stem)
    if m and parent_folder and not _season_folder_name(parent_folder):
        return {
            "title": clean_title(parent_folder.replace("-", " ")),
            "season": folder_season or 1,
            "episode": int(m.group("ep")),
            "episode_end": int(m.group("ep_end")) if m.group("ep_end") else None,
            "ext": ext,
            "is_episode": True,
        }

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


def _identity_key(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").casefold())


def _portable_basename(value: str) -> str:
    raw = str(value or "").rstrip("\\/")
    return ntpath.basename(raw) if "\\" in raw else os.path.basename(raw)


def _portable_dirname(value: str) -> str:
    raw = str(value or "")
    suffix = (ntpath.splitext(raw)[1] if "\\" in raw else os.path.splitext(raw)[1]).lower()
    if suffix in SUPPORTED_EXTENSIONS:
        return ntpath.dirname(raw) if "\\" in raw else os.path.dirname(raw)
    return raw


def _portable_path_key(value: str) -> str:
    raw = str(value or "").strip()
    return ntpath.normcase(ntpath.normpath(raw)) if "\\" in raw else os.path.normcase(os.path.normpath(os.path.abspath(raw)))


def _safe_key_title(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", _normal_title(value)).strip("-")
    return slug[:90] or "media"


def _category_for(category_hint: str, relative_path: str, parsed: Dict[str, Any]) -> str:
    # Only inspect the path *inside* a configured scan root. Looking at the
    # entire absolute path makes every title below a folder named "anime"
    # appear to be anime, including ordinary TV shows.
    parts = [p.casefold() for p in Path(relative_path).parts]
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
    def __init__(self, db_path=None, history_db_path=None):
        self.db_path = db_path
        self.history_db_path = history_db_path
        self.lock = threading.RLock()
        self.scanning = False
        self.scan_error = ""
        self.last_scan_result: Dict[str, Any] = {}
        self.scan_progress = {"scanned_files": 0, "found_shows": 0, "current_dir": "", "total_files": 0}

    def get_items(self, category: Optional[str] = None, search_query: str = "") -> List[Dict[str, Any]]:
        history_shows = db.list_history_shows(self.history_db_path)
        conn = db.get_connection(self.db_path)
        try:
            items = []
            for row in conn.execute("SELECT * FROM library_items;").fetchall():
                item = dict(row)
                self._apply_history_metadata(item, history_shows, conn=conn)
                self._repair_episode_rows(item, conn)
                # Metadata repairs can change the title or category, so apply
                # filters after reconciliation instead of in the original SQL.
                if category and category != "all" and item.get("category") != category:
                    continue
                if search_query and search_query.strip().casefold() not in str(item.get("title") or "").casefold():
                    continue
                hist_rows = self._history_rows_for_item(item)
                counts = conn.execute(
                    "SELECT season, episode, episode_end FROM library_episodes WHERE item_id = ?", (item["id"],)
                ).fetchall()
                on_disk = self._episode_sets(counts, source="disk")
                item["episode_count"] = sum(len(numbers) for numbers in on_disk.values())
                hist = self._episode_sets(hist_rows, source=item.get("history_source") or "")
                item["season_count"] = len(set(on_disk) | set(hist))
                missing = self._compute_missing_episodes(item["id"], conn=conn, history_rows=hist_rows,
                                                          history_source=item.get("history_source") or "")
                item["missing_episodes"] = missing
                item["missing_count"] = sum(len(values) for values in missing.values())
                item["path"] = item["folder_path"].split("::flat::", 1)[0]
                item["last_scanned_at"] = item.get("last_scanned") or 0
                item["added_at"] = item.get("added_at") or item.get("last_scanned") or 0
                items.append(item)
            conn.commit()  # persist canonical titles, repaired episode numbers and history-linked metadata
            items.sort(key=lambda value: str(value.get("title") or "").casefold())
            return items
        finally:
            conn.close()

    @staticmethod
    def _episode_sets(rows, source=""):
        seasons: Dict[int, set[int]] = {}
        for row in rows or []:
            season = 1 if source == "wit" else int(row["season"] or 1)
            first = int(row["episode"] or 1)
            last = int(row["episode_end"] or first)
            seasons.setdefault(season, set()).update(range(first, last + 1))
        return seasons

    @staticmethod
    def _history_category(history_show):
        kind = str((history_show or {}).get("media_type") or "").lower()
        return kind if kind in VALID_CATEGORIES else ""

    def _find_history_match(self, title, display_path, history_shows):
        folder = _portable_basename(display_path)
        folder_key = _identity_key(folder)
        title_key = _identity_key(title)
        target_path = _portable_path_key(display_path) if display_path else ""
        best, best_score = None, 0
        for candidate in history_shows or []:
            score = 0
            aliases = {
                _identity_key(candidate.get("show_id", "")),
                _identity_key(candidate.get("show_title", "")),
            }
            if folder_key and folder_key in aliases:
                score = 100
            elif title_key and title_key in aliases:
                score = 75
            for history_path in candidate.get("paths", []):
                history_dir = _portable_dirname(history_path)
                if target_path and history_dir and _portable_path_key(history_dir) == target_path:
                    score = max(score, 120)
                    break
            if score > best_score:
                best, best_score = candidate, score
        return best if best_score >= 75 else None

    def _apply_history_metadata(self, item, history_shows, conn=None):
        display_path = str(item.get("folder_path") or "").split("::flat::", 1)[0]
        match = self._find_history_match(item.get("title", ""), display_path, history_shows)
        if not match:
            return item
        source = str(match.get("source") or "")
        show_id = str(match.get("show_id") or "")
        canonical_title = str(match.get("show_title") or item.get("title") or "")
        category = self._history_category(match)
        updates = {
            "history_source": source,
            "history_show_id": show_id,
        }
        if canonical_title:
            updates["title"] = canonical_title
        if category and not item.get("category_override"):
            updates["category"] = category
        if match.get("poster_url") and not item.get("poster_url"):
            updates["poster_url"] = match["poster_url"]
        item.update(updates)
        if conn is not None:
            conn.execute(
                "UPDATE library_items SET title=?, category=?, poster_url=CASE WHEN ?!='' THEN ? ELSE poster_url END, "
                "history_source=?, history_show_id=? WHERE id=?",
                (item.get("title") or "", item.get("category") or "", item.get("poster_url") or "",
                 item.get("poster_url") or "", source, show_id, item["id"]),
            )
        return item

    def _repair_episode_rows(self, item, conn):
        rows = conn.execute("SELECT id, file_path, season, episode, episode_end FROM library_episodes WHERE item_id=?",
                            (item["id"],)).fetchall()
        changed = False
        for row in rows:
            path = str(row["file_path"] or "")
            filename = _portable_basename(path)
            parent = _portable_basename(_portable_dirname(path))
            # A season folder is not the title; the parser's caller should pass
            # its parent show directory when resolving a leading episode label.
            if _season_folder_name(parent):
                parent = _portable_basename(_portable_dirname(_portable_dirname(path)))
            parsed = parse_video_filename(filename, parent)
            if not parsed or not parsed.get("is_episode"):
                continue
            season = int(parsed.get("season") or 1)
            episode = int(parsed.get("episode") or 1)
            episode_end = parsed.get("episode_end")
            if (season, episode, episode_end) != (int(row["season"] or 1), int(row["episode"] or 1), row["episode_end"]):
                conn.execute("UPDATE library_episodes SET season=?, episode=?, episode_end=?, title=? WHERE id=?",
                             (season, episode, episode_end, item.get("title") or parsed.get("title") or "", row["id"]))
                changed = True
        if changed:
            conn.commit()

    def _history_rows_for_item(self, item):
        source, show_id = item.get("history_source"), item.get("history_show_id")
        if not source or not show_id:
            return []
        try:
            return db.get_download_history(source, show_id, db_path=self.history_db_path)
        except Exception:
            logger.warning("Could not read episode history for Library item %s", item.get("id"), exc_info=True)
            return []

    def get_item_episodes(self, item_id: int) -> List[Dict[str, Any]]:
        conn = db.get_connection(self.db_path)
        try:
            row = conn.execute("SELECT * FROM library_items WHERE id = ?", (item_id,)).fetchone()
            if not row:
                return []
            item = dict(row)
            self._apply_history_metadata(item, db.list_history_shows(self.history_db_path), conn=conn)
            conn.commit()
            rows = conn.execute(
                "SELECT * FROM library_episodes WHERE item_id = ? ORDER BY season ASC, episode ASC;",
                (item_id,),
            ).fetchall()
            episodes: list[Dict[str, Any]] = []
            present: Dict[int, set[int]] = {}
            disk_rows: Dict[tuple[int, int], Dict[str, Any]] = {}
            for row in rows:
                episode_item = dict(row)
                try:
                    episode_item["subtitles"] = json.loads(episode_item.pop("subtitles_json", "[]") or "[]")
                except (TypeError, ValueError):
                    episode_item["subtitles"] = []
                season = int(episode_item.get("season") or 1)
                first = int(episode_item.get("episode") or 1)
                last = int(episode_item.get("episode_end") or first)
                for number in range(first, last + 1):
                    present.setdefault(season, set()).add(number)
                    disk_rows[(season, number)] = episode_item

            history_rows = self._history_rows_for_item(item)
            history_sets = self._episode_sets(history_rows, source=item.get("history_source") or "")
            seasons = set(present) | set(history_sets)
            for season in sorted(seasons):
                known = present.get(season, set()) | history_sets.get(season, set())
                if not known:
                    continue
                for number in sorted(known):
                    disk = disk_rows.get((season, number))
                    if disk:
                        result = dict(disk)
                        result.update({
                            "season_number": season,
                            "episode_number": number,
                            "file_name": _portable_basename(result.get("file_path") or ""),
                            "is_missing": False,
                            "download_state": "on_disk",
                        })
                    else:
                        state = "downloaded_before" if number in history_sets.get(season, set()) else "not_downloaded"
                        result = {
                            "season_number": season,
                            "episode_number": number,
                            "is_missing": True,
                            "download_state": state,
                            "file_path": "",
                            "file_name": "",
                            "title": "Episode",
                            "subtitles": [],
                        }
                    episodes.append(result)
            episodes.sort(key=lambda e: (e.get("season_number", 1), e.get("episode_number", 1)))
            return episodes
        finally:
            conn.close()

    def get_history_item(self, source: str, show_id: str) -> Optional[Dict[str, Any]]:
        rows = db.get_download_history(source, show_id, db_path=self.history_db_path)
        if not rows:
            return None
        key = db.canonical_show_key(source, show_id)
        shows = db.list_history_shows(self.history_db_path)
        match = next((x for x in shows if x.get("source") == source and
                      db.canonical_show_key(source, x.get("show_id")) == key), None)
        if not match:
            return None

        # Prefer the actual Library record so History and Library always open the
        # same item, including its current disk files and user overrides.
        for item in self.get_items():
            if item.get("history_source") == source and item.get("history_show_id") and                     db.canonical_show_key(source, item.get("history_show_id")) == key:
                return item

        media_type = self._history_category(match) or ("anime" if source == "wit" else "tv")
        title = str(match.get("show_title") or show_id)
        file_paths = [str(x.get("file_path") or "") for x in rows if x.get("file_path")]
        existing_files = [path for path in file_paths if os.path.isfile(path)]
        folder = _portable_dirname(existing_files[0]) if existing_files else (_portable_dirname(file_paths[0]) if file_paths else "")
        disk_count = 0
        for row in rows:
            path = str(row.get("file_path") or "")
            if path and os.path.isfile(path):
                disk_count += int(row.get("episode_end") or row.get("episode") or 1) - int(row.get("episode") or 1) + 1
        season_sets = self._episode_sets(rows, source=source)
        return {
            "id": f"history:{source}:{key}",
            "category": media_type,
            "category_override": "",
            "title": title,
            "folder_path": folder,
            "path": folder,
            "poster_url": match.get("poster_url") or "",
            "history_source": source,
            "history_show_id": match.get("show_id") or show_id,
            "history_only": True,
            "episode_count": disk_count,
            "season_count": len(season_sets),
            "total_episodes": sum(len(nums) for nums in season_sets.values()),
            "downloaded_episodes": disk_count,
            "missing_count": max(0, sum(len(nums) for nums in season_sets.values()) - disk_count),
            "last_scanned": 0,
            "last_scanned_at": 0,
            "added_at": min((float(x.get("downloaded_at") or 0) for x in rows), default=0),
        }

    def get_history_item_episodes(self, source: str, show_id: str) -> List[Dict[str, Any]]:
        item = self.get_history_item(source, show_id)
        if not item:
            return []
        if not item.get("history_only"):
            return self.get_item_episodes(item["id"])

        rows = db.get_download_history(source, show_id, db_path=self.history_db_path)
        by_episode: Dict[tuple[int, int], Dict[str, Any]] = {}
        history_sets = self._episode_sets(rows, source=source)
        for row in rows:
            season = 1 if source == "wit" else int(row.get("season") or 1)
            first, last = int(row.get("episode") or 1), int(row.get("episode_end") or row.get("episode") or 1)
            path = str(row.get("file_path") or "")
            on_disk = bool(path and os.path.isfile(path))
            for number in range(first, last + 1):
                by_episode[(season, number)] = {
                    "season_number": season,
                    "episode_number": number,
                    "is_missing": not on_disk,
                    "download_state": "on_disk" if on_disk else "downloaded_before",
                    "file_path": path if on_disk else "",
                    "file_name": _portable_basename(path) if on_disk else "",
                    "title": "Episode",
                    "subtitles": [],
                }
        result = []
        for season, numbers in sorted(history_sets.items()):
            if not numbers:
                continue
            for number in range(1, max(numbers) + 1):
                result.append(by_episode.get((season, number), {
                    "season_number": season,
                    "episode_number": number,
                    "is_missing": True,
                    "download_state": "not_downloaded",
                    "file_path": "",
                    "file_name": "",
                    "title": "Episode",
                    "subtitles": [],
                }))
        result.sort(key=lambda e: (e["season_number"], e["episode_number"]))
        return result

    def set_poster(self, item_id, poster_url: str) -> bool:
        with db._write_lock:
            conn = db.get_connection(self.db_path)
            try:
                cur = conn.execute("UPDATE library_items SET poster_url=? WHERE id=?", (poster_url, item_id))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    def set_category(self, item_id, category: str) -> bool:
        category = str(category or "").lower()
        if category not in VALID_CATEGORIES:
            return False
        with db._write_lock:
            conn = db.get_connection(self.db_path)
            try:
                cur = conn.execute("UPDATE library_items SET category=?, category_override=? WHERE id=?",
                                   (category, category, item_id))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    def _compute_missing_episodes(self, item_id: int, conn=None, history_rows=None,
                                  history_source: str = "") -> Dict[str, List[int]]:
        owned = conn is None
        connection = conn or db.get_connection(self.db_path)
        try:
            rows = connection.execute(
                "SELECT season, episode, episode_end FROM library_episodes WHERE item_id = ? ORDER BY season, episode;",
                (item_id,),
            ).fetchall()
            disk = self._episode_sets(rows, source="disk")
            history = self._episode_sets(history_rows or [], source=history_source)
            missing = {}
            for season in sorted(set(disk) | set(history)):
                known = disk.get(season, set()) | history.get(season, set())
                gaps = sorted(set(range(1, max(known) + 1)) - disk.get(season, set())) if known else []
                if gaps:
                    missing[f"Season {season}"] = gaps
            return missing
        finally:
            if owned:
                connection.close()

    @staticmethod
    def _normalise_folder_specs(folder_paths: Iterable[Any], default_category: str) -> list[dict[str, str]]:
        merged: Dict[str, dict[str, str]] = {}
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
            category = str(category or "auto").lower()
            if marker not in merged:
                merged[marker] = {"path": path, "category": category}
            elif merged[marker]["category"] != category:
                # A single physical folder configured as both Anime and TV is
                # ambiguous: let per-show History/category metadata decide.
                merged[marker]["category"] = "auto"
        return list(merged.values())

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
        history_shows = db.list_history_shows(self.history_db_path)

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
                    relative_path = os.path.relpath(full_path, str(scan_root))
                    cat = _category_for(category_hint, relative_path, parsed)
                    history_match = self._find_history_match(title, display_path, history_shows)
                    poster_url = str(history_match.get("poster_url") or "") if history_match else ""
                    history_source = str(history_match.get("source") or "") if history_match else ""
                    history_show_id = str(history_match.get("show_id") or "") if history_match else ""
                    if history_match:
                        title = clean_title(history_match.get("show_title") or title)
                        history_category = self._history_category(history_match)
                        if history_category:
                            cat = history_category
                    key = f"{cat}:{identity.casefold()}:{_normal_title(title)}"
                    show = discovered.setdefault(key, {
                        "category": cat, "title": title, "folder_path": identity,
                        "display_path": display_path, "episodes": {}, "total_size": 0,
                        "poster_url": poster_url, "history_source": history_source,
                        "history_show_id": history_show_id,
                    })
                    if poster_url and not show.get("poster_url"):
                        show["poster_url"] = poster_url
                    if history_source and not show.get("history_source"):
                        show["history_source"] = history_source
                        show["history_show_id"] = history_show_id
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
                               category, title, folder_path, poster_url, total_episodes, downloaded_episodes,
                               total_size, status, last_scanned, added_at, history_source, history_show_id
                           ) VALUES (?, ?, ?, ?, ?, ?, ?, 'incomplete', ?, ?, ?, ?)
                           ON CONFLICT(folder_path) DO UPDATE SET
                               title = excluded.title,
                               category = CASE WHEN COALESCE(library_items.category_override, '') != ''
                                               THEN library_items.category_override ELSE excluded.category END,
                               poster_url = CASE WHEN excluded.poster_url != '' THEN excluded.poster_url
                                                 ELSE library_items.poster_url END,
                               total_episodes = excluded.total_episodes,
                               downloaded_episodes = excluded.downloaded_episodes,
                               total_size = excluded.total_size, last_scanned = excluded.last_scanned,
                               history_source = CASE WHEN excluded.history_source != '' THEN excluded.history_source
                                                     ELSE library_items.history_source END,
                               history_show_id = CASE WHEN excluded.history_show_id != '' THEN excluded.history_show_id
                                                      ELSE library_items.history_show_id END;""",
                        (show["category"], show["title"], show["folder_path"], show.get("poster_url", ""),
                         len(episodes), len(episodes), show["total_size"], now, now,
                         show.get("history_source", ""), show.get("history_show_id", "")),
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
