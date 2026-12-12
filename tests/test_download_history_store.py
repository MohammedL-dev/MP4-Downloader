"""Regression tests for the dedicated, deletion-independent episode history."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import app_backend
import db


def test_legacy_history_import_is_non_destructive_and_new_history_survives_missing_file(tmp_path, monkeypatch):
    legacy_db = tmp_path / "witanime_media.db"
    history_db = tmp_path / "download_history.sqlite3"
    conn = sqlite3.connect(legacy_db)
    conn.executescript("""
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
        INSERT INTO download_history(source, show_id, show_title, season, episode,
                                     episode_key, file_path, downloaded_at)
        VALUES ('idx', 'https://example.test/show/slug', 'Example Show', 1, 4,
                '1:4', '/does/not/exist/S01E04.mkv', 123.0);
    """)
    conn.commit()
    conn.close()

    monkeypatch.setattr(db, "DB_PATH", legacy_db)
    monkeypatch.setattr(db, "HISTORY_DB_PATH", history_db)
    db.init_history_db()

    imported = db.get_download_history("idx", "https://example.test/show/slug")
    assert len(imported) == 1
    assert imported[0]["episode_key"] == "1:4"
    assert imported[0]["file_path"] == "/does/not/exist/S01E04.mkv"
    assert not Path(imported[0]["file_path"]).exists()

    # Import is copy-only: the legacy source row remains intact.
    with sqlite3.connect(legacy_db) as check:
        assert check.execute("SELECT COUNT(*) FROM download_history").fetchone()[0] == 1

    assert db.record_download("idx", "https://example.test/show/slug", "Example Show", 1, 5,
                              "1:5", "/deleted/after-download.mkv")
    assert not Path("/deleted/after-download.mkv").exists()
    keys = {row["episode_key"] for row in db.get_download_history(
        "idx", "https://example.test/show/slug")}
    assert keys == {"1:4", "1:5"}
    assert history_db.is_file()


def test_unmarking_one_episode_splits_legacy_episode_range_without_losing_neighbors(tmp_path, monkeypatch):
    history_db = tmp_path / "history.sqlite3"
    monkeypatch.setattr(db, "HISTORY_DB_PATH", history_db)
    db.init_history_db()
    assert db.record_download("idx", "show-url", "Show", 1, 1, "1:1", "", episode_end=4)

    assert db.unmark_download_history_episodes("idx", "show-url", ["1:2"])
    rows = db.get_download_history("idx", "show-url")
    ranges = {(int(row["episode"]), int(row.get("episode_end") or row["episode"])) for row in rows}
    assert ranges == {(1, 1), (3, 4)}


def test_history_callback_records_completed_episodes_only():
    tracker = app_backend.JobTracker("idx", "Example Show", "1080p", "/media", [
        {"id": "S01E01", "label": "S01E01"},
        {"id": "S01E02", "label": "S01E02"},
        {"id": "S01E03", "label": "S01E03"},
    ])
    seen = []
    tracker.on_episode_complete = lambda ep_id, state: seen.append((ep_id, state["status"]))

    tracker._finish_ep("S01E01", "OK", "downloaded")
    tracker._finish_ep("S01E02", "FAILED", "mirror unavailable")
    tracker._finish_ep("S01E03", "SKIPPED", "already exists")

    assert seen == [("S01E01", "completed")]


def test_settings_automatically_migrate_minimum_free_space_default(tmp_path):
    settings_path = tmp_path / "settings.json"
    settings_path.write_text(json.dumps({"theme": "dark", "batch_size": 9}), encoding="utf-8")

    settings = app_backend.Settings(settings_path)

    assert settings.get("minimum_free_disk_space_mb") == 300
    saved = json.loads(settings_path.read_text(encoding="utf-8"))
    assert saved["minimum_free_disk_space_mb"] == 300
    assert saved["theme"] == "dark"
    assert saved["batch_size"] == 9

    settings.update({"minimum_free_disk_space_mb": 0})
    assert settings.get("minimum_free_disk_space_mb") == 0
