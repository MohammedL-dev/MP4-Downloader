"""
db.py - SQLite storage engine for WitAnime Downloader.
Manages the persistent download queue, watchlist, scanned media library,
and in-app notifications with WAL mode and schema migrations.
"""
import json
import logging
import os
import re
import sqlite3
import threading
import time
import unicodedata
from pathlib import Path
from urllib.parse import unquote, urlparse

APP_DIR = Path(__file__).resolve().parent
DB_PATH = Path(os.environ.get("WITDL_DB") or (APP_DIR / "witanime_media.db"))
DB_PATH.parent.mkdir(parents=True, exist_ok=True)
HISTORY_DB_PATH = Path(os.environ.get("WITDL_DOWNLOAD_HISTORY_DB") or (DB_PATH.parent / "download_history.sqlite3"))
HISTORY_DB_PATH.parent.mkdir(parents=True, exist_ok=True)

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


SCHEMA_VERSION = 7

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
    """,
    4: """
    -- Older installations may have a history-only database with migration
    -- markers but without the Library tables. Ensure the base tables exist
    -- before applying additive Library metadata columns.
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
    CREATE TABLE IF NOT EXISTS library_episode_metadata (
        item_id INTEGER NOT NULL,
        season INTEGER NOT NULL DEFAULT 1,
        episode INTEGER NOT NULL,
        title TEXT NOT NULL DEFAULT '',
        air_date TEXT DEFAULT '',
        source TEXT DEFAULT 'tmdb',
        updated_at REAL NOT NULL,
        PRIMARY KEY(item_id, season, episode),
        FOREIGN KEY (item_id) REFERENCES library_items(id) ON DELETE CASCADE
    );
    CREATE INDEX IF NOT EXISTS idx_library_ep_meta_item
        ON library_episode_metadata(item_id, season, episode);
    """,
    5: """
    -- Columns and metadata tables are added idempotently by _ensure_library_schema.
    """,
    6: """
    -- Title -> WitAnime page resolutions (wit_resolver). Keyed by the metadata provider's own id so one provider's
    -- id is never mistaken for another's; the ids and how the page was found are kept as provenance.
    CREATE TABLE IF NOT EXISTS wit_resolutions (
        key TEXT PRIMARY KEY,
        provider TEXT NOT NULL,
        provider_id TEXT NOT NULL,
        title TEXT DEFAULT '',
        year INTEGER DEFAULT 0,
        kind TEXT DEFAULT 'anime',
        slug TEXT NOT NULL,
        url TEXT NOT NULL,
        strategy TEXT DEFAULT '',
        matched_query TEXT DEFAULT '',
        score REAL DEFAULT 0,
        ids_json TEXT DEFAULT '{}',
        created_at REAL NOT NULL,
        last_verified_at REAL NOT NULL,
        hits INTEGER DEFAULT 0
    );
    CREATE INDEX IF NOT EXISTS idx_wit_resolutions_slug ON wit_resolutions(slug);
    """,
    # 7 is a data migration (episode ratings -> 10-point scale); see _migrate_ratings_to_ten_point.
}


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, declaration: str) -> None:
    """Add a column when an older/partially migrated database does not have it."""
    columns = {str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in columns:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {declaration}")


def _ensure_library_schema(conn: sqlite3.Connection) -> None:
    """Repair Library schema even when a previous release recorded a migration too early.

    Some installations have valid schema_migrations rows but are missing one or more
    Library tables/columns. The migration ledger is therefore not treated as proof
    that the physical schema is complete. This is safe to run on every startup.
    """
    conn.execute("""CREATE TABLE IF NOT EXISTS library_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        category TEXT NOT NULL DEFAULT 'tv', title TEXT NOT NULL DEFAULT '',
        folder_path TEXT NOT NULL UNIQUE, poster_url TEXT DEFAULT '', year INTEGER DEFAULT 0,
        tmdb_id INTEGER DEFAULT 0, total_episodes INTEGER DEFAULT 0,
        downloaded_episodes INTEGER DEFAULT 0, total_size INTEGER DEFAULT 0,
        status TEXT DEFAULT 'incomplete', last_scanned REAL NOT NULL DEFAULT 0
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS library_episodes (
        id INTEGER PRIMARY KEY AUTOINCREMENT, item_id INTEGER NOT NULL,
        season INTEGER DEFAULT 1, episode INTEGER NOT NULL, episode_end INTEGER,
        title TEXT DEFAULT '', file_path TEXT NOT NULL UNIQUE, file_size INTEGER DEFAULT 0,
        container TEXT DEFAULT '', subtitles_json TEXT DEFAULT '[]',
        FOREIGN KEY (item_id) REFERENCES library_items(id) ON DELETE CASCADE
    )""")
    # Repair base columns too: some older/cancelled migrations left a table
    # present but only partially populated. Defaults keep the repair additive.
    for column, declaration in (
        ("category", "TEXT NOT NULL DEFAULT 'tv'"),
        ("title", "TEXT NOT NULL DEFAULT ''"),
        ("folder_path", "TEXT NOT NULL DEFAULT ''"),
        ("poster_url", "TEXT DEFAULT ''"),
        ("year", "INTEGER DEFAULT 0"),
        ("tmdb_id", "INTEGER DEFAULT 0"),
        ("total_episodes", "INTEGER DEFAULT 0"),
        ("downloaded_episodes", "INTEGER DEFAULT 0"),
        ("total_size", "INTEGER DEFAULT 0"),
        ("status", "TEXT DEFAULT 'incomplete'"),
        ("last_scanned", "REAL NOT NULL DEFAULT 0"),
        ("category_override", "TEXT DEFAULT ''"),
        ("metadata_source", "TEXT DEFAULT ''"),
        ("metadata_checked_at", "REAL DEFAULT 0"),
        ("episode_metadata_checked_at", "REAL DEFAULT 0"),
        ("metadata_title", "TEXT DEFAULT ''"),
        ("episode_metadata_version", "INTEGER NOT NULL DEFAULT 0"),
        ("rating", "REAL DEFAULT NULL"),
        ("added_at", "REAL DEFAULT 0"),
        ("history_source", "TEXT DEFAULT ''"),
        ("history_show_id", "TEXT DEFAULT ''"),
        ("mal_id", "INTEGER DEFAULT 0"),
        ("anilist_id", "INTEGER DEFAULT 0"),
        ("anime_tmdb_season", "INTEGER NOT NULL DEFAULT 1"),
        ("anime_metadata_checked_at", "REAL DEFAULT 0"),
        ("anime_metadata_version", "INTEGER NOT NULL DEFAULT 0"),
        ("anime_relations_json", "TEXT DEFAULT '[]'"),
        ("is_demo", "INTEGER NOT NULL DEFAULT 0"),
    ):
        _ensure_column(conn, "library_items", column, declaration)
    for column, declaration in (
        ("item_id", "INTEGER NOT NULL DEFAULT 0"),
        ("season", "INTEGER DEFAULT 1"),
        ("episode", "INTEGER NOT NULL DEFAULT 1"),
        ("episode_end", "INTEGER"),
        ("title", "TEXT DEFAULT ''"),
        ("file_path", "TEXT NOT NULL DEFAULT ''"),
        ("file_size", "INTEGER DEFAULT 0"),
        ("container", "TEXT DEFAULT ''"),
        ("subtitles_json", "TEXT DEFAULT '[]'"),
    ):
        _ensure_column(conn, "library_episodes", column, declaration)
    conn.execute("""CREATE TABLE IF NOT EXISTS library_episode_metadata (
        item_id INTEGER NOT NULL, season INTEGER NOT NULL DEFAULT 1,
        episode INTEGER NOT NULL, title TEXT NOT NULL DEFAULT '',
        air_date TEXT DEFAULT '', rating REAL DEFAULT NULL, season_rating REAL DEFAULT NULL,
        source TEXT DEFAULT 'tmdb', updated_at REAL NOT NULL DEFAULT 0,
        PRIMARY KEY(item_id, season, episode),
        FOREIGN KEY (item_id) REFERENCES library_items(id) ON DELETE CASCADE
    )""")
    _ensure_column(conn, "library_episode_metadata", "rating", "REAL DEFAULT NULL")
    _ensure_column(conn, "library_episode_metadata", "season_rating", "REAL DEFAULT NULL")
    _ensure_column(conn, "library_episode_metadata", "rating_scale", "REAL DEFAULT 10")
    # The value and scale a provider originally gave, kept when a rating is converted so nothing is ever lost.
    _ensure_column(conn, "library_episode_metadata", "rating_orig", "REAL DEFAULT NULL")
    _ensure_column(conn, "library_episode_metadata", "rating_scale_orig", "REAL DEFAULT NULL")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_lib_ep_item ON library_episodes(item_id, season, episode)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_library_ep_meta_item ON library_episode_metadata(item_id, season, episode)")
    conn.execute("UPDATE library_items SET metadata_title = title WHERE COALESCE(tmdb_id, 0) > 0 AND COALESCE(metadata_title, '') = ''")


def _migrate_ratings_to_ten_point(conn: sqlite3.Connection) -> int:
    """One-time: store every episode rating on the 10-point scale. Returns how many rows were converted.

    Tenrai/MyAnimeList episode scores are 0-5 poll averages (the app stored them with rating_scale = 5). Rows that
    declare scale 5 are doubled. Rows written before the rating_scale column existed were back-filled with the column
    default (10) although their value is still a 0-5 Tenrai score, so Tenrai rows at or below 5.0 are treated as 5-scale
    too (a Tenrai episode score can never exceed 5). TMDB (0-10) and AniList-derived show scores (already /10) are not
    touched. The original value and scale are written to rating_orig / rating_scale_orig first, so the change is
    reversible, and the caller records a schema_migrations marker so it never runs twice.
    """
    converted = 0
    rows = conn.execute(
        "SELECT item_id, season, episode, rating, rating_scale, source FROM library_episode_metadata "
        "WHERE rating IS NOT NULL AND rating_orig IS NULL"
    ).fetchall()
    for row in rows:
        try:
            value = float(row["rating"])
        except (TypeError, ValueError):
            continue
        scale = row["rating_scale"]
        try:
            scale = float(scale) if scale is not None else 10.0
        except (TypeError, ValueError):
            scale = 10.0
        source = str(row["source"] or "").lower()
        five_point = scale == 5.0 or (source.startswith("tenrai") and scale == 10.0 and 0 < value <= 5.0)
        new_value, new_scale = (round(min(10.0, value * 2.0), 2), 10.0) if five_point else (value, scale)
        conn.execute(
            "UPDATE library_episode_metadata SET rating_orig = ?, rating_scale_orig = ?, rating = ?, rating_scale = ? "
            "WHERE item_id = ? AND season = ? AND episode = ?",
            (value, scale, new_value, new_scale, row["item_id"], row["season"], row["episode"]),
        )
        if five_point:
            converted += 1
    return converted


def init_db(db_path=None):
    """Run migrations and then repair incomplete schemas regardless of migration markers."""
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
            _ensure_library_schema(conn)
            if 7 not in applied:
                _migrate_ratings_to_ten_point(conn)
                conn.execute("INSERT OR IGNORE INTO schema_migrations (version, applied_at) VALUES (7, ?);", (time.time(),))
            conn.commit()
        finally:
            conn.close()


# =============================================================================================
# Download history - the permanent record of which episodes were downloaded.
#
# Rules that keep it trustworthy:
#   * A show is identified by a *stable key* (see canonical_show_key), never by the raw id the caller happens to
#     hold. The same show reached through its title, its 111477 link or a different mirror is one show.
#   * Rows are only ever added by a finished download, or by the disk scan that finds a finished file where an
#     episode is supposed to be. Deleting the file later never removes the row.
#   * Rows are only removed when the user asks (unmark / reset / remove from history). Such an explicit choice is
#     remembered in history_suppressed, so the disk scan does not quietly bring it back; a fresh download of the
#     same episode lifts it again.
# =============================================================================================
_URL_RE = re.compile(r"^[a-z][a-z0-9+.\-]*://", re.I)
_VIDEO_SUFFIXES = (".mkv", ".mp4", ".avi", ".webm", ".m4v", ".ts", ".mov", ".wmv", ".mpg", ".mpeg")
_schema_lock = threading.RLock()


def canonical_show_id(source: str, raw) -> str:
    """The readable identity of a show: WitAnime slug, or the 111477 show-folder name.

    Links are reduced to that name (".../tvs/Ben%2010%20-%20Alien%20Force/" -> "Ben 10 - Alien Force");
    anything that is not a link is only trimmed.
    """
    s = str(raw or "").strip()
    if not s or not _URL_RE.match(s):
        return s
    segs = [unquote(p) for p in urlparse(s).path.split("/") if p]
    if not segs:
        return s
    if source == "wit":
        return segs[1] if len(segs) > 1 and segs[0].lower() in ("watch", "anime") else segs[-1]
    return segs[1] if len(segs) > 1 else segs[-1]


def canonical_show_key(source: str, raw) -> str:
    """Case, punctuation, spacing and link-vs-title insensitive key used for every history lookup."""
    s = unicodedata.normalize("NFKC", canonical_show_id(source, raw)).casefold().replace("&", "and")
    return re.sub(r"[\W_]+", "", s) or s


_HISTORY_TABLES = """
CREATE TABLE IF NOT EXISTS history_schema (version INTEGER PRIMARY KEY, applied_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS history_meta (key TEXT PRIMARY KEY, value TEXT);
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
    poster_url TEXT DEFAULT '',
    media_type TEXT DEFAULT '',
    show_key TEXT DEFAULT '',
    origin TEXT DEFAULT 'download',
    UNIQUE(source, show_id, episode_key)
);
CREATE TABLE IF NOT EXISTS history_suppressed (
    source TEXT NOT NULL,
    show_key TEXT NOT NULL,
    episode_key TEXT NOT NULL,
    PRIMARY KEY (source, show_key, episode_key)
);
CREATE TABLE IF NOT EXISTS history_trash (
    source TEXT NOT NULL,
    show_key TEXT NOT NULL,
    rows_json TEXT NOT NULL DEFAULT '[]',
    deleted_at REAL NOT NULL,
    PRIMARY KEY (source, show_key)
);
"""
_HISTORY_COLUMNS = (("poster_url", "TEXT DEFAULT ''"), ("media_type", "TEXT DEFAULT ''"),
                    ("show_key", "TEXT DEFAULT ''"), ("origin", "TEXT DEFAULT 'download'"))
_HISTORY_SELECT = ("id, source, show_id, show_title, season, episode, episode_end, episode_key, file_path, "
                   "downloaded_at, poster_url, media_type, origin")


def _backup_history(conn, path):
    """One-time safety copy taken just before the first re-keying of an existing history."""
    try:
        if not path or not conn.execute("SELECT 1 FROM download_history LIMIT 1").fetchone():
            return
        target = Path(str(path) + ".bak-before-v2")
        if target.exists():
            return
        dst = sqlite3.connect(str(target))
        try:
            conn.backup(dst)
        finally:
            dst.close()
    except Exception:
        logging.getLogger(__name__).warning("Could not write the history safety copy", exc_info=True)


def _rekey_history(conn):
    """Give every row its stable show key and merge rows that describe the same episode of the same show.

    Safe to run again: it only rewrites show_id/show_key and removes true duplicates (same show, same episode).
    """
    rows = [dict(r) for r in conn.execute("SELECT * FROM download_history ORDER BY downloaded_at DESC, id DESC")]
    reps, keepers, drops = {}, {}, []
    for r in rows:                                   # newest first: the newest row names the show
        r["_key"] = canonical_show_key(r["source"], r["show_id"])
        reps.setdefault((r["source"], r["_key"]), canonical_show_id(r["source"], r["show_id"]) or r["show_id"])
        group = (r["source"], r["_key"], r["episode_key"])
        if group not in keepers:
            keepers[group] = r
            continue
        keep = keepers[group]                        # fold the older duplicate into the newest row
        keep["episode_end"] = max(keep.get("episode_end") or 0, r.get("episode_end") or 0) or None
        for col in ("poster_url", "media_type", "file_path"):
            if not (keep.get(col) or "") and (r.get(col) or ""):
                keep[col] = r[col]
        drops.append(r["id"])
    for rid in drops:
        conn.execute("DELETE FROM download_history WHERE id=?", (rid,))
    for (source, key, _), r in keepers.items():
        conn.execute("""UPDATE download_history SET show_id=?, show_key=?, episode_end=?, poster_url=?,
                        media_type=?, file_path=? WHERE id=?""",
                     (reps[(source, key)], key, r.get("episode_end"), r.get("poster_url") or "",
                      r.get("media_type") or "", r.get("file_path") or "", r["id"]))


def _ensure_history_schema(conn, path=None):
    """Create/upgrade the history tables. Runs on every connection; cheap when everything is up to date."""
    with _schema_lock:
        conn.executescript(_HISTORY_TABLES)
        have = {r[1] for r in conn.execute("PRAGMA table_info(download_history)").fetchall()}
        for name, ddl in _HISTORY_COLUMNS:
            if name not in have:
                conn.execute(f"ALTER TABLE download_history ADD COLUMN {name} {ddl}")
        first_time = not conn.execute("SELECT 1 FROM history_schema WHERE version=2").fetchone()
        blank = conn.execute("SELECT 1 FROM download_history WHERE show_key IS NULL OR show_key='' LIMIT 1").fetchone()
        if first_time or blank:
            if first_time:
                _backup_history(conn, path)
            conn.execute("BEGIN IMMEDIATE")
            try:
                _rekey_history(conn)
                conn.execute("INSERT OR IGNORE INTO history_schema(version, applied_at) VALUES (2, ?)", (time.time(),))
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        conn.execute("CREATE INDEX IF NOT EXISTS idx_dl_history_lookup ON download_history(source, show_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_dl_history_key ON download_history(source, show_key)")
        # Partial, so an older program version that leaves show_key empty can never trip over it.
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_dl_history_show_key "
                     "ON download_history(source, show_key, episode_key) WHERE show_key != ''")
        conn.commit()


def get_history_connection(db_path=None) -> sqlite3.Connection:
    """Open the dedicated, per-user download-history database (created / upgraded on the way)."""
    target = Path(db_path) if db_path else HISTORY_DB_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    try:
        _ensure_history_schema(conn, target)
    except Exception:
        conn.close()
        raise
    return conn


def _row_keys(source, row):
    """Every episode key one history row covers (a 111477 row may span several episodes)."""
    season = int(row["season"] if row["season"] is not None else 1)
    first = int(row["episode"])
    last = int(row["episode_end"] or first)
    if source == "wit":
        return {str(n) for n in range(first, last + 1)}
    return {f"{season}:{n}" for n in range(first, last + 1)} | {str(row["episode_key"])}


def _representative_id(conn, source, key):
    row = conn.execute("SELECT show_id FROM download_history WHERE source=? AND show_key=? "
                       "ORDER BY downloaded_at DESC, id DESC LIMIT 1", (str(source), key)).fetchone()
    return row[0] if row else None


def _is_suppressed(conn, source, key, episode_key):
    return bool(conn.execute("SELECT 1 FROM history_suppressed WHERE source=? AND show_key=? AND episode_key IN (?, '*')",
                             (str(source), key, str(episode_key))).fetchone())


def _insert_row(conn, source, show_id, show_title, season, episode, episode_end, episode_key, file_path,
                downloaded_at, poster_url, media_type, origin):
    key = canonical_show_key(source, show_id)
    rep = _representative_id(conn, source, key) or canonical_show_id(source, show_id) or str(show_id)
    conn.execute("""INSERT INTO download_history
        (source, show_id, show_title, season, episode, episode_end, episode_key, file_path, downloaded_at,
         poster_url, media_type, show_key, origin)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (str(source), rep, str(show_title or rep), int(season or 1), int(episode), episode_end, str(episode_key),
         str(file_path or ""), float(downloaded_at or time.time()), str(poster_url or ""), str(media_type or ""),
         key, origin))


