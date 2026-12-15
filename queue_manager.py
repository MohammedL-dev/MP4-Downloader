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
import re
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional, Any, Callable

import db
from witanime_gui import console_python

logger = logging.getLogger("queue_manager")

# ---- State machine -------------------------------------------------------------------------------------------------
# pending (shown as "Queued") -> running -> completed | failed
#   running/pending -> paused -> pending (resume)
#   any not-yet-finished state -> cancelled (the user's choice; the entry stays so it can be retried or removed)
#   failed | cancelled | stopped | needs_attention -> pending (retry)
# 'stopped' is kept only for entries interrupted by an application restart (older versions also wrote it for Cancel).
# Removing an entry never touches downloaded files.
ACTIVE_STATES = ("pending", "running", "paused")
FINISHED_STATES = ("completed", "failed", "cancelled")
TRANSITIONS = {
    "pause": ("pending", "running"),
    "resume": ("paused", "stopped"),
    "cancel": ("pending", "running", "paused", "stopped", "needs_attention"),
    "retry": ("failed", "cancelled", "stopped", "needs_attention"),
}
ACTION_WORDS = {"pause": "paused", "resume": "resumed", "cancel": "cancelled", "retry": "retried"}
STATUS_WORDS = {"pending": "queued", "running": "downloading", "paused": "paused", "stopped": "interrupted",
                "needs_attention": "waiting for you", "failed": "failed", "cancelled": "cancelled",
                "completed": "finished"}
DEFAULT_WIT_SERVERS = ("mediafire", "workupload", "gofile", "wahmi")


class PayloadError(ValueError):
    """A queued job's saved options cannot be turned into an engine command. str(e) is shown to the user."""


def wit_servers_csv(payload):
    """The comma list the WitAnime engine expects, from whatever the caller saved.

    The Download screen and the Library save `servers` as {server: enabled} plus `priority` (an ordered list); the
    Watchlist saves a ready comma string. Passing the dict straight to the engine made subprocess.Popen raise TypeError
    and every such job failed within a second, before any browser opened."""
    raw = payload.get("servers")
    priority = [x for x in (payload.get("priority") or []) if isinstance(x, str)]
    if raw is None:
        names = list(DEFAULT_WIT_SERVERS)
    elif isinstance(raw, str):
        names = [x.strip() for x in raw.split(",") if x.strip()]
    elif isinstance(raw, dict):
        order = priority + [k for k in raw if k not in priority]
        names = [k for k in order if raw.get(k)]
    elif isinstance(raw, (list, tuple)):
        names = [str(x).strip() for x in raw if str(x).strip()]
    else:
        raise PayloadError("The saved download servers are in an unknown format. Remove this entry and add it again.")
    names = [n for n in names if re.fullmatch(r"[A-Za-z0-9_-]+", n)]
    if not names:
        raise PayloadError("No download server is turned on. Turn one on in Settings, then retry.")
    return ",".join(names)


def _opt_int(value, field, minimum=1):
    if value is None or value == "":
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise PayloadError(f"The saved '{field}' value is not a whole number.")
    if number < minimum:
        raise PayloadError(f"The saved '{field}' value must be at least {minimum}.")
    return number


