"""Local, read-only media library scanner and index.

The scanner only reads media files.  It indexes media by show/movie rather than
by the directory containing the first file, so flat download folders and
season-based folders both work correctly.
"""
from __future__ import annotations

import json
import html
import logging
import os
import re
import threading
import unicodedata
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from datetime import date
from typing import Any, Callable, Dict, Iterable, List, Optional

import db
import ratings

logger = logging.getLogger("library_manager")

SUPPORTED_EXTENSIONS = {".mkv", ".mp4", ".avi", ".webm", ".ts", ".m4v", ".mov", ".mpg", ".mpeg"}
VALID_CATEGORIES = {"anime", "tv", "movie"}
SEASON_DIR = re.compile(r"^(?:season|series|s)[ ._-]*\d{1,2}$", re.I)

P_SEASON_EP = re.compile(
    r"^(?P<title>.+?)[._ -]+[Ss](?P<season>\d{1,2})[._ -]*[Ee](?P<ep>\d{1,4})(?:-[Ee]?(?P<ep_end>\d{1,4}))?",
    re.I,
)
P_SEASON_X_EP = re.compile(
    r"^(?P<title>.+?)[._ -]+(?P<season>\d{1,2})[xX](?P<ep>\d{1,4})(?:-[Ee]?(?P<ep_end>\d{1,4}))?",
    re.I,
)
P_SEASON_WORD = re.compile(
    r"^(?P<title>.+?)[._ -]+Season[._ -]*(?P<season>\d{1,2})[._ -]+Episode[._ -]*(?P<ep>\d{1,4})",
    re.I,
)
P_ANIME_EP = re.compile(
    r"^(?:\[(?P<group>[^\]]+)\][._ -]*)?(?P<title>.+?)[._ -]+(?:-\s*)?(?:[Ee]p?(?:isode)?[._ -]*)?(?P<ep>\d{1,4})(?:\s*\[|\s*\(|\.|\s*$)",
    re.I,
)
P_PREFIX_EP_ONLY = re.compile(
    r"^(?:[Ee](?:p|pisode)?)[._ -]*(?P<ep>\d{1,4})(?:[._ -]*-[._ -]*(?:[Ee](?:p)?[._ -]*)?(?P<ep_end>\d{1,4}))?(?:[._ -]+.*)?$",
    re.I,
)
P_NO_TITLE_SEASON_EP = re.compile(
    r"^(?:[Ss](?P<season>\d{1,2})[._ -]*[Ee](?P<ep>\d{1,4})|(?P<season_x>\d{1,2})[xX](?P<ep_x>\d{1,4}))(?:[._ -]+.*)?$",
    re.I,
)
P_EP_ONLY = re.compile(
    r"^(?:[Ee]p?(?:isode)?[._ -]*)?(?P<ep>\d{1,4})(?:-[Ee]?(?P<ep_end>\d{1,4}))?[._ -]*(?P<rest>.*)$",
    re.I,
)

_GENERIC_FOLDERS = {
    "anime", "animes", "witanime", "tv", "tvs", "series", "shows", "movies", "movie",
    "films", "film", "downloads", "download", "media", "library", "videos", "video",
    "episodes", "episode", "subs", "subtitles", "subtitle", "extras", "extra", "sample",
    "samples", "specials", "special", "disc 1", "disc 2", "cd1", "cd2", "1080p", "720p",
    "480p", "2160p", "4k", "fhd", "hd", "uhd", "bluray", "web-dl", "webrip",
}


def clean_title(raw: str) -> str:
    value = str(raw or "").strip()
    value = re.sub(r"^\[[^\]]+\]\s*", "", value)
    value = re.sub(r"\s*\[[^\]]+\]\s*$", "", value)
    value = re.sub(r"[._]+", " ", value).strip()
    value = re.sub(
        r"\b(2160p|1080p|720p|480p|4k|bluray|web-dl|webrip|hdtv|x264|x265|hevc|av1)\b.*$",
        "",
        value,
        flags=re.I,
    ).strip()
    return value.strip(" -._")


def _clean_folder_title(value: str) -> str:
    value = re.sub(r"^\[[^\]]+\]\s*", "", str(value or "").strip())
    value = re.sub(r"\s*\[[^\]]+\]\s*$", "", value)
    value = re.sub(r"\s*\((?:19|20)\d{2}\)\s*$", "", value)
    return clean_title(value)


def _season_folder_name(value: str) -> bool:
    return bool(SEASON_DIR.match(str(value or "").strip()))


def _generic_folder_name(value: str) -> bool:
    name = re.sub(r"\s+", " ", str(value or "").strip().casefold())
    return _season_folder_name(name) or name in _GENERIC_FOLDERS or bool(
        re.fullmatch(r"(?:disc|disk|cd)[ ._-]*\d+", name)
    )


def parse_video_filename(filename: str, parent_folder: str = "") -> Optional[Dict[str, Any]]:
    """Parse standard TV, anime-release and episode-only filenames.

    Episode-only releases such as ``E07 - [site] ...`` intentionally return
    an empty title. The scanner must take the title from its containing show
    folder (or leave it unindexed when the file is in a flat shared folder),
    rather than inventing a show from the release-site filename.
    """
    stem, ext = os.path.splitext(filename)
    if ext.lower() not in SUPPORTED_EXTENSIONS:
        return None

    folder_match = re.search(r"\b(?:Season|Series|S)[._ -]*(\d{1,2})\b", parent_folder, re.I)
    folder_season = int(folder_match.group(1)) if folder_match else None

    no_title_match = P_NO_TITLE_SEASON_EP.match(stem)
    if no_title_match:
        season = int(no_title_match.group("season") or no_title_match.group("season_x") or folder_season or 1)
        episode = int(no_title_match.group("ep") or no_title_match.group("ep_x"))
        return {"title": "", "season": season, "episode": episode, "episode_end": None,
                "ext": ext, "is_episode": True}

    for pattern in (P_SEASON_EP, P_SEASON_X_EP, P_SEASON_WORD):
        match = pattern.match(stem)
        if match:
            title = clean_title(match.group("title"))
            if title:
                return {
                    "title": title, "season": int(match.group("season")),
                    "episode": int(match.group("ep")),
                    "episode_end": int(match.group("ep_end")) if match.groupdict().get("ep_end") else None,
                    "ext": ext, "is_episode": True,
                }

    # Explicit E07 / EP07 / Episode 07 prefixes are episode numbers even when
    # the rest of the filename is a release-group or site label.
    match = P_PREFIX_EP_ONLY.match(stem)
    if match:
        return {
            "title": "", "season": folder_season or 1, "episode": int(match.group("ep")),
            "episode_end": int(match.group("ep_end")) if match.groupdict().get("ep_end") else None,
            "ext": ext, "is_episode": True,
        }

    # A bare number is meaningful only inside a clearly named season folder.
    match = P_EP_ONLY.match(stem)
    rest = (match.group("rest") or "").strip() if match else ""
    has_show_context = folder_season is not None or (parent_folder and not _generic_folder_name(parent_folder))
    if match and has_show_context:
        # In a known show/season folder, a leading episode number remains an
        # episode even when release-group, codec, or quality text follows it.
        if not rest or re.fullmatch(r"(?:[- ._]*\[[^\]]+\]|[- ._]*(?:1080p|720p|480p|2160p|4k|fhd|hd|x26[45]|hevc|web[- .]?dl|webrip))*", rest, re.I):
            return {
                "title": "", "season": folder_season or 1, "episode": int(match.group("ep")),
                "episode_end": int(match.group("ep_end")) if match.group("ep_end") else None,
                "ext": ext, "is_episode": True,
            }

    # Anime-style filenames such as ``[Group] Solo Leveling - 08 [1080p]``.
    match = P_ANIME_EP.match(stem)
    if match:
        title = clean_title(match.group("title"))
        episode = int(match.group("ep"))
        if title and 0 < episode <= 9999:
            return {"title": title, "season": folder_season or 1, "episode": episode,
                    "episode_end": None, "ext": ext, "is_episode": True}

    return {"title": clean_title(stem), "season": folder_season or 1, "episode": 1,
            "episode_end": None, "ext": ext, "is_episode": False}


def _title_similarity(left: str, right: str) -> float:
    a = re.sub(r"[^a-z0-9]+", "", str(left or "").casefold())
    b = re.sub(r"[^a-z0-9]+", "", str(right or "").casefold())
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if len(a) >= 4 and b.startswith(a) or len(b) >= 4 and a.startswith(b):
        return 0.93
    from difflib import SequenceMatcher
    return SequenceMatcher(None, a, b).ratio()


def _show_folder_for(scan_root: Path, file_parent: Path) -> Optional[Path]:
    """Find the nearest meaningful show directory, ignoring category/season/quality folders."""
    root = scan_root.resolve()
    current = file_parent.resolve()
    while current != root and _path_is_within(str(current), str(root)):
        candidate_title = _clean_folder_title(current.name)
        if candidate_title and not _generic_folder_name(candidate_title):
            return current
        current = current.parent
    root_title = _clean_folder_title(root.name)
    if current == root and root_title and not _generic_folder_name(root_title):
        return root
    return None


def _category_for(category_hint: str, parsed: Dict[str, Any]) -> str:
    """Choose a conservative starting category; the user can explicitly mark anime."""
    if not parsed.get("is_episode"):
        return "movie"
    hint = str(category_hint or "auto").lower()
    if hint in VALID_CATEGORIES:
        return hint
    return "tv"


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


def _folder_identity(scan_root: Path, file_parent: Path, title: str,
                     show_folder: Optional[Path] = None) -> tuple[str, str]:
    """Return (unique DB identity, display folder) for show folders and flat downloads."""
    if show_folder is not None:
        path = str(show_folder.resolve())
        return path, path
    root_text = str(scan_root.resolve())
    return f"{root_text}::flat::{_safe_key_title(title)}", root_text


