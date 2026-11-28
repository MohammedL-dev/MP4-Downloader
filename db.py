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


SCHEMA_VERSION = 1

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


# Ensure database is initialized on import
init_db()
