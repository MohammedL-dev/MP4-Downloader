import tempfile
import time
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

import db
import library_metadata
from library_manager import LibraryManager, parse_video_filename


class TestGeneralLibraryRecognition(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="library_general_"))
        self.db_path = self.tmp / "library.db"
        db.init_db(self.db_path)
        self.manager = LibraryManager(db_path=self.db_path)

    def test_episode_only_release_uses_show_folder_not_release_label(self):
        show = self.tmp / "Anime" / "Re:Zero"
        show.mkdir(parents=True)
        media_file = show / "E07 - [Witanime com] RZKHIS4S EP 07 FHD.mkv"
        media_file.write_bytes(b"episode")
        result = self.manager._run_scan([{"path": str(self.tmp), "category": "auto"}])
        self.assertTrue(result["ok"])
        items = self.manager.get_items()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["title"], "Re:Zero")
        self.assertEqual(items[0]["category"], "tv")  # ancestor folders are not treated as category hints
        self.assertEqual(items[0]["downloaded_episodes"], 1)
        episodes = self.manager.get_item_episodes(items[0]["id"])
        self.assertEqual(episodes[-1]["episode_number"], 7)
        self.assertTrue(episodes[0]["is_missing"])

    def test_rescan_repairs_old_wrong_name_instead_of_leaving_duplicate(self):
        show = self.tmp / "Downloads" / "Re:Zero"
        show.mkdir(parents=True)
        video = show / "E07 - [Witanime com] RZKHIS4S EP 07 FHD.mkv"
        video.write_bytes(b"episode")
        conn = db.get_connection(self.db_path)
        try:
            conn.execute(
                "INSERT INTO library_items (category, title, folder_path, total_episodes, downloaded_episodes, total_size, last_scanned) "
                "VALUES ('tv', 'E07 - Witanime RZKHIS4S', ?, 1, 1, 7, 1)",
                (str(self.tmp / "Downloads") + "::flat::e07-witanime-rzkhis4s",),
            )
            old_id = conn.execute("SELECT id FROM library_items").fetchone()[0]
            conn.execute(
                "INSERT INTO library_episodes (item_id, season, episode, title, file_path, file_size, container) "
                "VALUES (?, 1, 7, 'wrong', ?, 7, 'MKV')", (old_id, str(video))
            )
            conn.commit()
        finally:
            conn.close()
        self.manager._run_scan([{"path": str(self.tmp / "Downloads"), "category": "auto"}])
        items = self.manager.get_items()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["title"], "Re:Zero")
        self.assertEqual(items[0]["downloaded_episodes"], 1)

    def test_category_is_not_inherited_from_ancestor_folder(self):
        # A user may keep many different media types under a folder named Anime.
        show = self.tmp / "Anime" / "Ben 10"
        show.mkdir(parents=True)
        (show / "Ben 10 S01E02.mkv").write_bytes(b"episode")
        self.manager._run_scan([{"path": str(self.tmp), "category": "auto"}])
        item = self.manager.get_items()[0]
        self.assertEqual(item["title"], "Ben 10")
        self.assertEqual(item["category"], "tv")

    def test_episode_patterns_with_no_embedded_title(self):
        expected = [("S01E07.mkv", 1, 7), ("1x07.mkv", 1, 7), ("07 - [Group] [1080p].mkv", 1, 7)]
        for filename, season, episode in expected:
            parsed = parse_video_filename(filename, "Re:Zero")
            self.assertTrue(parsed["is_episode"], filename)
            self.assertEqual(parsed["title"], "", filename)
            self.assertEqual(parsed["season"], season, filename)
            self.assertEqual(parsed["episode"], episode, filename)

    def test_parser_supports_long_running_series_episode_numbers(self):
        parsed = parse_video_filename("[SubsPlease] One.Piece.-.1100.1080p.mkv")
        self.assertTrue(parsed["is_episode"])
        self.assertEqual(parsed["title"], "One Piece")
        self.assertEqual(parsed["episode"], 1100)

    def test_unknown_episode_only_file_in_flat_folder_is_not_fake_show(self):
        downloads = self.tmp / "Downloads"
        downloads.mkdir()
        (downloads / "E07 - [Witanime] RANDOM RELEASE FHD.mkv").write_bytes(b"episode")
        self.manager._run_scan([{"path": str(downloads), "category": "auto"}])
        self.assertEqual(self.manager.get_items(), [])

    def test_conflicting_duplicate_roots_become_auto(self):
        specs = self.manager._normalise_folder_specs([
            {"path": str(self.tmp), "category": "anime"},
            {"path": str(self.tmp), "category": "tv"},
        ], "auto")
        self.assertEqual(len(specs), 1)
        self.assertEqual(specs[0]["category"], "auto")

    def test_metadata_category_and_episode_names_are_persisted(self):
        show = self.tmp / "Series" / "Sample Show"
        show.mkdir(parents=True)
        (show / "S01E02.mkv").write_bytes(b"episode")
        self.manager._run_scan([{"path": str(self.tmp), "category": "auto"}])
        item = self.manager.get_items()[0]
        resolved = {
            "tmdb_id": 987654, "tmdb_title": "Sample Show", "year": 2020,
            "category": "anime", "poster_url": "https://image.tmdb.org/t/p/w500/sample.jpg",
            "metadata_source": "tmdb", "season_numbers": [1],
        }
        titles = {
            (1, 1): {"title": "The Beginning", "air_date": "2020-01-01"},
            (1, 2): {"title": "A New Friend", "air_date": "2020-01-08"},
            (1, 3): {"title": "A New Journey", "air_date": "2020-01-15"},
        }
        with patch("library_metadata.resolve_tv_show", return_value=resolved), \
             patch("library_metadata.fetch_episode_titles", return_value=titles):
            result = self.manager.enrich_metadata(item["id"], include_episode_titles=True)
        self.assertTrue(result["ok"])
        refreshed = self.manager.get_item(item["id"])
        self.assertEqual(refreshed["category"], "anime")
        self.assertEqual(refreshed["tmdb_id"], 987654)
        episodes = self.manager.get_item_episodes(item["id"])
        self.assertEqual([e["episode_title"] for e in episodes], ["The Beginning", "A New Friend", "A New Journey"])
        self.assertEqual([e["is_missing"] for e in episodes], [True, False, True])
        self.assertEqual(refreshed["missing_count"], 2)

    def test_manual_category_override_survives_metadata_refresh(self):
        show = self.tmp / "Sample Show"
        show.mkdir()
        (show / "S01E01.mkv").write_bytes(b"episode")
        self.manager._run_scan([{"path": str(self.tmp), "category": "auto"}])
        item = self.manager.get_items()[0]
        self.assertTrue(self.manager.set_category(item["id"], "tv")["ok"])
        with patch("library_metadata.resolve_tv_show", return_value={
            "tmdb_id": 123, "category": "anime", "year": 2020,
            "poster_url": "", "metadata_source": "tmdb", "season_numbers": [1],
        }):
            self.manager.enrich_metadata(item["id"], force=True)
        refreshed = self.manager.get_item(item["id"])
        self.assertEqual(refreshed["category"], "tv")
        self.assertEqual(refreshed["category_override"], "tv")


