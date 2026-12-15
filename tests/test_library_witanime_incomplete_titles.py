"""A partial/rating-only anime cache must not block title refreshes or erase good titles."""

import time

import db
import library_metadata
import wit_search
from library_manager import LibraryManager


def _create_wit_library_item(tmp_path):
    library_db = tmp_path / "library.sqlite3"
    history_db = tmp_path / "history.sqlite3"
    downloads = tmp_path / "downloads"
    downloads.mkdir()
    db.init_db(library_db)
    manager = LibraryManager(library_db, history_db)
    conn = db.get_connection(library_db)
    try:
        now = time.time()
        cursor = conn.execute(
            "INSERT INTO library_items (category,title,folder_path,total_episodes,last_scanned,"
            "history_source,history_show_id,episode_metadata_checked_at,episode_metadata_version) "
            "VALUES ('anime','Sample Anime',?,2,?,'wit','sample-anime',?,7)",
            (str(downloads), now, now - 2 * 86400),
        )
        item_id = cursor.lastrowid
        # Both old rows have ratings, but neither has an episode title. This was
        # incorrectly treated as a complete 30-day cache by the previous code.
        for episode in (1, 2):
            conn.execute(
                "INSERT INTO library_episode_metadata "
                "(item_id,season,episode,title,rating,source,updated_at) VALUES (?,?,?,?,?,?,?)",
                (item_id, 1, episode, "", 7.5, "tenrai", now - 2 * 86400),
            )
        conn.commit()
    finally:
        conn.close()
    return manager, item_id


def _stub_wit_details():
    return {
        "title": "Sample Anime", "alt_title": "", "episodes": [1, 2],
        "declared": 2, "rating": "8.0", "poster": "",
    }


def _stub_anime_metadata():
    return {
        "mal_id": 123, "anilist_id": 456, "title": "Sample Anime", "episodes": 2,
        "rating": 8.0, "poster_url": "", "metadata_source": "tenrai", "relations": [],
    }


def test_rating_only_cache_is_refreshed_and_episode_titles_are_filled(tmp_path, monkeypatch):
    manager, item_id = _create_wit_library_item(tmp_path)
    calls = []
    monkeypatch.setattr(wit_search, "load_anime", lambda kind, slug: _stub_wit_details())
    monkeypatch.setattr(library_metadata, "resolve_anime", lambda *args, **kwargs: _stub_anime_metadata())
    monkeypatch.setattr(library_metadata, "fetch_anime_episode_timeline", lambda *args, **kwargs: (
        calls.append(True) or {
            1: {"title": "The First Day", "source": "tenrai", "rating": 4.3, "rating_scale": 5},
            2: {"title": "The Promise", "source": "tenrai", "rating": 4.6, "rating_scale": 5},
        }
    ))

    result = manager.enrich_metadata(item_id, include_episode_titles=True)

    assert result["ok"] is True
    assert calls == [True]
    rows = manager.get_item_episodes(item_id)
    assert [row["episode_title"] for row in rows] == ["The First Day", "The Promise"]


def test_refresh_does_not_overwrite_existing_nonempty_episode_title(tmp_path, monkeypatch):
    manager, item_id = _create_wit_library_item(tmp_path)
    conn = db.get_connection(manager.db_path)
    try:
        conn.execute(
            "UPDATE library_episode_metadata SET title=? WHERE item_id=? AND season=1 AND episode=1",
            ("Previously Known Title", item_id),
        )
        conn.commit()
    finally:
        conn.close()

    monkeypatch.setattr(wit_search, "load_anime", lambda kind, slug: _stub_wit_details())
    monkeypatch.setattr(library_metadata, "resolve_anime", lambda *args, **kwargs: _stub_anime_metadata())
    monkeypatch.setattr(library_metadata, "fetch_anime_episode_timeline", lambda *args, **kwargs: {
        1: {"title": "", "source": "tenrai"},
        2: {"title": "New Episode Title", "source": "tenrai"},
    })

    result = manager.enrich_metadata(item_id, include_episode_titles=True, force=True)

    assert result["ok"] is True
    rows = manager.get_item_episodes(item_id)
    assert [row["episode_title"] for row in rows] == ["Previously Known Title", "New Episode Title"]
