"""
db.py - SQLite storage engine for WitAnime Downloader.
Manages the persistent download queue, watchlist, scanned media library,
and in-app notifications with WAL mode and schema migrations.
"""
import json
import os
import sqlite3
import threading
import time
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
DB_PATH = Path(os.environ.get("WITDL_DB") or (APP_DIR / "witanime_media.db"))

_local = threading.local()
_write_lock = threading.Lock()


def get_connection(db_path=None) -> sqlite3.Connection:
    target = Path(db_path) if db_path else DB_PATH
    # In SQLite, WAL mode allows concurrent readers and 1 writer
    conn = sqlite3.connect(str(target), timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


SCHEMA_VERSION = 3

MIGRATIONS = {
    1: """
    CREATE TABLE IF NOT EXISTS schema_migrations (
        version INTEGER PRIMARY KEY,
        applied_at REAL
    );

    CREATE TABLE IF NOT EXISTS queue_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        media_type TEXT DEFAULT 'anime',
        source TEXT NOT NULL,
        title TEXT NOT NULL,
        subtitle TEXT DEFAULT '',
        poster_url TEXT DEFAULT '',
        quality_label TEXT DEFAULT '',
        dest_dir TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending',
        priority INTEGER DEFAULT 0,
        order_index INTEGER DEFAULT 0,
        payload_json TEXT NOT NULL DEFAULT '{}',
        progress_json TEXT NOT NULL DEFAULT '{}',
        error_text TEXT DEFAULT '',
        retry_count INTEGER DEFAULT 0,
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL,
        completed_at REAL
    );
    CREATE INDEX IF NOT EXISTS idx_queue_status_order ON queue_items(status, priority DESC, order_index ASC);

    CREATE TABLE IF NOT EXISTS watchlist (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        source TEXT NOT NULL,
        source_id TEXT NOT NULL,
        media_type TEXT DEFAULT 'anime',
        title TEXT NOT NULL,
        poster_url TEXT DEFAULT '',
        auto_check INTEGER DEFAULT 1,
        auto_queue INTEGER DEFAULT 0,
        quality_pref TEXT DEFAULT '',
        audio_pref TEXT DEFAULT '',
        last_checked REAL DEFAULT 0,
        last_episode TEXT DEFAULT '',
        known_episodes_json TEXT DEFAULT '[]',
        new_episodes_json TEXT DEFAULT '[]',
        check_status TEXT DEFAULT 'ok',
        check_error TEXT DEFAULT '',
        created_at REAL NOT NULL,
        UNIQUE(source, source_id)
    );

    CREATE TABLE IF NOT EXISTS library_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        category TEXT NOT NULL,
        title TEXT NOT NULL,
        folder_path TEXT NOT NULL UNIQUE,
        poster_url TEXT DEFAULT '',
        year INTEGER DEFAULT 0,
        tmdb_id INTEGER DEFAULT 0,
        total_episodes INTEGER DEFAULT 0,
        downloaded_episodes INTEGER DEFAULT 0,
        total_size INTEGER DEFAULT 0,
        status TEXT DEFAULT 'incomplete',
        last_scanned REAL NOT NULL
    );

    CREATE TABLE IF NOT EXISTS library_episodes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        item_id INTEGER NOT NULL,
        season INTEGER DEFAULT 1,
        episode INTEGER NOT NULL,
        episode_end INTEGER,
        title TEXT DEFAULT '',
        file_path TEXT NOT NULL UNIQUE,
        file_size INTEGER DEFAULT 0,
        container TEXT DEFAULT '',
        subtitles_json TEXT DEFAULT '[]',
        FOREIGN KEY (item_id) REFERENCES library_items(id) ON DELETE CASCADE
    );
    CREATE INDEX IF NOT EXISTS idx_lib_ep_item ON library_episodes(item_id, season, episode);

    CREATE TABLE IF NOT EXISTS notifications (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        type TEXT NOT NULL DEFAULT 'info',
        title TEXT NOT NULL,
        message TEXT NOT NULL,
        read INTEGER DEFAULT 0,
        created_at REAL NOT NULL
    );
    """,
    2: """
    CREATE TABLE IF NOT EXISTS download_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        source TEXT NOT NULL,
        show_id TEXT NOT NULL,
        show_title TEXT NOT NULL,
        season INTEGER DEFAULT 1,
        episode INTEGER NOT NULL,
        episode_end INTEGER,
        episode_key TEXT NOT NULL,
        file_path TEXT DEFAULT '',
        downloaded_at REAL NOT NULL,
        UNIQUE(source, show_id, episode_key)
    );
    CREATE INDEX IF NOT EXISTS idx_dl_history_lookup ON download_history(source, show_id);
    """,
    3: """
    ALTER TABLE download_history ADD COLUMN poster_url TEXT DEFAULT '';
    ALTER TABLE download_history ADD COLUMN media_type TEXT DEFAULT '';
    UPDATE download_history SET media_type = CASE WHEN source = 'wit' THEN 'anime' ELSE 'tv' END
      WHERE media_type IS NULL OR media_type = '';
    """
}


def init_db(db_path=None):
    """Run migrations up to current SCHEMA_VERSION."""
    with _write_lock:
        conn = get_connection(db_path)
        try:
            conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, applied_at REAL);")
            cur = conn.execute("SELECT version FROM schema_migrations ORDER BY version ASC;")
            applied = {r[0] for r in cur.fetchall()}
            for v in range(1, SCHEMA_VERSION + 1):
                if v not in applied and v in MIGRATIONS:
                    conn.executescript(MIGRATIONS[v])
                    conn.execute("INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?);", (v, time.time()))
            conn.commit()
        finally:
            conn.close()