def init_history_db(db_path=None):
    """Create the history store and, once, import the legacy table from the main app database.

    The import is copy-only and happens a single time per history file. (It used to repeat on every start, which
    brought back episodes the user had unmarked or removed.)
    """
    with _write_lock:
        conn = get_history_connection(db_path)
        try:
            conn.execute("INSERT OR IGNORE INTO history_schema(version, applied_at) VALUES (1, ?)", (time.time(),))
            legacy_path = DB_PATH
            already = conn.execute("SELECT 1 FROM history_meta WHERE key='legacy_import_done'").fetchone()
            if db_path is None and not already and legacy_path.exists() and legacy_path.resolve() != HISTORY_DB_PATH.resolve():
                old = get_connection(legacy_path)
                try:
                    exists = old.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='download_history'").fetchone()
                    if exists:
                        columns = {r[1] for r in old.execute("PRAGMA table_info(download_history)").fetchall()}
                        required = {"source", "show_id", "show_title", "season", "episode", "episode_key", "downloaded_at"}
                        if required.issubset(columns):
                            for row in old.execute("SELECT * FROM download_history ORDER BY id").fetchall():
                                item = dict(row)
                                source, show_id = str(item.get("source") or ""), str(item.get("show_id") or "")
                                season, episode = int(item.get("season") or 1), int(item.get("episode") or 1)
                                ekey = str(item.get("episode_key") or f"{season}:{episode}")
                                key = canonical_show_key(source, show_id)
                                if conn.execute("SELECT 1 FROM download_history WHERE source=? AND show_key=? AND episode_key=?",
                                                (source, key, ekey)).fetchone():
                                    continue
                                _insert_row(conn, source, show_id, str(item.get("show_title") or ""), season, episode,
                                            item.get("episode_end"), ekey, str(item.get("file_path") or ""),
                                            item.get("downloaded_at"), str(item.get("poster_url") or ""),
                                            str(item.get("media_type") or ""), "download")
                finally:
                    old.close()
                conn.execute("INSERT OR REPLACE INTO history_meta(key, value) VALUES ('legacy_import_done', ?)",
                             (str(time.time()),))
            conn.commit()
        finally:
            conn.close()


