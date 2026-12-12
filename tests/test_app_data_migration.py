"""Regression tests for copy-only migration into per-user application data."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from app_data import configure_user_data


class AppDataMigrationTests(unittest.TestCase):
    def test_migration_copies_legacy_files_and_merges_directories_without_overwrite(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            old_app = root / "old-install"
            old_app.mkdir()
            (old_app / "settings.json").write_text('{"quality":"HD"}', encoding="utf-8")
            (old_app / "witanime_media.db").write_bytes(b"legacy database")
            (old_app / "crash.log").write_text("previous diagnostic", encoding="utf-8")
            (old_app / "downloads").mkdir()
            (old_app / "downloads" / "episode.mkv").write_bytes(b"completed download")
            (old_app / "downloads" / "other.mkv").write_bytes(b"another download")
            (old_app / "browser_profile").mkdir()
            (old_app / "browser_profile" / "state.bin").write_bytes(b"browser state")

            appdata = root / "Roaming"
            user_data = appdata / "WitAnime Downloader"
            user_data.mkdir(parents=True)
            (user_data / "settings.json").write_text('{"quality":"1080p"}', encoding="utf-8")
            (user_data / "downloads").mkdir()
            (user_data / "downloads" / "episode.mkv").write_bytes(b"newer existing download")

            keys = ("APPDATA", "LOCALAPPDATA", "WITDL_USER_DATA_DIR")
            saved = {key: os.environ.get(key) for key in keys}
            try:
                os.environ["APPDATA"] = str(appdata)
                os.environ.pop("LOCALAPPDATA", None)
                os.environ.pop("WITDL_USER_DATA_DIR", None)
                migrated = configure_user_data(old_app)
                self.assertEqual(migrated, user_data)
                self.assertEqual((user_data / "logs" / "crash.log").read_text(encoding="utf-8"), "previous diagnostic")
                self.assertFalse((user_data / "crash.log").exists())
                self.assertEqual((user_data / "settings.json").read_text(encoding="utf-8"), '{"quality":"1080p"}')
                self.assertEqual((user_data / "witanime_media.db").read_bytes(), b"legacy database")
                self.assertEqual((user_data / "downloads" / "episode.mkv").read_bytes(), b"newer existing download")
                self.assertEqual((user_data / "downloads" / "other.mkv").read_bytes(), b"another download")
                self.assertEqual((user_data / "browser_profile" / "state.bin").read_bytes(), b"browser state")
                # Copy-only: rollback's previous application directory remains intact.
                self.assertEqual((old_app / "witanime_media.db").read_bytes(), b"legacy database")
                self.assertEqual((old_app / "downloads" / "episode.mkv").read_bytes(), b"completed download")
                self.assertEqual(os.environ["WITDL_DB"], str(user_data / "witanime_media.db"))
                self.assertEqual(os.environ["WITDL_TMDB_CONFIG"], str(user_data / "tmdb_config.json"))
            finally:
                for key, value in saved.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value


if __name__ == "__main__":
    unittest.main()