def record_download(source: str, show_id: str, show_title: str, season: int, episode: int,
                    episode_key: str, file_path: str = "", episode_end: int = None,
                    db_path=None, poster_url: str = "", media_type: str = "") -> bool:
    """Record an episode download into persistent history. Survives file deletion."""
    with _write_lock:
        conn = get_connection(db_path)
        try:
            conn.execute("""
                INSERT INTO download_history (source, show_id, show_title, season, episode, episode_end, episode_key, file_path, downloaded_at, poster_url, media_type)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(source, show_id, episode_key) DO UPDATE SET
                    file_path = excluded.file_path,
                    downloaded_at = excluded.downloaded_at,
                    poster_url = CASE WHEN excluded.poster_url != '' THEN excluded.poster_url ELSE download_history.poster_url END,
                    media_type = CASE WHEN excluded.media_type != '' THEN excluded.media_type ELSE download_history.media_type END;
            """, (str(source), str(show_id), str(show_title), season, episode, episode_end, str(episode_key), str(file_path), time.time(), str(poster_url or ""), str(media_type or "")))
            conn.commit()
            return True
        except Exception:
            return False
        finally:
            conn.close()


def get_download_history(source: str, show_id: str, db_path=None) -> list:
    """Retrieve all previously downloaded episodes for a show."""
    conn = get_connection(db_path)
    try:
        cur = conn.execute("""
            SELECT id, source, show_id, show_title, season, episode, episode_end, episode_key, file_path, downloaded_at, poster_url, media_type
            FROM download_history
            WHERE source = ? AND show_id = ?
            ORDER BY season ASC, episode ASC;
        """, (str(source), str(show_id)))
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()


def set_download_history_poster(source: str, show_id: str, poster_url: str, media_type: str = "", db_path=None) -> bool:
    """Backfill the poster and media type for every history row belonging to a show."""
    with _write_lock:
        conn = get_connection(db_path)
        try:
            conn.execute("""
                UPDATE download_history SET poster_url = ?,
                    media_type = CASE WHEN ? != '' THEN ? ELSE media_type END
                WHERE source = ? AND show_id = ?;
            """, (str(poster_url or ""), str(media_type or ""), str(media_type or ""), str(source), str(show_id)))
            conn.commit()
            return True
        except Exception:
            return False
        finally:
            conn.close()


def clear_download_history(source: str, show_id: str, db_path=None) -> bool:
    """Clear download history for a show."""
    with _write_lock:
        conn = get_connection(db_path)
        try:
            conn.execute("DELETE FROM download_history WHERE source = ? AND show_id = ?;", (str(source), str(show_id)))
            conn.commit()
            return True
        except Exception:
            return False
        finally:
            conn.close()


# Ensure database is initialized on import
init_db()


def get_all_download_history(limit=500, db_path=None):
    """Return the newest completed media entries across both sources."""
    conn = get_connection(db_path)
    try:
        cur = conn.execute("""
            SELECT id, source, show_id, show_title, season, episode, episode_end, episode_key, file_path, downloaded_at, poster_url, media_type
            FROM download_history ORDER BY downloaded_at DESC, id DESC LIMIT ?;
        """, (max(1, min(int(limit or 500), 2000)),))
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()