def record_download(source: str, show_id: str, show_title: str, season: int, episode: int,
                    episode_key: str, file_path: str = "", episode_end: int = None,
                    db_path=None, poster_url: str = "", media_type: str = "",
                    origin: str = "download", downloaded_at: float = None) -> bool:
    """Write one successfully finished episode. The row survives the file being deleted later."""
    with _write_lock:
        conn = get_history_connection(db_path)
        try:
            key = canonical_show_key(source, show_id)
            ekey = str(episode_key)
            when = float(downloaded_at or time.time())
            cur = conn.execute("""UPDATE download_history SET
                    file_path=CASE WHEN ?!='' THEN ? ELSE file_path END, downloaded_at=?, origin=?,
                    episode_end=COALESCE(?, episode_end),
                    show_title=CASE WHEN ?!='' THEN ? ELSE show_title END,
                    poster_url=CASE WHEN ?!='' THEN ? ELSE poster_url END,
                    media_type=CASE WHEN ?!='' THEN ? ELSE media_type END
                WHERE source=? AND show_key=? AND episode_key=?""",
                (str(file_path or ""), str(file_path or ""), when, origin, episode_end,
                 str(show_title or ""), str(show_title or ""), str(poster_url or ""), str(poster_url or ""),
                 str(media_type or ""), str(media_type or ""), str(source), key, ekey))
            if cur.rowcount == 0:
                _insert_row(conn, source, show_id, show_title, season, episode, episode_end, ekey, file_path,
                            when, poster_url, media_type, origin)
            if origin == "download":      # a fresh download overrides an earlier "forget this" decision
                conn.execute("DELETE FROM history_suppressed WHERE source=? AND show_key=? AND episode_key IN (?, '*')",
                             (str(source), key, ekey))
            conn.commit()
            return True
        except Exception:
            logging.getLogger(__name__).exception("Failed to write dedicated download history")
            return False
        finally:
            conn.close()