class TestTmdbEpisodeMetadata(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="library_tmdb_metadata_"))
        self.db_path = self.tmp / "library.db"
        db.init_db(self.db_path)
        self.manager = LibraryManager(db_path=self.db_path)

    def test_general_category_rules_use_tmdb_animation_origin_not_folder(self):
        def resolve_for(title, country, language):
            def fake_request(path, params=None):
                if path == "/search/tv":
                    return {"results": [{"id": 123, "name": title, "original_name": title}]}
                if path == "/tv/123":
                    return {
                        "id": 123, "name": title, "original_language": language,
                        "origin_country": [country], "genres": [{"name": "Animation"}],
                        "seasons": [{"season_number": 1, "episode_count": 12}],
                    }
                raise AssertionError(path)
            with patch.object(library_metadata, "_request", side_effect=fake_request):
                return library_metadata.resolve_tv_show(title)

        self.assertEqual(resolve_for("Sample Japanese Animation", "JP", "ja")["category"], "anime")
        self.assertEqual(resolve_for("Sample American Cartoon", "US", "en")["category"], "tv")

    def test_older_episode_metadata_cache_is_refreshed_to_complete_season_version(self):
        tmp = Path(tempfile.mkdtemp(prefix="library_episode_cache_upgrade_"))
        db_path = tmp / "library.db"
        db.init_db(db_path)
        manager = LibraryManager(db_path=db_path)
        show = tmp / "Downloads" / "Sample Show"
        show.mkdir(parents=True)
        (show / "Sample Show S01E04.mkv").write_bytes(b"episode")
        manager._run_scan([{"path": str(tmp / "Downloads"), "category": "auto"}])
        item = manager.get_items()[0]
        conn = db.get_connection(db_path)
        try:
            conn.execute(
                "UPDATE library_items SET tmdb_id = 123, metadata_title = title, metadata_checked_at = ?, "
                "episode_metadata_checked_at = ? WHERE id = ?",
                (time.time(), time.time(), item["id"]),
            )
            conn.execute(
                "INSERT INTO library_episode_metadata (item_id, season, episode, title, air_date, source, updated_at) "
                "VALUES (?, 1, 1, 'Old cached title', '2020-01-01', 'tmdb', ?)",
                (item["id"], time.time()),
            )
            conn.commit()
        finally:
            conn.close()
        complete = {
            (1, n): {"title": f"Episode {n}", "air_date": "2020-01-01"}
            for n in range(1, 7)
        }
        with patch("library_metadata.fetch_episode_titles", return_value=complete) as fetch:
            result = manager.enrich_metadata(item["id"], include_episode_titles=True)
        self.assertTrue(result["ok"])
        fetch.assert_called_once_with(123, None)
        episodes = manager.get_item_episodes(item["id"])
        self.assertEqual([e["episode_number"] for e in episodes], list(range(1, 7)))

    def test_episode_titles_come_from_tmdb_tv_season_endpoint(self):
        def fake_request(path, params=None):
            self.assertEqual(path, "/tv/123/season/1")
            return {"episodes": [
                {"episode_number": 1, "name": "Pilot", "air_date": "2024-01-01"},
                {"episode_number": 2, "name": "Episode 2", "air_date": "2024-01-08"},
                {"episode_number": 3, "name": "The Reveal", "air_date": "2024-01-15"},
                {"episode_number": 4, "name": "Next Week", "air_date": (date.today() + timedelta(days=7)).isoformat()},
            ]}
        with patch.object(library_metadata, "_request", side_effect=fake_request):
            titles = library_metadata.fetch_episode_titles(123, [1])
        self.assertEqual(titles[(1, 1)]["title"], "Pilot")
        self.assertEqual(titles[(1, 3)]["title"], "The Reveal")
        self.assertEqual(titles[(1, 2)]["title"], "")  # generic labels are not displayed, number is retained
        self.assertIn((1, 4), titles)  # future episode remains in the timeline; UI labels it Upcoming

    def test_complete_tmdb_season_fills_episodes_around_files_on_disk(self):
        tmp = Path(tempfile.mkdtemp(prefix="library_episode_coverage_"))
        db_path = tmp / "library.db"
        db.init_db(db_path)
        manager = LibraryManager(db_path=db_path)
        show = tmp / "Downloads" / "Sample Show"
        show.mkdir(parents=True)
        for episode in range(4, 10):
            (show / f"Sample Show S01E{episode:02d}.mkv").write_bytes(b"episode")
        scanned = manager._run_scan([{"path": str(tmp / "Downloads"), "category": "auto"}])
        self.assertTrue(scanned["ok"])
        item = manager.get_items()[0]
        conn = db.get_connection(db_path)
        try:
            for episode in range(1, 13):
                conn.execute(
                    "INSERT INTO library_episode_metadata (item_id, season, episode, title, air_date, source, updated_at) "
                    "VALUES (?, 1, ?, ?, ?, 'tmdb', 1)",
                    (item["id"], episode, f"Episode title {episode}", "2020-01-01"),
                )
            conn.commit()
        finally:
            conn.close()
        episodes = manager.get_item_episodes(item["id"])
        self.assertEqual([e["episode_number"] for e in episodes], list(range(1, 13)))
        self.assertEqual([e["episode_number"] for e in episodes if not e["is_missing"]], list(range(4, 10)))
        self.assertEqual([e["episode_number"] for e in episodes if e["is_missing"]], [1, 2, 3, 10, 11, 12])
        self.assertTrue(all(e["episode_title"] for e in episodes))


    def test_episode_metadata_discovers_every_season_not_only_local_seasons(self):
        calls = []
        def fake_request(path, params=None):
            calls.append(path)
            if path == "/tv/123":
                return {"seasons": [
                    {"season_number": 0, "episode_count": 2},
                    {"season_number": 1, "episode_count": 12},
                    {"season_number": 2, "episode_count": 8},
                    {"season_number": 3, "episode_count": 0},
                ]}
            season = int(path.rsplit("/", 1)[-1])
            return {"episodes": [{"episode_number": n, "name": f"S{season} Episode {n}", "air_date": "2020-01-01"}
                                  for n in range(1, 3)]}
        with patch.object(library_metadata, "_request", side_effect=fake_request):
            titles = library_metadata.fetch_episode_titles(123, None)
        self.assertEqual(set(titles), {(0, 1), (0, 2), (1, 1), (1, 2), (2, 1), (2, 2)})
        self.assertEqual(calls, ["/tv/123", "/tv/123/season/0", "/tv/123/season/1", "/tv/123/season/2"])

    def test_changed_scan_roots_prune_old_library_index_without_touching_files(self):
        old_root = self.tmp / "OldDownloads"
        new_root = self.tmp / "NewDownloads"
        old_show = old_root / "ReZero"
        new_show = new_root / "New Show"
        old_show.mkdir(parents=True)
        new_show.mkdir(parents=True)
        old_file = old_show / "E07.mkv"
        new_file = new_show / "S01E01.mkv"
        old_file.write_bytes(b"old")
        new_file.write_bytes(b"new")
        self.manager._run_scan([{"path": str(old_root), "category": "auto"}])
        self.assertEqual([x["title"] for x in self.manager.get_items()], ["ReZero"])
        self.manager._run_scan([{"path": str(new_root), "category": "auto"}], prune_outside_roots=True)
        self.assertEqual([x["title"] for x in self.manager.get_items()], ["New Show"])
        self.assertTrue(old_file.exists())  # pruning removes index records only



