import sqlite3

import db


def test_v2_download_history_migrates_without_losing_records(tmp_path):
    path = tmp_path / "legacy-history.sqlite"
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at REAL);
        INSERT INTO schema_migrations(version, applied_at) VALUES (1, 1.0), (2, 2.0);
        CREATE TABLE download_history (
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
        CREATE INDEX idx_dl_history_lookup ON download_history(source, show_id);
        INSERT INTO download_history(source, show_id, show_title, season, episode, episode_key, file_path, downloaded_at)
        VALUES ('wit', 'demo-show', 'Demo Show', 1, 3, '3', 'C:/Media/Demo Show', 10.0);
    """)
    conn.commit()
    conn.close()

    db.init_db(db_path=path)
    old = db.get_all_download_history(10, db_path=path)
    assert len(old) == 1
    assert old[0]["show_title"] == "Demo Show"
    assert old[0]["poster_url"] == ""
    assert old[0]["media_type"] == "anime"

    assert db.record_download(
        "wit", "demo-show", "Demo Show", 1, 4, "4", "C:/Media/Demo Show",
        db_path=path, poster_url="https://image.tmdb.org/t/p/w500/demo.jpg", media_type="anime"
    )
    rows = db.get_download_history("wit", "demo-show", db_path=path)
    assert len(rows) == 2
    assert rows[-1]["poster_url"].endswith("/demo.jpg")

    assert db.set_download_history_poster(
        "wit", "demo-show", "https://image.tmdb.org/t/p/w500/new.jpg", "anime", db_path=path
    )
    assert all(row["poster_url"].endswith("/new.jpg") for row in db.get_download_history("wit", "demo-show", db_path=path))
    assert db.clear_download_history("wit", "demo-show", db_path=path)
    assert db.get_all_download_history(10, db_path=path) == []