def _keys_for(source, show_id, aliases=None):
    ids = [show_id] + list(aliases or [])
    return list(dict.fromkeys(canonical_show_key(source, x) for x in ids if x))


def get_download_history(source: str, show_id: str, db_path=None, aliases=None) -> list:
    """History of one show, found by its stable key (so a title, a link and a legacy alias all find the same rows)."""
    keys = _keys_for(source, show_id, aliases)
    raw = list(dict.fromkeys(str(x) for x in [show_id, *(aliases or [])] if x))
    conn = get_history_connection(db_path)
    try:
        k, r = ",".join("?" for _ in keys), ",".join("?" for _ in raw)
        cur = conn.execute(f"SELECT {_HISTORY_SELECT} FROM download_history WHERE source=? "
                           f"AND (show_key IN ({k}) OR show_id IN ({r})) ORDER BY season, episode",
                           [str(source), *keys, *raw])
        return [dict(x) for x in cur.fetchall()]
    finally:
        conn.close()


def merge_history_aliases(source: str, show_id: str, aliases, db_path=None) -> int:
    """Fold rows saved under another name of the same show (for example the title) into the main identity.

    Returns how many rows were moved. A row that would duplicate an episode already recorded is merged into it.
    """
    primary = canonical_show_key(source, show_id)
    others = [k for k in _keys_for(source, "", aliases) if k and k != primary]
    if not others:
        return 0
    moved = 0
    with _write_lock:
        conn = get_history_connection(db_path)
        try:
            rep = _representative_id(conn, source, primary) or canonical_show_id(source, show_id) or str(show_id)
            marks = ",".join("?" for _ in others)
            for row in conn.execute(f"SELECT * FROM download_history WHERE source=? AND show_key IN ({marks})",
                                    [str(source), *others]).fetchall():
                r = dict(row)
                twin = conn.execute("SELECT id, episode_end FROM download_history WHERE source=? AND show_key=? "
                                    "AND episode_key=?", (str(source), primary, r["episode_key"])).fetchone()
                if twin:
                    end = max(twin["episode_end"] or 0, r.get("episode_end") or 0) or None
                    conn.execute("UPDATE download_history SET episode_end=? WHERE id=?", (end, twin["id"]))
                    conn.execute("DELETE FROM download_history WHERE id=?", (r["id"],))
                else:
                    conn.execute("UPDATE download_history SET show_id=?, show_key=? WHERE id=?", (rep, primary, r["id"]))
                moved += 1
            conn.commit()
            return moved
        except Exception:
            logging.getLogger(__name__).exception("Could not merge history aliases")
            return 0
        finally:
            conn.close()