class TestLibrarySchemaSelfRepair(unittest.TestCase):
    def test_missing_episode_metadata_table_is_recreated_even_with_completed_migration_marker(self):
        import sqlite3
        tmp = Path(tempfile.mkdtemp(prefix="library_schema_repair_"))
        path = tmp / "repair.db"
        db.init_db(path)
        conn = sqlite3.connect(path)
        try:
            conn.execute("DROP TABLE library_episode_metadata")
            # The migrations remain marked as complete, matching the broken upgrade state.
            self.assertEqual(conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0], db.SCHEMA_VERSION)
            conn.commit()
        finally:
            conn.close()
        manager = LibraryManager(db_path=path)  # construction must repair the real manager DB
        conn = db.get_connection(path)
        try:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertIn("library_episode_metadata", tables)
            columns = {r[1] for r in conn.execute("PRAGMA table_info(library_items)")}
            self.assertTrue({"metadata_title", "episode_metadata_checked_at", "category_override"}.issubset(columns))
        finally:
            conn.close()
        self.assertEqual(manager.get_items(), [])
        # Simulate the table disappearing after the manager was constructed too;
        # the detail endpoint must self-repair rather than show the SQLite error.
        conn = db.get_connection(path)
        try:
            conn.execute("DROP TABLE library_episode_metadata")
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(manager.get_item_episodes(999), [])