class LibraryManager:
    def __init__(self, db_path=None, history_db_path=None):
        self.db_path = db_path
        self.history_db_path = history_db_path
        # Initialize/repair the exact database paths this manager will query.
        db.init_db(self.db_path)
        db.init_history_db(self.history_db_path)
        self.lock = threading.RLock()
        self.scanning = False
        self.scan_error = ""
        self.last_scan_result: Dict[str, Any] = {}
        self.scan_progress = {"scanned_files": 0, "found_shows": 0, "current_dir": "", "total_files": 0}

    def _history_groups(self) -> list[dict[str, Any]]:
        """Collect completed episode records, including records whose files were removed."""
        grouped: Dict[tuple[str, str], dict[str, Any]] = {}
        try:
            rows = db.get_all_download_history(2000, self.history_db_path)
        except Exception:
            logger.debug("Could not read download history while building the Library", exc_info=True)
            return []
        for row in rows:
            source = str(row.get("source") or "")
            show_id = str(row.get("show_id") or "")
            key = str(row.get("show_key") or db.canonical_show_key(source, show_id))
            if not source or not key:
                continue
            group = grouped.setdefault((source, key), {
                "source": source, "show_key": key, "show_id": show_id,
                "title": str(row.get("show_title") or show_id), "poster_url": "",
                "media_type": str(row.get("media_type") or ("anime" if source == "wit" else "tv")),
                "episode_by_season": {}, "added_at": float(row.get("downloaded_at") or 0),
                "last_downloaded_at": float(row.get("downloaded_at") or 0), "rows": [],
            })
            group["rows"].append(row)
            when = float(row.get("downloaded_at") or 0)
            if when and (not group["added_at"] or when < group["added_at"]):
                group["added_at"] = when
            group["last_downloaded_at"] = max(group["last_downloaded_at"], when)
            if row.get("show_title") and len(str(row["show_title"])) > len(group["title"]):
                group["title"] = str(row["show_title"])
            if row.get("poster_url"):
                group["poster_url"] = str(row["poster_url"])
            if row.get("media_type"):
                group["media_type"] = str(row["media_type"])
            if row.get("show_id"):
                group["show_id"] = str(row["show_id"])
            season = 1 if source == "wit" else int(row.get("season") or 1)
            first = int(row.get("episode") or 1)
            last = int(row.get("episode_end") or first)
            group["episode_by_season"].setdefault(season, set()).update(range(first, last + 1))
        return list(grouped.values())

    def _history_match(self, title: str, groups=None) -> Optional[dict[str, Any]]:
        candidates = groups if groups is not None else self._history_groups()
        best, best_score = None, 0.0
        for group in candidates:
            score = max(_title_similarity(title, group.get("title", "")),
                        _title_similarity(title, group.get("show_id", "")))
            if score > best_score or (score == best_score and best and
                                      sum(map(len, group["episode_by_season"].values())) >
                                      sum(map(len, best["episode_by_season"].values()))):
                best, best_score = group, score
        return best if best_score >= 0.99 else None

    def _history_for_item(self, item: dict[str, Any], groups=None) -> Optional[dict[str, Any]]:
        candidates = groups if groups is not None else self._history_groups()
        source, show_id = str(item.get("history_source") or ""), str(item.get("history_show_id") or "")
        if source and show_id:
            target = db.canonical_show_key(source, show_id)
            for group in candidates:
                if group["source"] == source and group["show_key"] == target:
                    return group
        return self._history_match(str(item.get("title") or ""), candidates)

    def _apply_history(self, item: dict[str, Any], groups=None) -> Optional[dict[str, Any]]:
        group = self._history_for_item(item, groups)
        item["last_scanned_at"] = float(item.get("last_scanned") or 0)
        item["added_at"] = float(item.get("added_at") or 0)
        if not group:
            return None
        item["history_source"] = group["source"]
        item["history_show_id"] = group["show_id"]
        item["added_at"] = item["added_at"] or group["added_at"] or group["last_downloaded_at"]
        if not item.get("poster_url") and group.get("poster_url"):
            item["poster_url"] = group["poster_url"]
        media_type = str(group.get("media_type") or "").lower()
        category = "anime" if media_type == "anime" or group["source"] == "wit" else ("movie" if media_type == "movie" else "tv")
        if not item.get("category_override"):
            item["category"] = category
        return group

    def get_history_item(self, source: str, show_id: str) -> Optional[dict[str, Any]]:
        """Return a History-backed title even when no video file remains on disk."""
        target = db.canonical_show_key(source, show_id)
        group = next((g for g in self._history_groups() if g["source"] == str(source) and g["show_key"] == target), None)
        if not group:
            return None
        episode_count = sum(len(values) for values in group["episode_by_season"].values())
        season_count = len(group["episode_by_season"]) or 1
        category = "anime" if source == "wit" or group["media_type"] == "anime" else ("movie" if group["media_type"] == "movie" else "tv")
        return {
            "id": f"history:{source}:{group['show_id']}", "title": group["title"], "category": category,
            "media_type": group["media_type"], "poster_url": group["poster_url"], "path": "", "folder_path": "",
            "episode_count": episode_count, "season_count": season_count, "downloaded_episodes": 0,
            "total_episodes": episode_count, "missing_count": episode_count, "missing_episodes": {},
            "added_at": group["added_at"], "last_scanned_at": group["last_downloaded_at"],
            "history_source": source, "history_show_id": group["show_id"], "history_only": True,
        }

    def get_history_item_episodes(self, source: str, show_id: str) -> list[dict[str, Any]]:
        target = db.canonical_show_key(source, show_id)
        group = next((g for g in self._history_groups() if g["source"] == str(source) and g["show_key"] == target), None)
        if not group:
            return []
        episodes = []
        for season, numbers in sorted(group["episode_by_season"].items()):
            for number in sorted(numbers):
                episodes.append({"season_number": season, "episode_number": number, "is_missing": True,
                                 "is_future": False, "download_state": "downloaded_before", "file_path": "",
                                 "file_name": "", "episode_title": "", "rating": None, "season_rating": None})
        return episodes

    @staticmethod
    def _anime_franchise_season_count(item: Dict[str, Any]) -> int:
        try:
            relations = json.loads(item.get("anime_relations_json") or "[]") if isinstance(item.get("anime_relations_json"), str) else (item.get("anime_relations") or [])
        except (TypeError, ValueError):
            relations = []
        return len({int(x.get("season_number")) for x in relations
                    if isinstance(x, dict) and int(x.get("season_number") or 0) > 0})

    def get_items(self, category: Optional[str] = None, search_query: str = "") -> List[Dict[str, Any]]:
        db.init_db(self.db_path)
        conn = db.get_connection(self.db_path)
        try:
            # Hide legacy sample rows without deleting existing database records.
            sql = "SELECT * FROM library_items WHERE COALESCE(is_demo,0)=0"
            params: list[Any] = []
            if category and category != "all":
                sql += " AND category = ?"
                params.append(category)
            if search_query:
                sql += " AND title LIKE ?"
                params.append(f"%{search_query.strip()}%")
            sql += " ORDER BY title COLLATE NOCASE ASC;"
            history_groups = self._history_groups()
            items = []
            for row in conn.execute(sql, params).fetchall():
                item = dict(row)
                counts = conn.execute(
                    "SELECT (SELECT COUNT(DISTINCT season || ':' || episode) FROM library_episodes WHERE item_id=?), "
                    "(SELECT COUNT(DISTINCT season) FROM ("
                    " SELECT season FROM library_episodes WHERE item_id=? UNION "
                    " SELECT season FROM library_episode_metadata WHERE item_id=?))",
                    (item["id"], item["id"], item["id"]),
                ).fetchone()
                item["episode_count"] = int(counts[0] or 0)
                item["season_count"] = int(counts[1] or 0)
                if str(item.get("category") or "").lower() == "anime":
                    item["season_count"] = max(item["season_count"], self._anime_franchise_season_count(item))
                history = self._apply_history(item, history_groups)
                missing = self._compute_missing_episodes(item["id"], conn=conn, history=history)
                item["missing_episodes"] = missing
                item["missing_count"] = sum(len(values) for values in missing.values())
                item["path"] = item["folder_path"].split("::flat::", 1)[0]
                items.append(item)
            return items
        finally:
            conn.close()

    def get_item_episodes(self, item_id: int) -> List[Dict[str, Any]]:
        db.init_db(self.db_path)
        conn = db.get_connection(self.db_path)
        try:
            rows = conn.execute(
                "SELECT * FROM library_episodes WHERE item_id = ? ORDER BY season ASC, episode ASC;",
                (item_id,),
            ).fetchall()
            metadata_rows = conn.execute(
                "SELECT season, episode, title, air_date, rating, season_rating, rating_scale, source FROM library_episode_metadata "
                "WHERE item_id = ? ORDER BY season, episode;", (item_id,)
            ).fetchall()
            item_row = conn.execute("SELECT * FROM library_items WHERE id = ?", (item_id,)).fetchone()
            item = dict(item_row) if item_row else {"id": item_id}
            history = self._history_for_item(item)
            today = date.today()
            metadata = {}
            aliases = [item.get("title"), item.get("metadata_title"), item.get("original_title"), item.get("tmdb_title")]
            for row in metadata_rows:
                clean_title = self._clean_provider_episode_title(row["title"], aliases)
                if clean_title != str(row["title"] or ""):
                    # Repair legacy cached titles in place, so stale DB values do not
                    # reappear on the next app launch or metadata-cache hit.
                    conn.execute(
                        "UPDATE library_episode_metadata SET title=? WHERE item_id=? AND season=? AND episode=?",
                        (clean_title, int(item_id), int(row["season"]), int(row["episode"])),
                    )
                air_date = str(row["air_date"] or "")
                try:
                    is_future = bool(air_date and date.fromisoformat(air_date) > today)
                except ValueError:
                    is_future = False
                metadata[(int(row["season"] or 1), int(row["episode"]))] = {
                    "episode_title": str(row["title"] or ""), "air_date": air_date,
                    "is_future": is_future, "rating": row["rating"], "season_rating": row["season_rating"],
                    "rating_scale": row["rating_scale"] or 10, "metadata_source": row["source"] or "",
                }
            files: Dict[tuple[int, int], Dict[str, Any]] = {}
            numbers_by_season: Dict[int, set[int]] = {}
            for row in rows:
                item_file = dict(row)
                try:
                    item_file["subtitles"] = json.loads(item_file.pop("subtitles_json", "[]") or "[]")
                except (TypeError, ValueError):
                    item_file["subtitles"] = []
                season = int(item_file.get("season") or 1)
                episode = int(item_file.get("episode") or 1)
                end = int(item_file.get("episode_end") or episode)
                numbers_by_season.setdefault(season, set()).update(range(episode, end + 1))
                for number in range(episode, end + 1):
                    files[(season, number)] = item_file
            for season, episode in metadata:
                numbers_by_season.setdefault(season, set()).add(episode)

            # Anime franchise tabs must show the complete season catalogue even
            # when the user has no files and the provider returned only partial
            # episode metadata. AniList supplies the authoritative episode count;
            # Tenrai supplies episode titles. Unknown titles stay blank so the UI
            # never invents a generic 'Episode N' title for an uninstalled season.
            if str(item.get("category") or "").lower() == "anime":
                try:
                    relations = json.loads(item.get("anime_relations_json") or "[]")
                except (TypeError, ValueError):
                    relations = []
                for relation in relations if isinstance(relations, list) else []:
                    if not isinstance(relation, dict) or relation.get("kind") == "movie":
                        continue
                    try:
                        season = int(relation.get("season_number") or 0)
                        expected = int(relation.get("episodes") or 0)
                    except (TypeError, ValueError):
                        continue
                    if season > 0 and expected > 0:
                        numbers_by_season.setdefault(season, set()).update(range(1, expected + 1))

            history_keys = history.get("episode_by_season", {}) if history else {}
            # Each Witanime anime page is its own catalogue entry. Keep its
            # episode timeline local to that entry; franchise seasons are shown
            # separately from AniList relations rather than merged by numbering.
            if str(item.get("history_source") or "") == "wit":
                target_season = max(1, int(item.get("anime_tmdb_season") or 1))
                if target_season != 1 and 1 in history_keys:
                    history_keys = {int(k): set(v) for k, v in history_keys.items() if int(k) != 1}
                    history_keys.setdefault(target_season, set()).update(
                        history.get("episode_by_season", {}).get(1, set())
                    )
            for season, numbers in history_keys.items():
                numbers_by_season.setdefault(int(season), set()).update(numbers)

            episodes: list[Dict[str, Any]] = []
            for season in sorted(numbers_by_season):
                for number in range(1, max(numbers_by_season[season]) + 1):
                    local = files.get((season, number))
                    episode_meta = metadata.get((season, number), {})
                    was_downloaded = bool(number in history_keys.get(season, set()))
                    if local:
                        file_name = Path(local.get("file_path") or "").name
                        episodes.append({
                            **local, "season_number": season, "episode_number": number,
                            "file_name": file_name,
                            "episode_title": episode_meta.get("episode_title", ""),
                            "air_date": episode_meta.get("air_date", ""),
                            "is_future": bool(episode_meta.get("is_future", False)),
                            "is_missing": False, "download_state": "on_disk",
                            "rating": episode_meta.get("rating"), "season_rating": episode_meta.get("season_rating"),
                            "rating_scale": episode_meta.get("rating_scale", 10), "metadata_source": episode_meta.get("metadata_source", ""),
                        })
                    else:
                        episodes.append({
                            "season_number": season, "episode_number": number, "is_missing": True,
                            "file_path": "", "file_name": "", "id": None,
                            "title": episode_meta.get("episode_title") or "",
                            "episode_title": episode_meta.get("episode_title") or "",
                            "air_date": episode_meta.get("air_date", ""),
                            "is_future": bool(episode_meta.get("is_future", False)), "subtitles": [],
                            "download_state": "downloaded_before" if was_downloaded else "not_downloaded",
                            "rating": episode_meta.get("rating"), "season_rating": episode_meta.get("season_rating"),
                            "rating_scale": episode_meta.get("rating_scale", 10), "metadata_source": episode_meta.get("metadata_source", ""),
                        })
            conn.commit()  # persist any one-time cleanup of legacy cached episode titles
            return episodes
        finally:
            conn.close()

    def get_item(self, item_id: int) -> Optional[Dict[str, Any]]:
        conn = db.get_connection(self.db_path)
        try:
            row = conn.execute("SELECT * FROM library_items WHERE id = ?", (int(item_id),)).fetchone()
            if not row:
                return None
            item = dict(row)
            try:
                item["anime_relations"] = json.loads(item.get("anime_relations_json") or "[]")
            except (TypeError, ValueError):
                item["anime_relations"] = []
            counts = conn.execute(
                "SELECT (SELECT COUNT(DISTINCT season || ':' || episode) FROM library_episodes WHERE item_id=?), "
                "(SELECT COUNT(DISTINCT season) FROM ("
                " SELECT season FROM library_episodes WHERE item_id=? UNION "
                " SELECT season FROM library_episode_metadata WHERE item_id=?))",
                (int(item_id), int(item_id), int(item_id)),
            ).fetchone()
            item["episode_count"] = int(counts[0] or 0)
            item["season_count"] = int(counts[1] or 0)
            if str(item.get("category") or "").lower() == "anime":
                item["season_count"] = max(item["season_count"], self._anime_franchise_season_count(item))
            history = self._apply_history(item)
            missing = self._compute_missing_episodes(int(item_id), conn=conn, history=history)
            item["missing_episodes"] = missing
            item["missing_count"] = sum(len(values) for values in missing.values())
            item["path"] = str(item.get("folder_path") or "").split("::flat::", 1)[0]
            return item
        finally:
            conn.close()

    def set_category(self, item_id: int, category: str) -> Dict[str, Any]:
        """Persist a deliberate category choice; 'auto' restores automatic classification."""
        value = str(category or "auto").strip().lower()
        if value not in VALID_CATEGORIES | {"auto"}:
            return {"ok": False, "error": "Choose Anime, TV, Movies, or Automatic."}
        conn = db.get_connection(self.db_path)
        try:
            row = conn.execute("SELECT id FROM library_items WHERE id = ?", (int(item_id),)).fetchone()
            if not row:
                return {"ok": False, "error": "This Library title no longer exists."}
            conn.execute(
                "UPDATE library_items SET category = ?, category_override = ?, metadata_checked_at = 0 WHERE id = ?",
                ("tv" if value == "auto" else value, "" if value == "auto" else value, int(item_id)),
            )
            conn.commit()
        finally:
            conn.close()
        if value == "auto":
            result = self.enrich_metadata(int(item_id), include_episode_titles=False, force=True)
            return {"ok": True, "item": result.get("item") or self.get_item(item_id),
                    "warning": result.get("warning", "")}
        return {"ok": True, "item": self.get_item(item_id)}

    def enrich_metadata(self, item_id: int, include_episode_titles: bool = False,
                        force: bool = False) -> Dict[str, Any]:
        """Resolve a title against TMDB and optionally cache names for its local seasons.

        TMDB failures never break the local Library. The scan and file index remain
        authoritative; metadata is supplemental and is safe to retry later.
        """
        import library_metadata

        now = time.time()
        db.init_db(self.db_path)
        conn = db.get_connection(self.db_path)
        try:
            row = conn.execute("SELECT * FROM library_items WHERE id = ?", (int(item_id),)).fetchone()
            if not row:
                return {"ok": False, "error": "This Library title no longer exists."}
            current = dict(row)
            if int(current.get("is_demo") or 0):
                return {"ok": True, "item": self.get_item(item_id), "metadata_updated": False,
                        "episode_titles_updated": False}
            if str(current.get("history_source") or "") == "wit":
                conn.commit()
                wit_result = self.enrich_witanime_metadata(int(item_id), force=force)
                return {"ok": True, "item": self.get_item(item_id),
                        "metadata_updated": bool(wit_result.get("metadata_updated")),
                        "episode_titles_updated": bool(wit_result.get("episode_titles_updated")),
                        "warning": wit_result.get("warning", "")}
            if str(current.get("category") or "").lower() == "movie":
                return {"ok": True, "item": self.get_item(item_id), "metadata_updated": False,
                        "episode_titles_updated": False}
            if str(current.get("category") or "").lower() == "anime":
                return self.enrich_anime_metadata(int(item_id), force=force)
            updated = False
            tmdb_id = int(current.get("tmdb_id") or 0)
            checked = float(current.get("metadata_checked_at") or 0)
            local_title = str(current.get("title") or "").strip()
            metadata_title = str(current.get("metadata_title") or "").strip()
            title_changed = bool(metadata_title and _normal_title(metadata_title) != _normal_title(local_title))
            should_resolve = force or title_changed or (not tmdb_id and now - checked > 7 * 86400) or (tmdb_id and now - checked > 30 * 86400)
            if should_resolve:
                # A renamed/repaired Library title must never continue displaying
                # the former show's poster or episode names while lookup runs.
                if title_changed:
                    conn.execute("DELETE FROM library_episode_metadata WHERE item_id = ?", (item_id,))
                    conn.execute(
                        "UPDATE library_items SET tmdb_id = 0, poster_url = '', year = 0, rating = NULL, metadata_source = '', "
                        "episode_metadata_checked_at = 0, category = CASE WHEN COALESCE(category_override, '') = '' THEN 'tv' ELSE category END "
                        "WHERE id = ?", (item_id,)
                    )
                    tmdb_id = 0
                    conn.commit()
                try:
                    resolved = library_metadata.resolve_tv_show(local_title)
                except library_metadata.LibraryMetadataError as exc:
                    # No configured API key is not cached: a later key setup should
                    # make metadata available immediately. Witanime's own episode
                    # list and rating remain usable even when TMDB is unavailable.
                    if exc.code != "no_credentials":
                        conn.execute("UPDATE library_items SET metadata_checked_at = ?, metadata_title = ? WHERE id = ?",
                                     (now, local_title, item_id))
                        conn.commit()
                    if include_episode_titles and str(current.get("history_source") or "") == "wit":
                        conn.commit()
                        wit_result = self.enrich_witanime_metadata(int(item_id), force=force)
                        return {"ok": True, "item": self.get_item(item_id), "metadata_updated": bool(wit_result.get("metadata_updated")),
                                "episode_titles_updated": bool(wit_result.get("episode_titles_updated")),
                                "warning": wit_result.get("warning") or str(exc), "code": exc.code}
                    return {"ok": True, "item": self.get_item(item_id), "metadata_updated": False,
                            "warning": str(exc), "code": exc.code}
                if resolved:
                    resolved_id = int(resolved["tmdb_id"])
                    if tmdb_id and resolved_id != tmdb_id:
                        conn.execute("DELETE FROM library_episode_metadata WHERE item_id = ?", (item_id,))
                        conn.execute("UPDATE library_items SET episode_metadata_checked_at = 0 WHERE id = ?", (item_id,))
                    if not current.get("category_override"):
                        conn.execute("UPDATE library_items SET category = ? WHERE id = ?",
                                     (resolved["category"], item_id))
                    conn.execute(
                        "UPDATE library_items SET tmdb_id = ?, "
                        "year = CASE WHEN ? > 0 THEN ? ELSE year END, "
                        "poster_url = CASE WHEN ? <> '' THEN ? ELSE poster_url END, "
                        "rating = COALESCE(?, rating), metadata_source = ?, metadata_checked_at = ?, metadata_title = ? WHERE id = ?",
                        (resolved_id, resolved.get("year") or 0, resolved.get("year") or 0,
                         resolved.get("poster_url") or "", resolved.get("poster_url") or "", resolved.get("rating"),
                         resolved.get("metadata_source") or "tmdb", now, local_title, item_id),
                    )
                    tmdb_id = resolved_id
                    updated = True
                else:
                    # No confident match: retain local files, remove stale external
                    # metadata only when the local title itself changed.
                    conn.execute("UPDATE library_items SET metadata_checked_at = ?, metadata_title = ? WHERE id = ?",
                                 (now, local_title, item_id))
                conn.commit()

            episode_updated = False
            is_witanime_item = str(current.get("history_source") or "") == "wit"
            if include_episode_titles and tmdb_id and not is_witanime_item:
                fresh = conn.execute("SELECT episode_metadata_checked_at, episode_metadata_version FROM library_items WHERE id = ?",
                                     (item_id,)).fetchone()
                episode_checked = float(fresh[0] or 0) if fresh else 0
                episode_version = int(fresh[1] or 0) if fresh else 0
                cache_stats = conn.execute(
                    "SELECT COUNT(*) AS total, "
                    "SUM(CASE WHEN trim(COALESCE(title,''))<>'' THEN 1 ELSE 0 END) AS named "
                    "FROM library_episode_metadata WHERE item_id = ?",
                    (item_id,),
                ).fetchone()
                cached_total = int(cache_stats["total"] or 0)
                cached_named = int(cache_stats["named"] or 0)
                cache_complete = cached_total > 0 and cached_named == cached_total
                cache_ttl = 30 * 86400 if cache_complete else 86400
                # Version 2 records the complete season endpoint, including future
                # episodes. Older caches may have been truncated by earlier code.
                # A partial or title-empty cache is retried daily rather than being
                # treated as complete for a month just because one row exists.
                if force or not cached_total or episode_version < 4 or now - episode_checked > cache_ttl:
                    # Fetch the show's complete TMDB season list, not only seasons
                    # represented by files on disk. Otherwise a partial download
                    # (for example episodes 4-9) incorrectly becomes the whole show.
                    try:
                        episode_titles = library_metadata.fetch_episode_titles(tmdb_id, None)
                        for (season, episode), metadata in episode_titles.items():
                            conn.execute(
                                "INSERT INTO library_episode_metadata (item_id, season, episode, title, air_date, rating, season_rating, source, updated_at) "
                                "VALUES (?, ?, ?, ?, ?, ?, ?, 'tmdb', ?) ON CONFLICT(item_id, season, episode) DO UPDATE SET "
                                "title = CASE WHEN trim(COALESCE(excluded.title,''))<>'' THEN excluded.title ELSE library_episode_metadata.title END, "
                                "air_date = CASE WHEN excluded.air_date<>'' THEN excluded.air_date ELSE library_episode_metadata.air_date END, "
                                "rating = COALESCE(excluded.rating, library_episode_metadata.rating), "
                                "season_rating = COALESCE(excluded.season_rating, library_episode_metadata.season_rating), "
                                "source = CASE WHEN trim(COALESCE(excluded.title,''))<>'' THEN excluded.source ELSE library_episode_metadata.source END, "
                                "updated_at = excluded.updated_at",
                                (item_id, season, episode, metadata["title"], metadata.get("air_date", ""),
                                 metadata.get("rating"), metadata.get("season_rating"), now),
                            )
                        conn.execute("UPDATE library_items SET episode_metadata_checked_at = ?, episode_metadata_version = 4 WHERE id = ?",
                                     (now, item_id))
                        conn.commit()
                        episode_updated = bool(episode_titles)
                    except library_metadata.LibraryMetadataError as exc:
                        # Keep existing names and permit retry after a shorter cooldown.
                        conn.execute("UPDATE library_items SET episode_metadata_checked_at = ? WHERE id = ?",
                                     (now - 23 * 3600, item_id))
                        conn.commit()
                        return {"ok": True, "item": self.get_item(item_id), "metadata_updated": updated,
                                "episode_titles_updated": False, "warning": str(exc), "code": exc.code}

            if include_episode_titles and str(current.get("history_source") or "") == "wit":
                wit_result = self.enrich_witanime_metadata(int(item_id), force=force)
                episode_updated = bool(wit_result.get("episode_titles_updated")) or episode_updated
                return {"ok": True, "item": self.get_item(item_id), "metadata_updated": updated or bool(wit_result.get("metadata_updated")),
                        "episode_titles_updated": episode_updated, "warning": wit_result.get("warning", "")}
            return {"ok": True, "item": self.get_item(item_id), "metadata_updated": updated,
                    "episode_titles_updated": episode_updated}
        finally:
            conn.close()

    @staticmethod
    def _rating_number(value):
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        return round(number, 1) if number > 0 else None

    @staticmethod
    def _sibling_seasons_missing_titles(conn, item_id: int, item: Dict[str, Any], current_season: int) -> bool:
        """True when a franchise season listed in the saved relations has no named episode in the metadata cache."""
        try:
            relations = json.loads(item.get("anime_relations_json") or "[]")
        except (TypeError, ValueError):
            return False
        for relation in relations:
            if not isinstance(relation, dict) or relation.get("kind") == "movie":
                continue
            season = int(relation.get("season_number") or 0)
            if season <= 0 or season == int(current_season or 1):
                continue
            named = conn.execute(
                "SELECT COUNT(*) FROM library_episode_metadata WHERE item_id=? AND season=? AND trim(COALESCE(title,''))<>''",
                (item_id, season),
            ).fetchone()[0]
            if not named:
                return True
        return False

    @staticmethod
    def _season_number_from_text(value: str, available=None) -> Optional[int]:
        text = str(value or "")
        patterns = (r"\bseason\s*(\d+)\b", r"\b(\d+)(?:st|nd|rd|th)\s*season\b",
                    r"\bS(\d{1,2})\b")
        for pattern in patterns:
            match = re.search(pattern, text, re.I)
            if match:
                number = int(match.group(1))
                if available is None or number in available:
                    return number
        if available:
            return min(available)
        return 1

    @staticmethod
    def _anime_franchise_season(anime_meta: Dict[str, Any] | None, title_text: str) -> Dict[str, Any] | None:
        """Choose the franchise season explicitly named by a Witanime title."""
        if not re.search(r"\bseason\s*\d+\b|\b\d+(?:st|nd|rd|th)\s*season\b|\bS\d{1,2}\b", str(title_text or ""), re.I):
            return None
        relations = (anime_meta or {}).get("relations") or []
        available = {int(x.get("season_number")) for x in relations
                     if isinstance(x, dict) and int(x.get("season_number") or 0) > 0}
        requested = LibraryManager._season_number_from_text(title_text, available or None)
        if not requested or not available:
            return None
        return next((dict(x) for x in relations
                     if isinstance(x, dict) and int(x.get("season_number") or 0) == requested
                     and x.get("kind") != "movie"), None)

    @staticmethod
    def _clean_provider_episode_title(value: Any, aliases: list[Any]) -> str:
        """Decode provider text and remove a repeated parent-series prefix safely."""
        title = html.unescape(str(value or ""))
        title = re.sub(r"\s+", " ", title).strip()
        if not title:
            return ""
        def key(text: Any) -> str:
            return re.sub(r"[^a-z0-9]+", "", unicodedata.normalize("NFKD", str(text or "").casefold()).encode("ascii", "ignore").decode("ascii"))
        title_key = key(title)
        for alias in aliases:
            alias = str(alias or "").strip()
            alias_key = key(alias)
            if len(alias_key) < 5 or not title_key.startswith(alias_key) or len(title_key) <= len(alias_key):
                continue
            # Find the source-text boundary matching the normalized prefix.
            boundary = 0
            while boundary < len(title) and key(title[:boundary]) != alias_key:
                boundary += 1
            if boundary >= len(title):
                continue
            remainder = re.sub(r"^[\s:：|–—~·•-]+", "", title[boundary:]).strip()
            if len(key(remainder)) >= 2:
                title = remainder
                break
        return title.strip(" \t:：|–—-")

    def _cache_anime_franchise_season_episodes(self, conn, item_id: int, relations: list, current_season: int, aliases: list, now: float) -> None:
        """Cache AniList-linked sequel season timelines for the Library season tabs."""
        import library_metadata
        candidates = [relation for relation in (relations or [])
                      if isinstance(relation, dict) and relation.get("kind") != "movie"
                      and int(relation.get("season_number") or 0) > 0
                      and int(relation.get("season_number") or 0) != int(current_season or 1)]
        missing_anilist = [int(relation.get("anilist_id") or 0) for relation in candidates
                           if not int(relation.get("mal_id") or 0) and int(relation.get("anilist_id") or 0)]
        anilist_records = library_metadata._fetch_anilist_by_ids(missing_anilist) if missing_anilist else {}
        tasks = []
        for relation in candidates:
            mal_id = int(relation.get("mal_id") or 0)
            if not mal_id:
                record = anilist_records.get(int(relation.get("anilist_id") or 0)) or {}
                mal_id = int(record.get("idMal") or 0)
            if not mal_id and relation.get("title"):
                mal_id = library_metadata.resolve_tenrai_mal_id(str(relation.get("title") or ""))
            if mal_id:
                tasks.append((relation, mal_id))

        def load_timeline(task):
            relation, mal_id = task
            try:
                return relation, library_metadata.fetch_anime_episode_titles(mal_id)
            except library_metadata.LibraryMetadataError:
                return relation, {}

        with ThreadPoolExecutor(max_workers=min(5, max(1, len(tasks))), thread_name_prefix="library-anime-seasons") as pool:
            timelines = list(pool.map(load_timeline, tasks))
        for relation, timeline in timelines:
            season = int(relation.get("season_number") or 0)
            expected = int(relation.get("episodes") or max(timeline, default=0))
            for episode, meta in sorted(timeline.items()):
                if expected and int(episode) > expected:
                    continue
                title = self._clean_provider_episode_title(meta.get("title") or "", aliases)
                conn.execute(
                    "INSERT INTO library_episode_metadata (item_id, season, episode, title, air_date, rating, season_rating, rating_scale, source, updated_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(item_id, season, episode) DO UPDATE SET "
                    "title=CASE WHEN trim(COALESCE(excluded.title,''))<>'' THEN excluded.title ELSE library_episode_metadata.title END, "
                    "air_date=CASE WHEN excluded.air_date<>'' THEN excluded.air_date ELSE library_episode_metadata.air_date END, "
                    "rating=COALESCE(excluded.rating,library_episode_metadata.rating), "
                    "season_rating=COALESCE(excluded.season_rating,library_episode_metadata.season_rating), "
                    "rating_scale=COALESCE(excluded.rating_scale,library_episode_metadata.rating_scale), "
                    "source=CASE WHEN trim(COALESCE(excluded.title,''))<>'' THEN excluded.source ELSE library_episode_metadata.source END, "
                    "updated_at=excluded.updated_at",
                    (int(item_id), season, int(episode), title, meta.get("air_date") or "", ratings.normalize_episode_meta(meta)["rating"],
                     relation.get("rating"), 10, meta.get("source") or "tenrai", now),
                )

    def enrich_anime_metadata(self, item_id: int, force: bool = False) -> Dict[str, Any]:
        """Resolve local anime exclusively through Tenrai/AniList (never TMDB)."""
        import library_metadata
        conn = db.get_connection(self.db_path)
        try:
            row = conn.execute("SELECT * FROM library_items WHERE id=?", (int(item_id),)).fetchone()
            if not row:
                return {"ok": False, "error": "This Library title no longer exists."}
            item = dict(row)
            # Purge legacy TMDB anime metadata before any cache short-circuit.
            if int(item.get("tmdb_id") or 0) or str(item.get("metadata_source") or "").lower() == "tmdb":
                legacy_tmdb_source = str(item.get("metadata_source") or "").lower() == "tmdb"
                conn.execute(
                    "UPDATE library_items SET tmdb_id=0, metadata_source=CASE WHEN lower(metadata_source)='tmdb' THEN '' ELSE metadata_source END, "
                    "poster_url=CASE WHEN lower(metadata_source)='tmdb' THEN '' ELSE poster_url END, "
                    "rating=CASE WHEN lower(metadata_source)='tmdb' THEN NULL ELSE rating END, anime_metadata_checked_at=0 WHERE id=?",
                    (item_id,),
                )
                conn.execute("DELETE FROM library_episode_metadata WHERE item_id=? AND lower(source)='tmdb'", (item_id,))
                conn.commit()
                item["tmdb_id"] = 0
                if legacy_tmdb_source:
                    item["metadata_source"] = ""
                    item["poster_url"] = ""
                    item["rating"] = None
                item["anime_metadata_checked_at"] = 0
            now = time.time()
            checked = float(item.get("anime_metadata_checked_at") or 0)
            anime_version = int(item.get("anime_metadata_version") or 0)
            # A previous lookup could cache the show match/count but return no
            # episode titles. Do not treat that empty timeline as a successful
            # 30-day cache hit: retry Tenrai/AniList so uninstalled seasons can
            # display their real episode names once the provider recovers.
            cache_stats = conn.execute(
                "SELECT COUNT(*) AS total, "
                "SUM(CASE WHEN trim(COALESCE(title,''))<>'' THEN 1 ELSE 0 END) AS named "
                "FROM library_episode_metadata WHERE item_id=? AND season=1",
                (int(item_id),),
            ).fetchone()
            cached_total = int(cache_stats["total"] or 0)
            cached_named = int(cache_stats["named"] or 0)
            expected_cached = int(item.get("total_episodes") or 0)
            cache_complete = (cached_total > 0 and cached_named == cached_total and
                              (expected_cached <= 0 or cached_total >= expected_cached))
            cache_ttl = 30 * 86400 if cache_complete else 86400
            if not force and anime_version >= 4 and cached_total and now - checked < cache_ttl:
                return {"ok": True, "item": self.get_item(item_id), "metadata_updated": False,
                        "episode_titles_updated": False}
            resolved = library_metadata.resolve_anime(str(item.get("title") or ""), year=item.get("year") or None)
            if not resolved:
                conn.execute("UPDATE library_items SET anime_metadata_checked_at=?, anime_metadata_version=4 WHERE id=?", (now, item_id))
                conn.commit()
                return {"ok": True, "item": self.get_item(item_id), "metadata_updated": False,
                        "episode_titles_updated": False, "warning": "No confident AniList/Tenrai match was found."}
            mal_id = int(resolved.get("mal_id") or 0)
            timeline = library_metadata.fetch_anime_episode_titles(mal_id) if mal_id else {}
            expected = int(resolved.get("episodes") or max(timeline, default=0))
            timeline = {n: meta for n, meta in timeline.items() if not expected or n <= expected}
            aliases = [item.get("title"), resolved.get("title")]
            conn.execute(
                "UPDATE library_items SET tmdb_id=0, mal_id=?, anilist_id=?, year=CASE WHEN ?>0 THEN ? ELSE year END, "
                "rating=?, poster_url=CASE WHEN ?<>'' THEN ? ELSE poster_url END, metadata_source=?, "
                "anime_relations_json=?, anime_metadata_checked_at=?, anime_metadata_version=4, metadata_checked_at=?, metadata_title=? WHERE id=?",
                (mal_id, int(resolved.get("anilist_id") or 0), int(resolved.get("year") or 0), int(resolved.get("year") or 0),
                 resolved.get("rating"), resolved.get("poster_url") or "", resolved.get("poster_url") or "",
                 resolved.get("metadata_source") or "anilist", json.dumps(resolved.get("relations") or [], ensure_ascii=False),
                 now, now, item.get("title") or "", item_id),
            )
            for number, meta in sorted(timeline.items()):
                title = self._clean_provider_episode_title(meta.get("title") or "", aliases)
                conn.execute(
                    "INSERT INTO library_episode_metadata (item_id, season, episode, title, air_date, rating, season_rating, rating_scale, source, updated_at) "
                    "VALUES (?,1,?,?,?,?,?,?,?,?) ON CONFLICT(item_id, season, episode) DO UPDATE SET "
                    "title=CASE WHEN trim(COALESCE(excluded.title,''))<>'' THEN excluded.title ELSE library_episode_metadata.title END, "
                    "air_date=CASE WHEN excluded.air_date<>'' THEN excluded.air_date ELSE library_episode_metadata.air_date END, "
                    "rating=COALESCE(excluded.rating,library_episode_metadata.rating), "
                    "season_rating=COALESCE(excluded.season_rating,library_episode_metadata.season_rating), "
                    "rating_scale=COALESCE(excluded.rating_scale,library_episode_metadata.rating_scale), "
                    "source=CASE WHEN trim(COALESCE(excluded.title,''))<>'' THEN excluded.source ELSE library_episode_metadata.source END, "
                    "updated_at=excluded.updated_at",
                    (item_id, int(number), title, meta.get("air_date") or "", ratings.normalize_episode_meta(meta)["rating"], resolved.get("rating"),
                     10, meta.get("source") or "tenrai", now),
                )
            self._cache_anime_franchise_season_episodes(
                conn, item_id, resolved.get("relations") or [], 1, aliases, now
            )
            conn.execute("UPDATE library_items SET total_episodes=CASE WHEN ?>0 THEN ? ELSE total_episodes END, "
                         "episode_metadata_checked_at=?, episode_metadata_version=8 WHERE id=?",
                         (expected, expected, now, item_id))
            conn.commit()
            return {"ok": True, "item": self.get_item(item_id), "metadata_updated": True,
                    "episode_titles_updated": bool(timeline), "episode_count": expected,
                    "mal_id": mal_id, "anilist_id": int(resolved.get("anilist_id") or 0)}
        except library_metadata.LibraryMetadataError as exc:
            return {"ok": True, "item": self.get_item(item_id), "metadata_updated": False,
                    "episode_titles_updated": False, "warning": str(exc), "code": exc.code}
        finally:
            conn.close()

    def enrich_witanime_metadata(self, item_id: int, force: bool = False) -> Dict[str, Any]:
        """Combine Witanime's episode timeline with Tenrai/MAL and AniList metadata."""
        import library_metadata
        import wit_search

        conn = db.get_connection(self.db_path)
        try:
            row = conn.execute("SELECT * FROM library_items WHERE id=?", (int(item_id),)).fetchone()
            if not row:
                return {"ok": False, "error": "This Library title no longer exists."}
            item = dict(row)
            if str(item.get("history_source") or "") != "wit":
                return {"ok": True, "item": self.get_item(item_id), "episode_titles_updated": False}
            now = time.time()
            checked = float(item.get("episode_metadata_checked_at") or 0)
            version = int(item.get("episode_metadata_version") or 0)
            has_cached = conn.execute(
                "SELECT 1 FROM library_episode_metadata WHERE item_id=? LIMIT 1", (item_id,)
            ).fetchone()
            cached_season = max(1, int(item.get("anime_tmdb_season") or 1))
            cache_stats = conn.execute(
                "SELECT COUNT(*) AS total, "
                "SUM(CASE WHEN trim(COALESCE(title,''))<>'' THEN 1 ELSE 0 END) AS named "
                "FROM library_episode_metadata WHERE item_id=? AND season=? "
                "AND source IN ('tenrai','tenrai_related','anilist')",
                (item_id, cached_season),
            ).fetchone()
            cached_total = int(cache_stats["total"] or 0)
            cached_named = int(cache_stats["named"] or 0)
            expected_cached = int(item.get("total_episodes") or 0)
            # Ratings alone are not episode-title metadata. Partial caches are
            # refreshed daily; only a full named timeline receives the 30-day TTL.
            cache_complete = (cached_total > 0 and cached_named == cached_total and
                              (expected_cached <= 0 or cached_total >= expected_cached))
            # The other seasons of the franchise are cached by the same run. A season whose fetch failed once (rate
            # limit, network) has no titles and showed "Episode N" for ever, because only THIS season was checked.
            if cache_complete and self._sibling_seasons_missing_titles(conn, item_id, item, cached_season):
                cache_complete = False
            cache_ttl = 30 * 86400 if cache_complete else 86400
            if not force and has_cached and version >= 8 and now - checked < cache_ttl:
                return {"ok": True, "item": self.get_item(item_id), "episode_titles_updated": False}
            slug = str(item.get("history_show_id") or "").strip()
            try:
                details = wit_search.load_anime("anime", slug)
            except Exception as exc:
                return {"ok": True, "item": self.get_item(item_id), "episode_titles_updated": False,
                        "warning": str(exc)}

            queries = [details.get("alt_title"), details.get("title"), item.get("title")]
            queries = list(dict.fromkeys(str(q or "").strip() for q in queries if str(q or "").strip()))
            anime_meta = None
            try:
                anime_meta = library_metadata.resolve_anime(
                    queries[0] if queries else str(item.get("title") or ""),
                    aliases=queries[1:], year=item.get("year") or None,
                )
            except Exception:
                anime_meta = None

            season_text = " ".join([*queries, slug])
            selected_season = self._anime_franchise_season(anime_meta, season_text)
            mal_id = int((selected_season or {}).get("mal_id") or (anime_meta or {}).get("mal_id") or item.get("mal_id") or 0)
            anilist_id = int((selected_season or {}).get("anilist_id") or (anime_meta or {}).get("anilist_id") or item.get("anilist_id") or 0)
            anime_episode_count = int((selected_season or {}).get("episodes") or (anime_meta or {}).get("episodes") or 0)
            listed = {int(x) for x in (details.get("episodes") or []) if str(x).isdigit()}
            try:
                declared = int(details.get("declared") or 0)
            except (TypeError, ValueError):
                declared = 0
            history = self._history_for_item(item)
            history_numbers = history.get("episode_by_season", {}).get(1, set()) if history else set()
            page_count = max(declared, max(listed, default=0))
            history_count = max(history_numbers, default=0)
            # A declared/listed Witanime count wins over a stale count saved by an
            # older metadata provider. History can still preserve episodes removed
            # from the source page after they were downloaded.
            expected_hint = max(page_count, history_count)
            tenrai_episodes = {}
            if mal_id:
                try:
                    if selected_season:
                        # A Witanime title such as "4th Season" must use that
                        # sequel's own episode numbering, never Season 1's list.
                        tenrai_episodes = library_metadata.fetch_anime_episode_titles(mal_id)
                    else:
                        anime_lookup = dict(anime_meta or {})
                        anime_lookup.setdefault("mal_id", mal_id)
                        tenrai_episodes = library_metadata.fetch_anime_episode_timeline(anime_lookup, expected_hint)
                except library_metadata.LibraryMetadataError:
                    tenrai_episodes = {}

            # Anime catalogue metadata is sourced only from AniList/Tenrai.
            # Never resolve an anime title through TMDB: a franchise-level TV
            # record can merge several seasons into a misleading 1..N episode list.
            provider_count = max(tenrai_episodes, default=0)
            catalogue_count = anime_episode_count
            expected = expected_hint or catalogue_count or provider_count
            expected = max(0, min(int(expected), 500))
            tenrai_episodes = {n: meta for n, meta in tenrai_episodes.items() if 1 <= int(n) <= expected}
            try:        # episodes Tenrai has no title for: AniList's streaming titles (never replaces a Tenrai title)
                tenrai_episodes = library_metadata.fill_missing_titles_from_anilist(tenrai_episodes, anilist_id, expected)
            except Exception:
                logger.warning("AniList episode-title fallback failed", exc_info=True)
            tmdb_id = 0
            show_rating = (anime_meta or {}).get("rating") or self._rating_number(details.get("rating"))
            poster = str((selected_season or {}).get("poster") or (anime_meta or {}).get("poster_url") or details.get("poster") or "")
            year = int((selected_season or {}).get("year") or (anime_meta or {}).get("year") or item.get("year") or 0)
            metadata_source = (anime_meta or {}).get("metadata_source") or "witanime"
            try:
                cached_relations = json.loads(item.get("anime_relations_json") or "[]")
            except (TypeError, ValueError):
                cached_relations = []
            anime_relations = [dict(x) for x in ((anime_meta or {}).get("relations") or cached_relations) if isinstance(x, dict)]
            if selected_season:
                for relation in anime_relations:
                    relation["is_current"] = int(relation.get("season_number") or 0) == int(selected_season.get("season_number") or 0)
            episode_title_aliases = [details.get("title"), details.get("alt_title"),
                                     (anime_meta or {}).get("title"), item.get("title")]
            franchise_season_number = max(1, int((selected_season or {}).get("season_number") or 1))
            conn.execute(
                "UPDATE library_items SET category='anime', tmdb_id=0, mal_id=?, anilist_id=?, year=CASE WHEN ?>0 THEN ? ELSE year END, "
                "rating=COALESCE(?, rating), poster_url=CASE WHEN ?<>'' THEN ? ELSE poster_url END, "
                "metadata_source=?, metadata_checked_at=?, metadata_title=?, anime_metadata_checked_at=?, "
                "anime_relations_json=?, anime_tmdb_season=?, total_episodes=CASE WHEN ?>0 THEN ? ELSE total_episodes END WHERE id=?",
                (mal_id, anilist_id, year, year, show_rating, poster, poster, metadata_source, now,
                 details.get("title") or item.get("title"), now,
                 json.dumps(anime_relations, ensure_ascii=False), franchise_season_number, expected, expected, item_id),
            )
            # Every Witanime page is its own anime catalogue entry. Its episode
            # numbering stays local to that entry; franchise seasons are listed
            # separately from AniList relations in the show detail page.
            conn.execute("UPDATE library_episodes SET season=? WHERE item_id=?", (franchise_season_number, item_id))
            for episode in range(1, expected + 1):
                meta = tenrai_episodes.get(episode) or {}
                episode_title = self._clean_provider_episode_title(meta.get("title") or "", episode_title_aliases)
                conn.execute(
                    "INSERT INTO library_episode_metadata (item_id, season, episode, title, air_date, rating, season_rating, rating_scale, source, updated_at) "
                    "VALUES (?,?, ?,?,?,?,?,?,?,?) ON CONFLICT(item_id, season, episode) DO UPDATE SET "
                    "title=CASE WHEN trim(COALESCE(excluded.title,''))<>'' THEN excluded.title ELSE library_episode_metadata.title END, "
                    "air_date=CASE WHEN excluded.air_date<>'' THEN excluded.air_date ELSE library_episode_metadata.air_date END, "
                    "rating=COALESCE(excluded.rating,library_episode_metadata.rating), "
                    "season_rating=COALESCE(excluded.season_rating,library_episode_metadata.season_rating), "
                    "rating_scale=COALESCE(excluded.rating_scale,library_episode_metadata.rating_scale), "
                    "source=CASE WHEN trim(COALESCE(excluded.title,''))<>'' THEN excluded.source ELSE library_episode_metadata.source END, "
                    "updated_at=excluded.updated_at",
                    (item_id, franchise_season_number, episode, episode_title, meta.get("air_date") or "", ratings.normalize_episode_meta(meta)["rating"], show_rating,
                     10, meta.get("source") or "tenrai", now),
                )
            self._cache_anime_franchise_season_episodes(
                conn, item_id, anime_relations, franchise_season_number, episode_title_aliases, now
            )
            conn.execute("UPDATE library_items SET episode_metadata_checked_at=?, episode_metadata_version=8 WHERE id=?",
                         (now, item_id))
            conn.commit()
            return {"ok": True, "item": self.get_item(item_id),
                    "metadata_updated": bool(mal_id or anilist_id or show_rating or poster),
                    "episode_titles_updated": bool(tenrai_episodes),
                    "episode_count": expected, "mal_id": mal_id, "anilist_id": anilist_id}
        finally:
            conn.close()

    def enrich_history_metadata(self, source: str, show_id: str, title: str = "", media_type: str = "") -> Dict[str, Any]:
        """Build the complete detail timeline for a History title without local files."""
        import library_metadata
        base = self.get_history_item(source, show_id)
        if not base:
            return {"ok": False, "error": "This title is no longer in download history."}
        history_group = next((g for g in self._history_groups() if g["source"] == str(source) and
                              g["show_key"] == db.canonical_show_key(source, show_id)), None)
        episodes = self.get_history_item_episodes(source, show_id)
        resolved = None
        wit_details = None
        if source == "wit":
            try:
                import wit_search
                wit_details = wit_search.load_anime("anime", str(show_id))
            except Exception:
                wit_details = None
            queries = [
                (wit_details or {}).get("alt_title"), (wit_details or {}).get("title"),
                title or base.get("title"), base.get("title"), show_id,
            ]
        else:
            queries = [title or base.get("title"), base.get("title"), show_id]
        anime_meta = None
        tenrai_metadata = {}
        selected_season = None
        if source == "wit" and wit_details:
            cleaned_queries = list(dict.fromkeys(str(q or "").strip() for q in queries if str(q or "").strip()))
            try:
                anime_meta = library_metadata.resolve_anime(
                    cleaned_queries[0] if cleaned_queries else (title or base.get("title") or ""),
                    aliases=cleaned_queries[1:],
                )
            except Exception:
                anime_meta = None
            if anime_meta and anime_meta.get("mal_id"):
                listed_hint = {int(n) for n in ((wit_details or {}).get("episodes") or []) if str(n).isdigit()}
                try:
                    declared_hint = int((wit_details or {}).get("declared") or 0)
                except (TypeError, ValueError):
                    declared_hint = 0
                history_hint = max(history_group.get("episode_by_season", {}).get(1, {0}), default=0) if history_group else 0
                season_text = " ".join([*cleaned_queries, str(show_id)])
                selected_season = self._anime_franchise_season(anime_meta, season_text)
                try:
                    if selected_season and selected_season.get("mal_id"):
                        tenrai_metadata = library_metadata.fetch_anime_episode_titles(int(selected_season["mal_id"]))
                    else:
                        tenrai_metadata = library_metadata.fetch_anime_episode_timeline(
                            anime_meta, max(declared_hint, max(listed_hint, default=0), history_hint)
                        )
                except library_metadata.LibraryMetadataError:
                    tenrai_metadata = {}
            else:
                selected_season = None
        history_by_season = (history_group or {}).get("episode_by_season", {})
        metadata = {}
        if source == "wit" and wit_details:
            listed = {int(n) for n in ((wit_details or {}).get("episodes") or []) if str(n).isdigit()}
            try:
                declared = int((wit_details or {}).get("declared") or 0)
            except (TypeError, ValueError):
                declared = 0
            page_count = max(declared, max(listed, default=0))
            history_count = max(history_by_season.get(1, {0}), default=0)
            expected = max(page_count, history_count) or int((selected_season or {}).get("episodes") or (anime_meta or {}).get("episodes") or 0)
            expected = max(0, min(int(expected), 500))
            episodes = []
            history_season_number = max(1, int((selected_season or {}).get("season_number") or 1))
            for number in range(1, expected + 1):
                meta = tenrai_metadata.get(number) or {}
                downloaded = number in history_by_season.get(1, set())
                episodes.append({"season_number": history_season_number, "episode_number": number, "is_missing": True,
                                 "is_future": False, "download_state": "downloaded_before" if downloaded else "not_downloaded",
                                 "file_path": "", "file_name": "", "episode_title": meta.get("title", ""),
                                 "air_date": meta.get("air_date", ""), "rating": ratings.normalize_episode_meta(meta)["rating"],
                                 "rating_scale": 10, "metadata_source": meta.get("source", "tenrai"),
                                 "season_rating": (anime_meta or {}).get("rating")})
        elif str(media_type or base.get("media_type") or "").lower() == "anime":
            try:
                anime_meta = library_metadata.resolve_anime(title or base.get("title") or "")
            except Exception:
                anime_meta = None
            timeline = {}
            if anime_meta and anime_meta.get("mal_id"):
                try:
                    timeline = library_metadata.fetch_anime_episode_titles(int(anime_meta["mal_id"]))
                except library_metadata.LibraryMetadataError:
                    timeline = {}
            expected_keys = set((1, int(number)) for number in timeline)
            expected_keys.update((1, int(number)) for number in history_by_season.get(1, set()))
            for season, number in sorted(expected_keys):
                meta = timeline.get(number, {})
                downloaded = number in history_by_season.get(1, set())
                episodes.append({"season_number": 1, "episode_number": number, "is_missing": True,
                                 "is_future": False, "download_state": "downloaded_before" if downloaded else "not_downloaded",
                                 "file_path": "", "file_name": "", "episode_title": meta.get("title", ""),
                                 "air_date": meta.get("air_date", ""), "rating": ratings.normalize_episode_meta(meta)["rating"],
                                 "rating_scale": 10, "metadata_source": "tenrai",
                                 "season_rating": (anime_meta or {}).get("rating")})
        else:
            for query in dict.fromkeys(str(q or "").strip() for q in queries if str(q or "").strip()):
                try:
                    resolved = library_metadata.resolve_tv_show(query)
                except library_metadata.LibraryMetadataError:
                    resolved = None
                if resolved:
                    break
            if resolved:
                try:
                    metadata = library_metadata.fetch_episode_titles(resolved["tmdb_id"], None)
                except library_metadata.LibraryMetadataError:
                    metadata = {}
                expected_keys = set(metadata)
                for season, numbers in history_by_season.items():
                    expected_keys.update((int(season), int(number)) for number in numbers)
                for season, number in sorted(expected_keys):
                    meta = metadata.get((season, number), {})
                    downloaded = number in history_by_season.get(season, set())
                    episodes.append({"season_number": season, "episode_number": number, "is_missing": True,
                                     "is_future": False, "download_state": "downloaded_before" if downloaded else "not_downloaded",
                                     "file_path": "", "file_name": "", "episode_title": meta.get("title", ""),
                                     "air_date": meta.get("air_date", ""), "rating": meta.get("rating"),
                                     "season_rating": meta.get("season_rating")})
        base["rating"] = (anime_meta or {}).get("rating") or (resolved or {}).get("rating") or self._rating_number((wit_details or {}).get("rating"))
        base["tmdb_id"] = 0 if (source == "wit" or str(media_type or base.get("media_type") or "").lower() == "anime") else ((resolved or {}).get("tmdb_id") or 0)
        base["mal_id"] = (selected_season or {}).get("mal_id") or (anime_meta or {}).get("mal_id") or 0
        base["anilist_id"] = (selected_season or {}).get("anilist_id") or (anime_meta or {}).get("anilist_id") or 0
        base["year"] = (selected_season or {}).get("year") or (anime_meta or {}).get("year") or (resolved or {}).get("year") or 0
        base["poster_url"] = ((selected_season or {}).get("poster") or (anime_meta or {}).get("poster_url") or base.get("poster_url")
                              or ((resolved or {}).get("poster_url") if base["tmdb_id"] else "") or (wit_details or {}).get("poster") or "")
        base["anime_relations"] = [dict(x, is_current=(int(x.get("season_number") or 0) == int((selected_season or {}).get("season_number") or 0)))
                                   for x in ((anime_meta or {}).get("relations") or []) if isinstance(x, dict)]
        base["episode_count"] = len(episodes)
        base["total_episodes"] = len(episodes)
        episode_seasons = {int(ep.get("season_number") or 1) for ep in episodes}
        franchise_seasons = {int(x.get("season_number") or 0) for x in base["anime_relations"]
                             if isinstance(x, dict) and int(x.get("season_number") or 0) > 0}
        base["season_count"] = max(len(episode_seasons) or 1, len(franchise_seasons))
        base["missing_count"] = sum(1 for ep in episodes if ep.get("download_state") != "on_disk")
        return {"ok": True, "item": base, "episodes": episodes}

    def delete_episode(self, item_id: int, episode_id: int) -> Dict[str, Any]:
        """Delete one indexed video file but preserve its completed History record."""
        conn = db.get_connection(self.db_path)
        try:
            row = conn.execute(
                "SELECT e.*, i.title AS show_title, i.category, i.poster_url, i.history_source, i.history_show_id "
                "FROM library_episodes e JOIN library_items i ON i.id=e.item_id "
                "WHERE i.id=? AND e.id=?", (int(item_id), int(episode_id))
            ).fetchone()
            if not row:
                return {"ok": False, "error": "This episode file is no longer in the Library."}
            item = dict(row)
            file_path = Path(str(item.get("file_path") or ""))
            source = str(item.get("history_source") or ("wit" if item.get("category") == "anime" else "idx"))
            show_id = str(item.get("history_show_id") or _safe_key_title(item.get("show_title") or ""))
            media_type = "anime" if source == "wit" or item.get("category") == "anime" else ("movie" if item.get("category") == "movie" else "tv")
            season = 1 if source == "wit" else int(item.get("season") or 1)
            start = int(item.get("episode") or 1)
            end = int(item.get("episode_end") or start)
            # Record every episode in a multi-episode file before unlinking it.
            for number in range(start, end + 1):
                key = str(number) if source == "wit" else f"{season}:{number}"
                if not db.record_download(source, show_id, item.get("show_title") or show_id, season, number, key,
                                          file_path="", poster_url=item.get("poster_url") or "", media_type=media_type,
                                          origin="library_deleted", db_path=self.history_db_path):
                    return {"ok": False, "error": "The episode could not be added to History, so its file was kept."}
            try:
                if file_path.exists():
                    if file_path.is_symlink() or not file_path.is_file():
                        return {"ok": False, "error": "The selected path is not a regular video file. Nothing was deleted."}
                    file_path.unlink()
            except OSError as exc:
                return {"ok": False, "error": f"Could not delete the video file: {exc}"}
            conn.execute("DELETE FROM library_episodes WHERE id=? AND item_id=?", (int(episode_id), int(item_id)))
            conn.execute("UPDATE library_items SET downloaded_episodes=(SELECT COUNT(*) FROM library_episodes WHERE item_id=?), "
                         "total_size=COALESCE((SELECT SUM(file_size) FROM library_episodes WHERE item_id=?),0), "
                         "status=CASE WHEN EXISTS(SELECT 1 FROM library_episodes WHERE item_id=?) THEN 'incomplete' ELSE 'complete' END "
                         "WHERE id=?", (int(item_id), int(item_id), int(item_id), int(item_id)))
            conn.commit()
            return {"ok": True, "item": self.get_item(int(item_id))}
        finally:
            conn.close()

    def _compute_missing_episodes(self, item_id: int, conn=None, history=None) -> Dict[str, List[int]]:
        owned = conn is None
        if owned:
            db.init_db(self.db_path)
        connection = conn or db.get_connection(self.db_path)
        try:
            rows = connection.execute(
                "SELECT season, episode, episode_end FROM library_episodes WHERE item_id = ? ORDER BY season, episode;",
                (item_id,),
            ).fetchall()
            metadata_rows = connection.execute(
                "SELECT season, episode, air_date FROM library_episode_metadata WHERE item_id = ?", (item_id,)
            ).fetchall()
            present: Dict[int, set[int]] = {}
            known: Dict[int, set[int]] = {}
            for row in rows:
                season = int(row["season"] or 1)
                start = int(row["episode"] or 1)
                end = int(row["episode_end"] or start)
                present.setdefault(season, set()).update(range(start, end + 1))
            today = date.today()
            for row in metadata_rows:
                # Upcoming episodes are shown in the detail page, but do not
                # count as gaps until their air date has arrived.
                air_date = str(row["air_date"] or "")
                try:
                    if air_date and date.fromisoformat(air_date) > today:
                        continue
                except ValueError:
                    pass
                known.setdefault(int(row["season"] or 1), set()).add(int(row["episode"]))
            history_group = history
            if history_group is None:
                item_row = connection.execute("SELECT * FROM library_items WHERE id = ?", (item_id,)).fetchone()
                history_group = self._history_for_item(dict(item_row)) if item_row else None
            if history_group:
                history_seasons = history_group.get("episode_by_season", {})
                item_row = connection.execute("SELECT history_source, anime_tmdb_season FROM library_items WHERE id=?", (item_id,)).fetchone()
                if item_row and str(item_row["history_source"] or "") == "wit":
                    target_season = max(1, int(item_row["anime_tmdb_season"] or 1))
                    if target_season != 1 and 1 in history_seasons:
                        history_seasons = {int(k): v for k, v in history_seasons.items() if int(k) != 1}
                        history_seasons.setdefault(target_season, set()).update(
                            history_group.get("episode_by_season", {}).get(1, set())
                        )
                for season, numbers in history_seasons.items():
                    known.setdefault(int(season), set()).update(int(n) for n in numbers)
            # When TMDB provides a season list, that list defines the expected
            # episodes. Only local files count as present. Before metadata exists,
            # retain the old conservative 1..highest-local-number behavior.
            missing = {}
            for season in sorted(set(present) | set(known)):
                numbers = known.get(season) or set(range(1, max(present.get(season, {0})) + 1))
                gaps = sorted(numbers - present.get(season, set()))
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
            value = str(category or "auto").lower()
            if marker not in merged:
                merged[marker] = {"path": path, "category": value}
            elif merged[marker]["category"] != value:
                # One physical folder can be shared by both download sources.
                # Keep it neutral instead of letting whichever setting is first win.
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
                # The Library represents the currently configured scan roots.
                # If a user changes download locations, old indexed folders must
                # not remain mixed into the new location's Library.
                self.last_scan_result = self._run_scan(
                    valid, category="auto", on_progress=on_progress,
                    prune_outside_roots=(len(valid) == len(specs))
                )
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
                  on_progress: Optional[Callable] = None,
                  prune_outside_roots: bool = False) -> Dict[str, Any]:
        # Keep the original private method call shape used by project diagnostics/tests.
        if callable(category) and on_progress is None:
            on_progress, category = category, "auto"
        folder_specs = self._normalise_folder_specs(folder_specs, category)
        total_scanned = 0
        discovered: Dict[str, Dict[str, Any]] = {}
        history_groups = self._history_groups()
        scanned_roots = [str(Path(spec["path"]).resolve()) for spec in folder_specs]
        discovered_paths: set[str] = set()  # only files successfully assigned to a media item
        visited_paths: set[str] = set()      # avoids reprocessing overlapping scan roots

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
                    if full_path in visited_paths:
                        continue
                    visited_paths.add(full_path)
                    total_scanned += 1
                    try:
                        file_size = os.path.getsize(full_path)
                    except OSError:
                        logger.debug("Could not stat library file %s", full_path)
                        continue

                    parsed = parse_video_filename(filename, current_dir.name)
                    if not parsed:
                        continue

                    show_folder = _show_folder_for(scan_root, current_dir)
                    folder_title = _clean_folder_title(show_folder.name) if show_folder else ""
                    parsed_title = clean_title(parsed.get("title") or "")
                    if parsed.get("is_episode"):
                        if folder_title and (not parsed_title or _title_similarity(folder_title, parsed_title) >= 0.72):
                            title = folder_title
                            identity_folder = show_folder
                        elif parsed_title:
                            title = parsed_title
                            identity_folder = None
                        else:
                            # An episode-only release in a flat directory has no
                            # reliable series identity. Never turn its release label
                            # into a fake show name.
                            continue
                    else:
                        if not parsed_title:
                            continue
                        title = parsed_title
                        identity_folder = show_folder if folder_title and _title_similarity(folder_title, parsed_title) >= 0.72 else None

                    title = clean_title(title)
                    if not title:
                        continue
                    history = self._history_match(title, history_groups)
                    cat = _category_for(category_hint, parsed)
                    if history:
                        # The source's history record is a stronger identifier than
                        # a generic folder hint (for example an anime under a TV root).
                        title = str(history.get("title") or title)
                        media_type = str(history.get("media_type") or "").lower()
                        cat = "anime" if history["source"] == "wit" or media_type == "anime" else ("movie" if media_type == "movie" else "tv")
                    identity, display_path = _folder_identity(scan_root, current_dir, title, identity_folder)
                    discovered_paths.add(full_path)
                    key = f"{cat}:{identity.casefold()}:{_normal_title(title)}"
                    show = discovered.setdefault(key, {
                        "category": cat, "title": title, "folder_path": identity,
                        "display_path": display_path, "episodes": {}, "total_size": 0,
                        "history": history,
                    })
                    # Keep one database record per actual file. If the same file is
                    # encountered through overlapping configured roots, it is skipped.
                    # Each Witanime page represents one season-specific anime
                    # page; its episode numbering is local to that page. Keep
                    # its episodes under logical Season 1 just like the detail
                    # timeline, even if the page title contains "Season 4".
                    episode_season = 1 if history and history.get("source") == "wit" else int(parsed.get("season") or 1)
                    show["episodes"][full_path] = {
                        "season": episode_season,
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

                # When the configured download roots change, drop only stale
                # Library index records outside the new roots. This never touches
                # video files, History, Watchlist, or any user settings.
                if prune_outside_roots:
                    for old_item in conn.execute("SELECT id, folder_path, title, history_source, history_show_id, is_demo FROM library_items").fetchall():
                        if int(old_item["is_demo"] or 0):
                            continue
                        identity = str(old_item["folder_path"] or "").split("::flat::", 1)[0]
                        if not any(_path_is_within(identity, root) for root in scanned_roots):
                            stale_id = int(old_item["id"])
                            history = self._history_for_item(dict(old_item), history_groups)
                            if history:
                                conn.execute("DELETE FROM library_episodes WHERE item_id = ?", (stale_id,))
                                conn.execute("UPDATE library_items SET downloaded_episodes=0, total_episodes=?, total_size=0, "
                                             "status='complete', history_source=?, history_show_id=?, poster_url=CASE WHEN poster_url='' THEN ? ELSE poster_url END, "
                                             "added_at=CASE WHEN added_at>0 THEN added_at ELSE ? END WHERE id=?",
                                             (sum(len(v) for v in history["episode_by_season"].values()), history["source"],
                                              history["show_id"], history["poster_url"], history["added_at"], stale_id))
                            else:
                                conn.execute("DELETE FROM library_episode_metadata WHERE item_id = ?", (stale_id,))
                                conn.execute("DELETE FROM library_episodes WHERE item_id = ?", (stale_id,))
                                conn.execute("DELETE FROM library_items WHERE id = ?", (stale_id,))

                # Old scanner versions could leave empty/incorrectly grouped cards.
                # Include legacy item records whose folder identity belongs to a
                # scanned root, even when their episode rows have since moved.
                for old_item in conn.execute("SELECT id, folder_path FROM library_items").fetchall():
                    display_path = str(old_item["folder_path"] or "").split("::flat::", 1)[0]
                    if any(_path_is_within(display_path, scan_root) for scan_root in scanned_roots):
                        affected_item_ids.add(int(old_item["id"]))

                for show in discovered.values():
                    episodes = list(show["episodes"].values())
                    history = show.get("history") or {}
                    expected_from_history = sum(len(v) for v in history.get("episode_by_season", {}).values()) if history else 0
                    conn.execute(
                        """INSERT INTO library_items (
                               category, title, folder_path, poster_url, total_episodes, downloaded_episodes,
                               total_size, status, last_scanned, added_at, history_source, history_show_id
                           ) VALUES (?, ?, ?, ?, ?, ?, ?, 'incomplete', ?, ?, ?, ?)
                           ON CONFLICT(folder_path) DO UPDATE SET
                               title = excluded.title,
                               category = CASE WHEN COALESCE(library_items.category_override, '') <> ''
                                               THEN library_items.category_override ELSE excluded.category END,
                               poster_url = CASE WHEN COALESCE(excluded.poster_url, '') <> '' THEN excluded.poster_url ELSE library_items.poster_url END,
                               total_episodes = excluded.total_episodes,
                               downloaded_episodes = excluded.downloaded_episodes,
                               total_size = excluded.total_size, last_scanned = excluded.last_scanned,
                               added_at = CASE WHEN COALESCE(library_items.added_at, 0) > 0 THEN library_items.added_at ELSE excluded.added_at END,
                               history_source = CASE WHEN excluded.history_source <> '' THEN excluded.history_source ELSE library_items.history_source END,
                               history_show_id = CASE WHEN excluded.history_show_id <> '' THEN excluded.history_show_id ELSE library_items.history_show_id END;""",
                        (show["category"], show["title"], show["folder_path"], history.get("poster_url", ""),
                         len(episodes), len(episodes), show["total_size"], now,
                         history.get("added_at") or now, history.get("source", ""), history.get("show_id", "")),
                    )
                    row = conn.execute("SELECT id, history_source, anime_tmdb_season FROM library_items WHERE folder_path = ?", (show["folder_path"],)).fetchone()
                    if not row:
                        continue
                    item_id = int(row["id"])
                    mapped_wit_season = max(1, int(row["anime_tmdb_season"] or 1)) if str(row["history_source"] or "") == "wit" else 1
                    for episode in episodes:
                        file_season = mapped_wit_season if str(row["history_source"] or "") == "wit" else int(episode["season"] or 1)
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
                            (item_id, file_season, episode["episode"], episode["episode_end"],
                             episode["title"], episode["file_path"], episode["file_size"], episode["container"]),
                        )

                for stale_id in affected_item_ids:
                    stale = conn.execute("SELECT * FROM library_items WHERE id = ?", (stale_id,)).fetchone()
                    if not stale:
                        continue
                    has_files = conn.execute("SELECT 1 FROM library_episodes WHERE item_id = ? LIMIT 1", (stale_id,)).fetchone()
                    if has_files:
                        continue
                    history = self._history_for_item(dict(stale), history_groups)
                    if history:
                        history_count = sum(len(values) for values in history["episode_by_season"].values())
                        conn.execute("UPDATE library_items SET downloaded_episodes=0, total_episodes=?, total_size=0, "
                                     "status='complete', history_source=?, history_show_id=?, "
                                     "poster_url=CASE WHEN COALESCE(poster_url, '')='' THEN ? ELSE poster_url END, "
                                     "added_at=CASE WHEN COALESCE(added_at, 0)>0 THEN added_at ELSE ? END, last_scanned=? WHERE id=?",
                                     (history_count, history["source"], history["show_id"], history["poster_url"],
                                      history["added_at"] or now, now, stale_id))
                    else:
                        conn.execute("DELETE FROM library_items WHERE id = ?", (stale_id,))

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