def sync_disk_episodes(source: str, show_id: str, show_title: str, found, aliases=None, poster_url: str = "",
                       media_type: str = "", db_path=None) -> int:
    """Add the finished files found on disk that the history does not know yet. Returns how many were added.

    `found` comes from history_sync.scan_show_folder. Episodes the user explicitly unmarked, or whose whole show
    was removed from history, are left alone until they are downloaded again. Rows are never removed here: a
    missing file does not change what was downloaded.
    """
    if not found:
        return 0
    key = canonical_show_key(source, show_id)
    keys = _keys_for(source, show_id, aliases)
    with _write_lock:
        conn = get_history_connection(db_path)
        try:
            if _is_suppressed(conn, source, key, "*"):
                return 0
            k = ",".join("?" for _ in keys)
            rows = conn.execute(f"SELECT * FROM download_history WHERE source=? AND show_key IN ({k}) "
                                f"ORDER BY downloaded_at DESC", [str(source), *keys]).fetchall()
            covered = set()
            for r in rows:
                covered |= _row_keys(source, r)
            title = str(show_title or "") or (rows[0]["show_title"] if rows else "")
            poster = str(poster_url or "") or next((r["poster_url"] for r in rows if r["poster_url"]), "")
            media = str(media_type or "") or next((r["media_type"] for r in rows if r["media_type"]), "")
            media = media or ("anime" if source == "wit" else "tv")
            added = 0
            for item in found:
                season = 1 if source == "wit" else int(item["season"])
                for n in range(int(item["episode"]), int(item["episode_end"]) + 1):
                    ekey = str(n) if source == "wit" else f"{season}:{n}"
                    if ekey in covered:
                        # Known already: only make its remembered path point at the real file.
                        conn.execute("""UPDATE download_history SET file_path=? WHERE source=? AND show_key=?
                                        AND episode_key=? AND LOWER(file_path) NOT LIKE '%.mkv' AND LOWER(file_path) NOT LIKE '%.mp4'
                                        AND LOWER(file_path) NOT LIKE '%.avi' AND LOWER(file_path) NOT LIKE '%.webm'
                                        AND LOWER(file_path) NOT LIKE '%.m4v' AND LOWER(file_path) NOT LIKE '%.ts'
                                        AND LOWER(file_path) NOT LIKE '%.mov' AND LOWER(file_path) NOT LIKE '%.wmv'
                                        AND LOWER(file_path) NOT LIKE '%.mpg' AND LOWER(file_path) NOT LIKE '%.mpeg'""",
                                     (item["path"], str(source), key, ekey))
                        continue
                    if _is_suppressed(conn, source, key, ekey):
                        continue
                    _insert_row(conn, source, show_id, title, season, n, None, ekey, item["path"],
                                item.get("mtime") or time.time(), poster, media, "disk-scan")
                    covered.add(ekey)
                    added += 1
            conn.commit()
            return added
        except Exception:
            logging.getLogger(__name__).exception("Could not sync the history with the files on disk")
            return 0
        finally:
            conn.close()


