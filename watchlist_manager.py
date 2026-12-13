"""
watchlist_manager.py - Watchlist tracking and automatic new episode detection.

Handles:
  - Persistent watchlist storage in SQLite.
  - Per-show configuration (auto_check, auto_queue, quality preference, audio preference).
  - Episode checks for WitAnime and 111477.
  - Rate limit respect (checks cooldown.py before network requests).
  - Notification generation when new episodes are found.
  - Automatic queueing into QueueManager when auto_queue is enabled.
"""
import json
import logging
import os
import threading
import time
from pathlib import Path
from urllib.parse import urlparse, quote
from typing import Dict, List, Optional, Any, Callable

import cooldown
import db
from queue_manager import QueueManager

logger = logging.getLogger("watchlist_manager")


class WatchlistManager:
    def __init__(self, queue_mgr: Optional[QueueManager] = None, db_path=None, check_interval_sec: int = 1800):
        self.queue_mgr = queue_mgr
        self.db_path = db_path
        self.check_interval_sec = check_interval_sec
        self.lock = threading.RLock()
        self.running = False
        self._stop_event = threading.Event()
        self._worker_thread: Optional[threading.Thread] = None

    def start_auto_checker(self):
        with self.lock:
            if not self.running:
                self.running = True
                self._stop_event.clear()
                self._worker_thread = threading.Thread(target=self._auto_check_loop, daemon=True, name="WatchlistChecker")
                self._worker_thread.start()

    def stop_auto_checker(self):
        self._stop_event.set()
        with self.lock:
            self.running = False

    # -------------------------------------------------------------------------
    # Watchlist CRUD
    # -------------------------------------------------------------------------
    def add_show(self, item: Dict[str, Any]) -> int:
        """
        Add a show to the watchlist.
        Required: source ('wit' or 'idx'), source_id (slug or link), title.
        Optional: media_type, poster_url, auto_check, auto_queue, quality_pref, audio_pref, known_episodes.
        """
        now = time.time()
        source = item.get("source", "wit")
        raw_url = str(item.get("url") or "").strip()
        source_id = str(item.get("source_id") or raw_url).strip()
        media_type = str(item.get("media_type") or "anime").strip().lower()
        # The current UI sends WitAnime's first episode watch URL. Store the
        # stable show slug because load_anime() expects a slug, not an episode URL.
        if source == "wit" and raw_url:
            parsed = urlparse(raw_url)
            parts = [part for part in parsed.path.split("/") if part]
            if len(parts) >= 2 and parts[0].lower() in {"watch", "anime", "movie"}:
                route = parts[0].lower()
                source_id = parts[1]
                if route == "movie":
                    media_type = "movie"
                elif route in {"watch", "anime"}:
                    media_type = "anime"
        title = item.get("title", "Untitled")
        poster_url = item.get("poster_url", "")
        auto_check = 1 if item.get("auto_check", True) else 0
        auto_queue = 1 if item.get("auto_queue", False) else 0
        quality_pref = item.get("quality_pref", "")
        audio_pref = item.get("audio_pref", "")
        known_eps = list(item.get("known_episodes") or [])
        # On first follow, the latest episodes already listed on the show's
        # page are the baseline, not fresh notifications. Only WitAnime's
        # absolute episode numbering can safely be expanded this way.
        if not known_eps and source == "wit":
            try:
                latest = max(0, int(item.get("latest_episode") or 0))
            except (TypeError, ValueError):
                latest = 0
            if latest:
                known_eps = [str(number) for number in range(1, latest + 1)]
        known_json = json.dumps(known_eps, ensure_ascii=False)
        try:
            last_ep = str(max((int(ep) for ep in known_eps), default=0) or "")
        except (TypeError, ValueError):
            last_ep = str(known_eps[-1]) if known_eps else ""

        with db._write_lock:
            conn = db.get_connection(self.db_path)
            try:
                cur = conn.execute(
                    """
                    INSERT INTO watchlist (
                        source, source_id, media_type, title, poster_url,
                        auto_check, auto_queue, quality_pref, audio_pref,
                        last_checked, last_episode, known_episodes_json, new_episodes_json,
                        check_status, check_error, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '[]', 'ok', '', ?)
                    ON CONFLICT(source, source_id) DO UPDATE SET
                        title = excluded.title,
                        poster_url = CASE WHEN excluded.poster_url != '' THEN excluded.poster_url ELSE watchlist.poster_url END,
                        auto_check = excluded.auto_check,
                        auto_queue = excluded.auto_queue,
                        quality_pref = excluded.quality_pref,
                        audio_pref = excluded.audio_pref;
                    """,
                    (source, source_id, media_type, title, poster_url,
                     auto_check, auto_queue, quality_pref, audio_pref,
                     now, last_ep, known_json, now)
                )
                show_id = cur.lastrowid
                conn.commit()
                return show_id
            finally:
                conn.close()

    def remove_show(self, show_id: int) -> bool:
        with db._write_lock:
            conn = db.get_connection(self.db_path)
            try:
                cur = conn.execute("DELETE FROM watchlist WHERE id = ?;", (show_id,))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    @staticmethod
    def _decorate_row(d: Dict[str, Any]) -> Dict[str, Any]:
        try:
            d["known_episodes"] = json.loads(d.pop("known_episodes_json") or "[]")
        except Exception:
            d["known_episodes"] = []
        try:
            d["new_episodes"] = json.loads(d.pop("new_episodes_json") or "[]")
        except Exception:
            d["new_episodes"] = []
        d["has_new"] = bool(d["new_episodes"])
        d["latest_episode"] = d.get("last_episode") or ""
        numeric = []
        for episode in list(d["known_episodes"]) + list(d["new_episodes"]):
            try:
                numeric.append(int(episode))
            except (TypeError, ValueError):
                continue
        if numeric:
            d["latest_episode"] = str(max(numeric))
        source_id = str(d.get("source_id") or "")
        if d.get("source") == "wit":
            import wit_search
            kind = "movie" if str(d.get("media_type") or "").lower() == "movie" else "anime"
            d["url"] = f"{wit_search.BASE}/{kind}/{quote(source_id, safe='')}" if source_id else ""
        else:
            d["url"] = source_id
        return d

    def get_all(self) -> List[Dict[str, Any]]:
        conn = db.get_connection(self.db_path)
        try:
            cur = conn.execute("SELECT * FROM watchlist ORDER BY title ASC;")
            rows = []
            for r in cur.fetchall():
                rows.append(self._decorate_row(dict(r)))
            return rows
        finally:
            conn.close()

    def get_show(self, show_id: int) -> Optional[Dict[str, Any]]:
        conn = db.get_connection(self.db_path)
        try:
            cur = conn.execute("SELECT * FROM watchlist WHERE id = ?;", (show_id,))
            row = cur.fetchone()
            if not row:
                return None
            return self._decorate_row(dict(row))
        finally:
            conn.close()

    def update_settings(self, show_id: int, auto_check: bool, auto_queue: bool, quality_pref: str, audio_pref: str) -> bool:
        with db._write_lock:
            conn = db.get_connection(self.db_path)
            try:
                conn.execute(
                    """
                    UPDATE watchlist
                    SET auto_check = ?, auto_queue = ?, quality_pref = ?, audio_pref = ?
                    WHERE id = ?;
                    """,
                    (1 if auto_check else 0, 1 if auto_queue else 0, quality_pref, audio_pref, show_id)
                )
                conn.commit()
                return True
            finally:
                conn.close()

    def clear_new_episodes(self, show_id: int) -> bool:
        """Mark all new episodes as acknowledged/known."""
        with db._write_lock:
            conn = db.get_connection(self.db_path)
            try:
                cur = conn.execute("SELECT known_episodes_json, new_episodes_json FROM watchlist WHERE id = ?;", (show_id,))
                row = cur.fetchone()
                if not row:
                    return False
                known = json.loads(row[0] or "[]")
                new_eps = json.loads(row[1] or "[]")
                combined = sorted(list(set(known + new_eps)), key=lambda x: int(x) if str(x).isdigit() else str(x))
                last_ep = str(combined[-1]) if combined else ""
                conn.execute(
                    "UPDATE watchlist SET known_episodes_json = ?, new_episodes_json = '[]', last_episode = ? WHERE id = ?;",
                    (json.dumps(combined, ensure_ascii=False), last_ep, show_id)
                )
                conn.commit()
                return True
            finally:
                conn.close()

    # -------------------------------------------------------------------------
    # Detection Engine
    # -------------------------------------------------------------------------
    def check_show(self, show_id: int) -> Dict[str, Any]:
        """Check a single show for new episodes."""
        show = self.get_show(show_id)
        if not show:
            return {"ok": False, "error": "Show not found"}

        source = show["source"]
        source_id = show["source_id"]

        # 1. Rate limit safeguard
        domain = "witanime.site" if source == "wit" else "111477.xyz"
        cd_info = cooldown.cooldown_info(domain)
        if cd_info:
            err = f"Source is currently under cooldown ({cd_info['remaining']}s remaining)"
            self._record_check_result(show_id, "cooldown", err, show["known_episodes"], show["new_episodes"])
            return {"ok": False, "error": err, "cooldown": True}

        # 2. Fetch available episodes from source
        try:
            available_eps = self._fetch_source_episodes(source, source_id, show)
        except Exception as e:
            err = f"Failed to check show: {e}"
            self._record_check_result(show_id, "error", err, show["known_episodes"], show["new_episodes"])
            return {"ok": False, "error": err}

        if not available_eps:
            self._record_check_result(show_id, "attention", "Could not resolve episodes from source", show["known_episodes"], show["new_episodes"])
            return {"ok": False, "error": "No episodes resolved"}

        known = set(str(e) for e in show["known_episodes"])
        existing_new = set(str(e) for e in show["new_episodes"])

        # Detect new episodes not previously known
        found_new = [e for e in available_eps if str(e) not in known and str(e) not in existing_new]

        all_new = list(existing_new.union(set(str(e) for e in found_new)))
        all_new.sort(key=lambda x: int(x) if str(x).isdigit() else str(x))

        self._record_check_result(show_id, "ok", "", show["known_episodes"], all_new)

        # 3. Notification & Auto-Queue
        if found_new:
            self._notify_new_episodes(show, found_new)
            if show["auto_queue"] and self.queue_mgr:
                self._auto_queue_episodes(show, found_new)

        return {
            "ok": True,
            "show_id": show_id,
            "title": show["title"],
            "new_count": len(all_new),
            "has_new": bool(all_new),
            "new_episodes": all_new,
            "latest": available_eps[-1] if available_eps else ""
        }

    def check_all(self) -> Dict[str, Any]:
        """Check all watchlist shows that have auto_check enabled."""
        shows = [s for s in self.get_all() if s["auto_check"]]
        results = []
        for s in shows:
            res = self.check_show(s["id"])
            results.append(res)
            time.sleep(1.0)  # Gentle spacing between source requests
        return {"ok": True, "checked": len(shows), "results": results}

    def _fetch_source_episodes(self, source: str, source_id: str, show_meta: Dict[str, Any]) -> List[str]:
        if source == "wit":
            import wit_search
            # source_id is the slug, e.g. 'solo-leveling'
            kind = show_meta.get("media_type") or "anime"
            data = wit_search.load_anime(kind, source_id)
            episodes = data.get("episodes", [])
            # Return list of episode number strings
            return [str(e) for e in episodes]

        elif source == "idx":
            # For 111477, source_id is the show URL
            # Use cached discovery if available
            import index_core as ic
            from app_backend import SCRIPT_IDX, APP_DIR
            # If we already have listing in plan or can load
            return []

        return []

    def _record_check_result(self, show_id: int, status: str, error: str, known_eps: List[Any], new_eps: List[Any]):
        now = time.time()
        with db._write_lock:
            conn = db.get_connection(self.db_path)
            try:
                conn.execute(
                    """
                    UPDATE watchlist
                    SET last_checked = ?, check_status = ?, check_error = ?,
                        new_episodes_json = ?
                    WHERE id = ?;
                    """,
                    (now, status, error, json.dumps(new_eps, ensure_ascii=False), show_id)
                )
                conn.commit()
            finally:
                conn.close()

    def _notify_new_episodes(self, show: Dict[str, Any], new_eps: List[str]):
        eps_str = ", ".join(new_eps[:5]) + ("..." if len(new_eps) > 5 else "")
        msg = f"New episode{'s' if len(new_eps) > 1 else ''} available for {show['title']}: {eps_str}"
        with db._write_lock:
            conn = db.get_connection(self.db_path)
            try:
                conn.execute(
                    "INSERT INTO notifications (type, title, message, read, created_at) VALUES ('info', ?, ?, 0, ?);",
                    (f"New Episode: {show['title']}", msg, time.time())
                )
                conn.commit()
            finally:
                conn.close()

    def _auto_queue_episodes(self, show: Dict[str, Any], new_eps: List[str]):
        """Queue new episodes into QueueManager automatically."""
        if not self.queue_mgr or not new_eps:
            return

        from app_backend import Settings, DEFAULTS
        st = Settings().snapshot()
        dest_base = Path(st.get("dir", Path.home() / "Downloads" / "WitAnime"))
        out_dir = str(dest_base / show["source_id"])

        for ep in new_eps:
            try:
                ep_num = int(ep)
            except ValueError:
                ep_num = 1
            payload = {
                "url": f"https://witanime.site/watch/{show['source_id']}/{ep_num}",
                "mode": "range",
                "start": ep_num,
                "end": ep_num,
                "quality": show.get("quality_pref") or st.get("quality", "FHD"),
                "allow_lower": True,
                "servers": ",".join(st.get("server_priority", ["mediafire", "workupload", "gofile", "wahmi"])),
                "parallel": 1,
            }
            self.queue_mgr.add({
                "source": "wit",
                "media_type": "anime",
                "title": f"{show['title']} - Ep {ep}",
                "subtitle": f"Auto-queued episode {ep}",
                "poster_url": show.get("poster_url", ""),
                "quality_label": payload["quality"],
                "dest_dir": out_dir,
                "priority": 0,
                "payload": payload
            })

    def _auto_check_loop(self):
        while not self._stop_event.is_set():
            try:
                self.check_all()
            except Exception as e:
                logger.error(f"Error in watchlist auto-check loop: {e}", exc_info=True)
            self._stop_event.wait(self.check_interval_sec)