def wit_engine_options(payload):
    """Validated, correctly typed WitAnime engine options from a queue payload (raises PayloadError)."""
    url = str(payload.get("url") or "").strip()
    if not url:
        raise PayloadError("This entry has no WitAnime episode link. Remove it and add the show again.")
    episodes = payload.get("episodes")
    if episodes:
        try:
            episodes = sorted({int(x) for x in episodes if int(x) >= 1})
        except (TypeError, ValueError):
            raise PayloadError("The saved episode list is invalid.")
    return {
        "url": url,
        "start": _opt_int(payload.get("start"), "start"),
        "end": _opt_int(payload.get("end"), "end"),
        "quality": str(payload.get("quality") or "FHD"),
        "servers": wit_servers_csv(payload),
        "allow_lower": bool(payload.get("allow_lower")),
        "links_only": bool(payload.get("links_only")),
        "detailed": bool(payload.get("detailed")),
        "browser": str(payload.get("browser") or "auto"),
        "unzip": bool(payload.get("unzip", True)),
        "keep_zip": bool(payload.get("keep_zip")),
        "show_browser": bool(payload.get("show_browser")),
        "parallel": max(1, min(8, _opt_int(payload.get("parallel"), "parallel") or 3)),
        "episodes": episodes or None,
    }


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
        # What the user asked for while a process was running (pause/cancel kill it; the exit handler must record the
        # user's choice, not "stopped"/"failed").
        self._intents: Dict[int, str] = {}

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

    def add_unique(self, item: Dict[str, Any], dedupe_key: str) -> tuple[int, bool]:
        """Add a job unless the same Library selection is already active in the queue.

        The check and insert share the database write lock, so a rapid double-click
        cannot create two pending copies. Completed and failed jobs are deliberately
        excluded: users may legitimately download the same episodes again later.
        Returns ``(queue_item_id, created)``.
        """
        key = str(dedupe_key or "").strip()
        if not key:
            return self.add(item), True

        now = time.time()
        media_type = item.get("media_type", "anime")
        source = item.get("source", "wit")
        title = item.get("title", "Untitled")
        subtitle = item.get("subtitle", "")
        poster_url = item.get("poster_url", "")
        quality_label = item.get("quality_label", "")
        dest_dir = str(item.get("dest_dir", ""))
        priority = int(item.get("priority", 0))
        payload = dict(item.get("payload") or {})
        payload["_library_dedupe_key"] = key
        payload_json = json.dumps(payload, ensure_ascii=False)

        with db._write_lock:
            conn = db.get_connection(self.db_path)
            try:
                existing = conn.execute(
                    "SELECT id, payload_json FROM queue_items "
                    "WHERE source=? AND dest_dir=? AND status IN "
                    "('pending','running','paused','stopped','needs_attention') "
                    "ORDER BY id DESC",
                    (source, dest_dir),
                ).fetchall()
                for row in existing:
                    try:
                        old_payload = json.loads(row["payload_json"] or "{}")
                    except (TypeError, ValueError):
                        old_payload = {}
                    if old_payload.get("_library_dedupe_key") == key:
                        return int(row["id"]), False

                next_order = conn.execute(
                    "SELECT COALESCE(MAX(order_index), 0) + 1 FROM queue_items"
                ).fetchone()[0]
                cur = conn.execute(
                    """INSERT INTO queue_items (
                           media_type, source, title, subtitle, poster_url, quality_label,
                           dest_dir, status, priority, order_index, payload_json, progress_json,
                           created_at, updated_at
                       ) VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, '{}', ?, ?)""",
                    (media_type, source, title, subtitle, poster_url, quality_label,
                     dest_dir, priority, next_order, payload_json, now, now),
                )
                conn.commit()
                return int(cur.lastrowid), True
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
                        WHEN 'cancelled' THEN 7
                        WHEN 'completed' THEN 8
                        ELSE 9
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

    def _kill_active(self, item_id: int):
        with self.lock:
            proc = self.active_proc if self.active_item_id == item_id else None
        if proc:
            try:
                proc.kill()
            except Exception:
                pass

    def can(self, action: str, item_id: int):
        """-> (allowed, message). The message explains a refusal in words the user can act on."""
        item = self.get_item(item_id)
        if not item:
            return False, "This queue entry no longer exists."
        status = item["status"]
        if status in TRANSITIONS.get(action, ()):
            return True, ""
        return False, f"This download is {STATUS_WORDS.get(status, status)}, so it cannot be {ACTION_WORDS.get(action, action)}."

    def pause(self, item_id: int) -> bool:
        """Pause a queued or running job (a running one is stopped and keeps its finished episodes)."""
        with self.lock:
            ok, _ = self.can("pause", item_id)
            if not ok:
                return False
            item = self.get_item(item_id)
            if item["status"] == "running":
                self._intents[item_id] = "paused"
                self._kill_active(item_id)
            self._update_status(item_id, "paused")
            return True

    def resume(self, item_id: int) -> bool:
        """Put a paused or interrupted item back in line."""
        with self.lock:
            ok, _ = self.can("resume", item_id)
            if not ok:
                return False
            self._intents.pop(item_id, None)
            self._update_status(item_id, "pending")
            return True

    def cancel(self, item_id: int) -> bool:
        """Cancel an unfinished job. The entry stays (status 'cancelled') so it can be retried or removed."""
        with self.lock:
            ok, _ = self.can("cancel", item_id)
            if not ok:
                return False
            item = self.get_item(item_id)
            if item["status"] == "running":
                self._intents[item_id] = "cancelled"
                self._kill_active(item_id)
            self._update_status(item_id, "cancelled")
            return True

    def remove(self, item_id: int) -> bool:
        """
        Remove an item from the queue (the entry only).
        Preserves all downloaded media files on disk.
        """
        with self.lock:
            item = self.get_item(item_id)
            if not item:
                return False
            if item["status"] == "running":
                self._intents[item_id] = "removed"
                self._kill_active(item_id)
            with db._write_lock:
                conn = db.get_connection(self.db_path)
                try:
                    conn.execute("DELETE FROM queue_items WHERE id = ?;", (item_id,))
                    conn.commit()
                    return True
                finally:
                    conn.close()

    def retry(self, item_id: int) -> bool:
        """Put a failed, cancelled or interrupted item back in line."""
        with self.lock:
            ok, _ = self.can("retry", item_id)
            if not ok:
                return False
            self._intents.pop(item_id, None)
            with db._write_lock:
                conn = db.get_connection(self.db_path)
                try:
                    conn.execute(
                        "UPDATE queue_items SET status = 'pending', retry_count = retry_count + 1, "
                        "error_text = '', completed_at = NULL, updated_at = ? WHERE id = ?;",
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
                    "error_text = '', completed_at = NULL, updated_at = ? WHERE status IN ('failed', 'stopped', 'needs_attention');",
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

    def clear_finished(self, include_failed: bool = False) -> int:
        """Remove finished entries - completed and cancelled (and failed when asked) - from the queue table only."""
        states = ["completed", "cancelled"] + (["failed"] if include_failed else [])
        marks = ",".join("?" for _ in states)
        with db._write_lock:
            conn = db.get_connection(self.db_path)
            try:
                cur = conn.execute(f"DELETE FROM queue_items WHERE status IN ({marks});", states)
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
                completed_at = time.time() if status in ("completed", "failed", "stopped", "cancelled") else None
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
                        try:
                            self._execute_job(next_item)
                        except Exception as job_ex:
                            # Do not leave the item marked 'running' with nothing behind it.
                            logger.error(f"Queue job {next_item.get('id')} crashed: {job_ex}", exc_info=True)
                            self._update_status(next_item["id"], "failed", f"The download could not start: {job_ex}")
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
            try:
                opt = wit_engine_options(payload)
            except PayloadError as exc:
                self._update_status(item_id, "failed", str(exc))
                return
            url = opt["url"]
            cmd = build_command(
                console_python(), url, opt["start"], opt["end"], opt["quality"], opt["servers"], dest_dir,
                opt["allow_lower"], opt["links_only"], opt["detailed"], opt["browser"], opt["unzip"], opt["keep_zip"],
                opt["show_browser"], opt["parallel"], episodes=opt["episodes"]
            )
            cmd[2] = str(SCRIPT_WIT)
            tracker = JobTracker("wit", item["title"], opt["quality"], dest_dir, links_only=opt["links_only"],
                                 subtitle=item.get("subtitle", ""))
            match = re.search(r"/watch/([^/]+)/", str(url or ""), re.I)
            tracker.show_id = match.group(1) if match else str(payload.get("slug") or item["title"])
            tracker.slug = tracker.show_id
            tracker.episodes_list = opt["episodes"] or []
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
            try:
                _on_exit_inner(code, killed)
            except Exception as ex:
                logger.error("Queue exit handler failed for item %s: %s", item_id, ex, exc_info=True)
            finally:
                # Whatever happened above, free the slot so the next pending item can start.
                with self.lock:
                    if self.active_item_id == item_id:
                        self.active_proc = None
                        self.active_tracker = None
                        self.active_item_id = None

        def _on_exit_inner(code, killed):
            tracker.finish(code, stopped=killed)
            snap = tracker.snapshot()
            final_status = tracker.status
            err_msg = ""
            if tracker.error:
                err_msg = tracker.error.get("friendly") or tracker.error.get("technical") or ""
            elif code not in (0, None) and not killed:
                tail = [str(line).strip() for _n, line in (snap.get("log") or [])[-4:] if str(line).strip()]
                err_msg = f"The downloader stopped unexpectedly (exit code {code})." + (f" Last output: {' | '.join(tail)}" if tail else "")

            with self.lock:
                intent = self._intents.pop(item_id, None)
                self.active_proc = None
                self.active_tracker = None
                self.active_item_id = None

            if intent == "removed":
                return                                   # the entry is gone; nothing to record
            if intent in ("paused", "cancelled"):
                final_status, err_msg = intent, ""       # the user's choice wins over what the dying process reported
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

        try:
            # Assign under the lock: the exit handler also takes it, so a process that dies instantly cannot clear
            # active_proc BEFORE this assignment and leave a dead process marked as running (which blocked the queue).
            with self.lock:
                self.active_proc = EngineProc(cmd, tracker.feed_line, tracker.feed_progress, on_exit)
        except Exception as e:
            with self.lock:
                self.active_proc = None
                self.active_tracker = None
                self.active_item_id = None
            self._update_status(item_id, "failed", f"Could not start the downloader: {e}")
            return
        threading.Thread(target=sync_progress, daemon=True, name="QueueProgressSync").start()