if __name__ == "__main__":
    unittest.main()

class TestLibraryMetadataMigration(unittest.TestCase):
    def test_v4_library_migrates_additively_and_preserves_existing_titles(self):
        import sqlite3

        tmp = Path(tempfile.mkdtemp(prefix="library_v4_migration_"))
        path = tmp / "legacy.db"
        conn = sqlite3.connect(path)
        try:
            for version in range(1, 5):
                conn.executescript(db.MIGRATIONS[version])
                conn.execute(
                    "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                    (version, float(version)),
                )
            conn.execute(
                "INSERT INTO library_items (category, title, folder_path, tmdb_id, last_scanned) "
                "VALUES ('tv', 'Existing Show', 'C:/Media/Existing Show', 321, 1.0)"
            )
            conn.commit()
        finally:
            conn.close()

        db.init_db(path)
        conn = db.get_connection(path)
        try:
            row = conn.execute("SELECT title, metadata_title FROM library_items").fetchone()
            self.assertEqual(row["title"], "Existing Show")
            self.assertEqual(row["metadata_title"], "Existing Show")
            self.assertEqual(conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0], 5)
            self.assertIsNotNone(conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='library_episode_metadata'"
            ).fetchone())
        finally:
            conn.close()


def test_local_anime_library_metadata_uses_anilist_tenrai_not_tmdb(tmp_path):
    from unittest.mock import patch

    library_db = tmp_path / "anime-library.sqlite3"
    history_db = tmp_path / "history.sqlite3"
    db.init_db(library_db)
    manager = LibraryManager(db_path=library_db, history_db_path=history_db)
    conn = db.get_connection(library_db)
    try:
        conn.execute(
            "INSERT INTO library_items (category,title,folder_path,last_scanned,tmdb_id,metadata_source) VALUES ('anime','Sample Anime',?,1,777,'tmdb')",
            (str(tmp_path / 'Sample Anime'),),
        )
        item_id = conn.execute("SELECT id FROM library_items").fetchone()[0]
        conn.commit()
    finally:
        conn.close()
    resolved = {
        'mal_id': 123, 'anilist_id': 456, 'title': 'Sample Anime', 'year': 2024,
        'episodes': 2, 'rating': 8.4, 'poster_url': 'https://anilist.example/poster.jpg',
        'metadata_source': 'tenrai+anilist', 'relations': [],
    }
    timeline = {1: {'title': 'First', 'rating': 4.5, 'rating_scale': 5},
                2: {'title': 'Second', 'rating': 4.2, 'rating_scale': 5}}
    with patch('library_metadata.resolve_anime', return_value=resolved), \
         patch('library_metadata.fetch_anime_episode_titles', return_value=timeline), \
         patch('library_metadata.resolve_tv_show', side_effect=AssertionError('TMDB must not be used for anime')), \
         patch('library_metadata.fetch_episode_titles', side_effect=AssertionError('TMDB must not be used for anime')):
        result = manager.enrich_metadata(item_id, include_episode_titles=True)
    assert result['ok'] is True
    item = manager.get_item(item_id)
    assert item['tmdb_id'] == 0
    assert item['mal_id'] == 123 and item['anilist_id'] == 456
    assert item['metadata_source'] == 'tenrai+anilist'
    episodes = manager.get_item_episodes(item_id)
    assert [ep['episode_title'] for ep in episodes] == ['First', 'Second']
