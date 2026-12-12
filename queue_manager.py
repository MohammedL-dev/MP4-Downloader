"""
queue_manager.py - Persistent download queue and sequential scheduler for WitAnime Downloader.

Features:
  - Durable persistence in SQLite (survives crashes, restarts, OS reboots).
  - Strict sequential execution (1 active download at a time to prevent browser profile/cookie collisions).
  - Safe operations: Add, Pause, Resume, Cancel, Remove, Retry, Move Up/Down, Set Priority, Clear Completed, Retry All Failed.
  - Crash/interruption recovery on startup (interrupted jobs reset to 'stopped' so they can be resumed).
  - Read-only on removal: never deletes downloaded files from disk.
  - Automatic transition to the next queued item upon job completion.
  - Post-completion hook for Plex / Jellyfin library refresh.
"""
import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional, Any, Callable

import db
from witanime_gui import console_python

logger = logging.getLogger("queue_manager")


class QueueManager:
    def __init__(self, db_path=None, post_complete_hook: Optional[Callable[[Dict[str, Any]], None]] = None,
                 episode_complete_hook: Optional[Callable[[Dict[str, Any], Any, str, Dict[str, Any]], None]] = None,
                 autostart: bool = True):
        self.db_path = db_path
        self.post_complete_hook = post_complete_hook
        self.episode_complete_hook = episode_complete_hook
        self.lock = threading.RLock()
        self.active_item_id: Optional[int] = None
        self.active_tracker = None
        self.active_proc = None
        self.running = False
        self._worker_thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()

        # Recover interrupted jobs from previous application runs
        self._recover_interrupted()

        # Start scheduler loop if requested
        if autostart:
            self.start_scheduler()

    def _recover_interrupted(self):
        """Reset any jobs left in 'running' state from a crash or abrupt shutdown to 'stopped'."""
        with db._write_lock:
            conn = db.get_connection(self.db_path)
            try:
                conn.execute(
                    "UPDATE queue_items SET status = 'stopped', error_text = 'Interrupted by application restart' "
                    "WHERE status = 'running';"
                )
                conn.commit()
            finally:
                conn.close()

    def start_scheduler(self):
        with self.lock:
            if not self.running:
                self.running = True
                self._stop_event.clear()
                self._worker_thread = threading.Thread(target=self._scheduler_loop, daemon=True, name="QueueScheduler")
                self._worker_thread.start()

    def stop_scheduler(self):
        self._stop_event.set()
        with self.lock:
            self.running = False
            if self.active_proc:
                try:
                    self.active_proc.kill()
                except Exception:
                    pass

    # -------------------------------------------------------------------------
    # Queue Management CRUD
    # -------------------------------------------------------------------------
    def add(self, item: Dict[str, Any]) -> int:
        """
        Add a download job to the queue.
        Required in item: source, title, dest_dir, payload.
        Optional: media_type, subtitle, poster_url, quality_label, priority.
        """
        now = time.time()
        media_type = item.get("media_type", "anime")
        source = item.get("source", "wit")
        title = item.get("title", "Untitled")
        subtitle = item.get("subtitle", "")
        poster_url = item.get("poster_url", "")
        quality_label = item.get("quality_label", "")
        dest_dir = str(item.get("dest_dir", ""))
        priority = int(item.get("priority", 0))
        payload_json = json.dumps(item.get("payload", {}), ensure_ascii=False)

        with db._write_lock:
            conn = db.get_connection(self.db_path)
            try:
                # Calculate next order index
                cur = conn.execute("SELECT COALESCE(MAX(order_index), 0) + 1 FROM queue_items;")
                next_order = cur.fetchone()[0]

                cur = conn.execute(
                    """
                    INSERT INTO queue_items (
                        media_type, source, title, subtitle, poster_url, quality_label,
                        dest_dir, status, priority, order_index, payload_json, progress_json,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, '{}', ?, ?)
                    """,
                    (media_type, source, title, subtitle, poster_url, quality_label,
                     dest_dir, priority, next_order, payload_json, now, now)
                )
                item_id = cur.lastrowid
                conn.commit()
                return item_id
            finally:
                conn.close()

    def get_all(self) -> List[Dict[str, Any]]:
        """Return all queue items in display/priority order."""
        conn = db.get_connection(self.db_path)
        try:
            cur = conn.execute(
                """
                SELECT id, media_type, source, title, subtitle, poster_url, quality_label,
                       dest_dir, status, priority, order_index, payload_json, progress_json,
                       error_text, retry_count, created_at, updated_at, completed_at
                FROM queue_items
                ORDER BY
                    CASE status
                        WHEN 'running' THEN 1
                        WHEN 'pending' THEN 2
                        WHEN 'paused' THEN 3
                        WHEN 'needs_attention' THEN 4
                        WHEN 'failed' THEN 5
                        WHEN 'stopped' THEN 6
                        WHEN 'completed' THEN 7
                        ELSE 8
                    END,
                    priority DESC,
                    order_index ASC,
                    id ASC
                """
            )
            rows = []
            for r in cur.fetchall():
                d = dict(r)
                try:
                    d["payload"] = json.loads(d.pop("payload_json") or "{}")
                except Exception:
                    d["payload"] = {}
                try:
                    d["progress"] = json.loads(d.pop("progress_json") or "{}")
                except Exception:
                    d["progress"] = {}
                rows.append(d)
            return rows
        finally:
            conn.close()

    def get_item(self, item_id: int) -> Optional[Dict[str, Any]]:
        conn = db.get_connection(self.db_path)
        try:
            cur = conn.execute("SELECT * FROM queue_items WHERE id = ?;", (item_id,))
            row = cur.fetchone()
            if not row:
                return None
            d = dict(row)
            try:
                d["payload"] = json.loads(d.pop("payload_json") or "{}")
            except Exception:
                d["payload"] = {}
            try:
                d["progress"] = json.loads(d.pop("progress_json") or "{}")
            except Exception:
                d["progress"] = {}
            return d
        finally:
            conn.close()

    def pause(self, item_id: int) -> bool:
        """Pause a pending or active job."""
        with self.lock:
            item = self.get_item(item_id)
            if not item:
                return False
            if item["status"] == "running":
                # Cancel running process and mark paused
                if self.active_proc:
                    try:
                        self.active_proc.kill()
                    except Exception:
                        pass
                self._update_status(item_id, "paused")
                return True
            elif item["status"] == "pending":
                self._update_status(item_id, "paused")
                return True
            return False

    def resume(self, item_id: int) -> bool:
        """Resume a paused or stopped item."""
        with self.lock:
            item = self.get_item(item_id)
            if not item or item["status"] not in ("paused", "stopped"):
                return False
            self._update_status(item_id, "pending")
            return True

    def cancel(self, item_id: int) -> bool:
        """Cancel an active or pending job."""
        with self.lock:
            item = self.get_item(item_id)
            if not item:
                return False
            if item["status"] == "running":
                if self.active_proc:
                    try:
                        self.active_proc.kill()
                    except Exception:
                        pass
            self._update_status(item_id, "stopped")
            return True

    def remove(self, item_id: int) -> bool:
        """
        Remove an item from the queue.
        Preserves all downloaded media files on disk.
        """
        with self.lock:
            item = self.get_item(item_id)
            if not item:
                return False
            if item["status"] == "running":
                if self.active_proc:
                    try:
                        self.active_proc.kill()
                    except Exception:
                        pass
            with db._write_lock:
                conn = db.get_connection(self.db_path)
                try:
                    conn.execute("DELETE FROM queue_items WHERE id = ?;", (item_id,))
                    conn.commit()
                    return True
                finally:
                    conn.close()

    def retry(self, item_id: int) -> bool:
        """Retry a failed or stopped item."""
        with self.lock:
            item = self.get_item(item_id)
            if not item:
                return False
            with db._write_lock:
                conn = db.get_connection(self.db_path)
                try:
                    conn.execute(
                        "UPDATE queue_items SET status = 'pending', retry_count = retry_count + 1, "
                        "error_text = '', updated_at = ? WHERE id = ?;",
                        (time.time(), item_id)
                    )
                    conn.commit()
                    return True
                finally:
                    conn.close()

    def retry_all_failed(self) -> int:
        """Retry all failed, stopped, or needs_attention items."""
        with db._write_lock:
            conn = db.get_connection(self.db_path)
            try:
                cur = conn.execute(
                    "UPDATE queue_items SET status = 'pending', retry_count = retry_count + 1, "
                    "error_text = '', updated_at = ? WHERE status IN ('failed', 'stopped', 'needs_attention');",
                    (time.time(),)
                )
                conn.commit()
                return cur.rowcount
            finally:
                conn.close()

    def clear_completed(self) -> int:
        """Remove all completed items from the queue table."""
        with db._write_lock:
            conn = db.get_connection(self.db_path)
            try:
                cur = conn.execute("DELETE FROM queue_items WHERE status = 'completed';")
                conn.commit()
                return cur.rowcount
            finally:
                conn.close()

    def move(self, item_id: int, direction: str) -> bool:
        """Move item 'up' or 'down' within pending items."""
        with self.lock:
            items = [i for i in self.get_all() if i["status"] == "pending"]
            idx = next((i for i, it in enumerate(items) if it["id"] == item_id), None)
            if idx is None:
                return False
            target_idx = idx - 1 if direction == "up" else idx + 1
            if target_idx < 0 or target_idx >= len(items):
                return False

            item_a = items[idx]
            item_b = items[target_idx]

            # Swap order_index
            with db._write_lock:
                conn = db.get_connection(self.db_path)
                try:
                    conn.execute("UPDATE queue_items SET order_index = ? WHERE id = ?;", (item_b["order_index"], item_a["id"]))
                    conn.execute("UPDATE queue_items SET order_index = ? WHERE id = ?;", (item_a["order_index"], item_b["id"]))
                    conn.commit()
                    return True
                finally:
                    conn.close()

    def set_priority(self, item_id: int, priority: int) -> bool:
        with db._write_lock:
            conn = db.get_connection(self.db_path)
            try:
                conn.execute("UPDATE queue_items SET priority = ?, updated_at = ? WHERE id = ?;",
                             (priority, time.time(), item_id))
                conn.commit()
                return True
            finally:
                conn.close()

    def _update_status(self, item_id: int, status: str, error_text: str = ""):
        with db._write_lock:
            conn = db.get_connection(self.db_path)
            try:
                completed_at = time.time() if status in ("completed", "failed", "stopped") else None
                conn.execute(
                    """
                    UPDATE queue_items
                    SET status = ?, error_text = ?, updated_at = ?, completed_at = COALESCE(?, completed_at)
                    WHERE id = ?;
                    """,
                    (status, error_text, time.time(), completed_at, item_id)
                )
                conn.commit()
            finally:
                conn.close()

    def _update_progress(self, item_id: int, progress: Dict[str, Any]):
        with db._write_lock:
            conn = db.get_connection(self.db_path)
            try:
                conn.execute(
                    "UPDATE queue_items SET progress_json = ?, updated_at = ? WHERE id = ?;",
                    (json.dumps(progress, ensure_ascii=False), time.time(), item_id)
                )
                conn.commit()
            finally:
                conn.close()

    # -------------------------------------------------------------------------
    # Scheduler Loop
    # -------------------------------------------------------------------------
    def _get_next_pending(self) -> Optional[Dict[str, Any]]:
        conn = db.get_connection(self.db_path)
        try:
            cur = conn.execute(
                """
                SELECT id, media_type, source, title, subtitle, poster_url, quality_label,
                       dest_dir, status, priority, order_index, payload_json, progress_json,
                       error_text, retry_count, created_at, updated_at
                FROM queue_items
                WHERE status = 'pending'
                ORDER BY priority DESC, order_index ASC, id ASC
                LIMIT 1;
                """
            )
            row = cur.fetchone()
            if not row:
                return None
            d = dict(row)
            try:
                d["payload"] = json.loads(d.pop("payload_json") or "{}")
            except Exception:
                d["payload"] = {}
            try:
                d["progress"] = json.loads(d.pop("progress_json") or "{}")
            except Exception:
                d["progress"] = {}
            return d
        finally:
            conn.close()

    def _scheduler_loop(self):
        while not self._stop_event.is_set():
            try:
                with self.lock:
                    is_busy = (self.active_proc is not None)
                if not is_busy:
                    next_item = self._get_next_pending()
                    if next_item:
                        self._execute_job(next_item)
            except Exception as e:
                logger.error(f"Error in scheduler loop: {e}", exc_info=True)
            time.sleep(1.0)

    def _execute_job(self, item: Dict[str, Any]):
        """Execute one job sequentially using the appropriate engine."""
        from app_backend import EngineProc, JobTracker, SCRIPT_WIT, SCRIPT_IDX
        import index_core as ic
        from witanime_gui import build_command

        item_id = item["id"]
        source = item["source"]
        payload = item["payload"]
        dest_dir = Path(item["dest_dir"]).expanduser()

        try:
            dest_dir.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            self._update_status(item_id, "failed", f"Cannot create destination folder: {e}")
            return

        self._update_status(item_id, "running")

        # Build command and tracker
        cmd = []
        tracker = None
        if source == "wit":
            url = payload.get("url")
            start = payload.get("start")
            end = payload.get("end")
            quality = payload.get("quality", "FHD")
            servers = payload.get("servers", "mediafire,workupload,gofile,wahmi")
            allow_lower = bool(payload.get("allow_lower", False))
            links_only = bool(payload.get("links_only", False))
            detailed = bool(payload.get("detailed", False))
            browser = payload.get("browser", "auto")
            unzip = bool(payload.get("unzip", True))
            keep_zip = bool(payload.get("keep_zip", False))
            show_browser = bool(payload.get("show_browser", False))
            parallel = int(payload.get("parallel", 3))
            episodes = payload.get("episodes")

            cmd = build_command(
                console_python(), url, start, end, quality, servers, dest_dir,
                allow_lower, links_only, detailed, browser, unzip, keep_zip,
                show_browser, parallel, episodes=episodes
            )
            cmd[2] = str(SCRIPT_WIT)
            tracker = JobTracker("wit", item["title"], quality, dest_dir, links_only=links_only, subtitle=item.get("subtitle", ""))
            import re
            match = re.search(r"/watch/([^/]+)/", str(url or ""), re.I)
            tracker.show_id = match.group(1) if match else str(payload.get("slug") or item["title"])
            tracker.slug = tracker.show_id
            tracker.episodes_list = payload.get("episodes") or []
            tracker.poster_url = str(item.get("poster_url") or payload.get("poster_url") or "")
            tracker.media_type = "anime"

        elif source == "idx":
            plan = payload.get("plan")
            plan_file = dest_dir / f".witdl_plan_{item_id}.json"
            if plan:
                ic.dump_json(plan_file, plan)
            else:
                plan_file = payload.get("plan_file")

            browser = payload.get("browser", "auto")
            links_only = bool(payload.get("links_only", False))
            detailed = bool(payload.get("detailed", False))
            show_browser = bool(payload.get("show_browser", False))

            cmd = [console_python(), "-u", str(SCRIPT_IDX), "--download", str(plan_file), "--out", str(dest_dir),
                   "--browser", browser]
            if links_only:
                cmd.append("--links-only")
            if detailed:
                cmd.append("--detailed-log")
            if show_browser:
                cmd.append("--show-browser")

            items = (plan or {}).get("items", [])
            eps = []
            for it in items:
                from app_backend import ep_tag
                tag = ep_tag(it)
                eps.append({"id": tag, "label": tag, "size": it.get("size"), "title": it.get("title", "")})

            tracker = JobTracker("idx", item["title"], item.get("quality_label", ""), dest_dir, eps, links_only,
                                 subtitle=item.get("subtitle", ""))
            tracker.items_list = items
            tracker.show_id = str((plan or {}).get("show_id") or (plan or {}).get("url") or item["title"])
            tracker.poster_url = str(item.get("poster_url") or payload.get("poster_url") or "")
            tracker.media_type = item.get("media_type") or "tv"

        if not cmd or not tracker:
            self._update_status(item_id, "failed", "Unsupported job configuration")
            return

        if self.episode_complete_hook:
            tracker.on_episode_complete = lambda ep_id, ep: self.episode_complete_hook(item, tracker, ep_id, ep)

        with self.lock:
            self.active_item_id = item_id
            self.active_tracker = tracker

        def on_exit(code, killed):
            tracker.finish(code, stopped=killed)
            snap = tracker.snapshot()
            final_status = tracker.status
            err_msg = ""
            if tracker.error:
                err_msg = tracker.error.get("friendly") or tracker.error.get("technical") or ""
            elif code not in (0, None) and not killed:
                err_msg = f"Process exited with error code {code}"

            with self.lock:
                self.active_proc = None
                self.active_tracker = None
                self.active_item_id = None

            self._update_progress(item_id, snap)
            self._update_status(item_id, final_status, err_msg)

            # Trigger media server refresh if successful
            if final_status == "completed" and self.post_complete_hook:
                try:
                    self.post_complete_hook(item)
                except Exception as ex:
                    logger.warning(f"Post-complete hook failed: {ex}")

        # Sync progress periodically to DB
        def sync_progress():
            while True:
                with self.lock:
                    if self.active_item_id != item_id or self.active_proc is None:
                        break
                    tr = self.active_tracker
                if tr:
                    snap = tr.snapshot()
                    self._update_progress(item_id, snap)
                time.sleep(1.5)

        threading.Thread(target=sync_progress, daemon=True).start()

        try:
            self.active_proc = EngineProc(cmd, tracker.feed_line, tracker.feed_progress, on_exit)
        except Exception as e:
            with self.lock:
                self.active_proc = None
                self.active_tracker = None
                self.active_item_id = None
            self._update_status(item_id, "failed", f"Failed to start engine: {e}")