def list_history_shows(db_path=None) -> list:
    """Every show in the history once: identity, title, kind and the places its files were saved."""
    conn = get_history_connection(db_path)
    try:
        shows = {}
        for r in conn.execute("SELECT source, show_id, show_title, media_type, show_key, file_path FROM download_history "
                              "ORDER BY downloaded_at DESC, id DESC").fetchall():
            s = shows.setdefault((r["source"], r["show_key"]), {
                "source": r["source"], "show_id": r["show_id"], "show_title": r["show_title"],
                "media_type": r["media_type"] or "", "paths": []})
            if r["file_path"] and r["file_path"] not in s["paths"]:
                s["paths"].append(r["file_path"])
        return list(shows.values())
    finally:
        conn.close()


def set_download_history_poster(source: str, show_id: str, poster_url: str, media_type: str = "", db_path=None) -> bool:
    with _write_lock:
        conn = get_history_connection(db_path)
        try:
            conn.execute("UPDATE download_history SET poster_url=?, media_type=CASE WHEN ?!='' THEN ? ELSE media_type END "
                         "WHERE source=? AND show_key=?;",
                         (str(poster_url or ""), str(media_type or ""), str(media_type or ""), str(source),
                          canonical_show_key(source, show_id)))
            conn.commit(); return True
        except Exception:
            return False
        finally:
            conn.close()


def clear_download_history(source: str, show_id: str, db_path=None) -> bool:
    """Soft-delete a show from History so it can be restored with Undo."""
    with _write_lock:
        conn = get_history_connection(db_path)
        try:
            key = canonical_show_key(source, show_id)
            rows = [dict(row) for row in conn.execute(
                "SELECT * FROM download_history WHERE source=? AND show_key=? ORDER BY id",
                (str(source), key),
            ).fetchall()]
            if rows:
                conn.execute(
                    "INSERT INTO history_trash(source, show_key, rows_json, deleted_at) VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(source, show_key) DO UPDATE SET rows_json=excluded.rows_json, deleted_at=excluded.deleted_at",
                    (str(source), key, json.dumps(rows, ensure_ascii=False), time.time()),
                )
            conn.execute("DELETE FROM download_history WHERE source=? AND show_key=?;", (str(source), key))
            conn.execute("INSERT OR IGNORE INTO history_suppressed(source, show_key, episode_key) VALUES (?, ?, '*')",
                         (str(source), key))
            conn.commit()
            return True
        except Exception:
            logging.getLogger(__name__).exception("Could not move download history to undo storage")
            return False
        finally:
            conn.close()


def restore_download_history(source: str, show_id: str, db_path=None) -> bool:
    """Restore the most recently removed show and lift its whole-show suppression."""
    with _write_lock:
        conn = get_history_connection(db_path)
        try:
            key = canonical_show_key(source, show_id)
            row = conn.execute(
                "SELECT rows_json FROM history_trash WHERE source=? AND show_key=?", (str(source), key)
            ).fetchone()
            if not row:
                return False
            try:
                rows = json.loads(row[0] or "[]")
            except (TypeError, ValueError):
                rows = []
            for item in rows:
                conn.execute(
                    "INSERT OR IGNORE INTO download_history "
                    "(id, source, show_id, show_title, season, episode, episode_end, episode_key, file_path, "
                    "downloaded_at, poster_url, media_type, show_key, origin) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (item.get("id"), item.get("source", source), item.get("show_id", show_id),
                     item.get("show_title", show_id), item.get("season", 1), item.get("episode", 1),
                     item.get("episode_end"), item.get("episode_key", ""), item.get("file_path", ""),
                     item.get("downloaded_at", time.time()), item.get("poster_url", ""),
                     item.get("media_type", ""), item.get("show_key", key), item.get("origin", "download")),
                )
            conn.execute("DELETE FROM history_suppressed WHERE source=? AND show_key=? AND episode_key='*'",
                         (str(source), key))
            conn.execute("DELETE FROM history_trash WHERE source=? AND show_key=?", (str(source), key))
            conn.commit()
            return bool(rows)
        except Exception:
            logging.getLogger(__name__).exception("Could not restore removed download history")
            return False
        finally:
            conn.close()


def unmark_download_history_episodes(source: str, show_id: str, episode_keys, db_path=None, aliases=None) -> bool:
    """Unmark individual episodes; split legacy multi-episode spans without losing neighbors."""
    wanted = set(map(str, episode_keys or []))
    if not wanted: return True
    with _write_lock:
        conn = get_history_connection(db_path)
        try:
            keys = _keys_for(source, show_id, aliases)
            marks = ",".join("?" for _ in keys)
            rows = conn.execute(f"SELECT * FROM download_history WHERE source=? AND show_key IN ({marks})",
                                [str(source), *keys]).fetchall()
            for row in rows:
                r = dict(row)
                season, first, last = int(r.get("season") or 1), int(r["episode"]), int(r.get("episode_end") or r["episode"])
                if source == "wit":
                    if str(first) in wanted:
                        conn.execute("DELETE FROM download_history WHERE id=?", (r["id"],))
                    continue
                removed = {ep for ep in range(first, last+1) if f"{season}:{ep}" in wanted}
                if not removed: continue
                conn.execute("DELETE FROM download_history WHERE id=?", (r["id"],))
                spans=[]; run=None; prev=None
                for ep in range(first,last+1):
                    if ep in removed:
                        if run is not None: spans.append((run,prev)); run=None
                    else:
                        if run is None: run=ep
                        prev=ep
                if run is not None: spans.append((run,prev))
                for a,b in spans:
                    conn.execute("""INSERT OR IGNORE INTO download_history
                      (source,show_id,show_title,season,episode,episode_end,episode_key,file_path,downloaded_at,poster_url,media_type,show_key,origin)
                      VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""", (r["source"], r["show_id"], r["show_title"], season, a,
                      b if b>a else None, f"{season}:{a}", r.get("file_path") or "", r.get("downloaded_at") or time.time(),
                      r.get("poster_url") or "", r.get("media_type") or "", r["show_key"], r.get("origin") or "download"))
            for ekey in wanted:
                conn.execute("INSERT OR IGNORE INTO history_suppressed(source, show_key, episode_key) VALUES (?, ?, ?)",
                             (str(source), canonical_show_key(source, show_id), ekey))
            conn.commit(); return True
        except Exception:
            return False
        finally:
            conn.close()


# Ensure database is initialized on import
init_db()
init_history_db()


def get_all_download_history(limit=500, db_path=None):
    """Return the newest completed media entries across both sources."""
    conn = get_history_connection(db_path)
    try:
        cur = conn.execute(f"SELECT {_HISTORY_SELECT} FROM download_history "
                           "ORDER BY downloaded_at DESC, id DESC LIMIT ?;", (max(1, min(int(limit or 500), 2000)),))
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()
