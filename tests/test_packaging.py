"""Regression tests for the unified installer and per-user data migration."""
import os
import tempfile
import unittest
import zipfile
from pathlib import Path

import pytest

from installer_gui import (
    MAIN_EXE, SETUP_EXE, perform_install, preserve_legacy_user_data, run_fresh_install_transaction,
    parse_sha256_sidecar, run_update_transaction_from_verified, safe_archive_path, validate_release_archive,
    PACKAGE_ASSET, REPOSITORY, _download_asset,
)
import hashlib
import json


def build_minimal_release(path: Path, version="2.1.1"):
    payloads = {
        MAIN_EXE: b"launcher exe placeholder",
        SETUP_EXE: b"setup exe placeholder",
        "launcher.py": b"# launcher\n",
        "witanime_gui.py": b"# gui\n",
        "app_backend.py": b"APP_VERSION = '2.1.1'\n",
        "app_data.py": b"# user data\n",
        "python/python.exe": b"python",
        "python/pythonw.exe": b"pythonw",
        "python/python312.dll": b"dll",
        "python/python312.zip": b"stdlib zip",
        "python/Lib/site-packages/playwright/__init__.py": b"# playwright",
        "python/Lib/site-packages/requests/__init__.py": b"# requests",
        "python/Lib/site-packages/webview/__init__.py": b"# webview",
        "python/Lib/site-packages/proxy_tools/__init__.py": b"# proxy tools",
        "python/Lib/site-packages/bottle.py": b"# bottle",
        "browsers/chromium/chrome.exe": b"chrome",
        "browsers/ffmpeg-1/ffmpeg-win64.exe": b"ffmpeg",
    }
    entries = [{"path": name, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
               for name, data in payloads.items()]
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in payloads.items():
            archive.writestr(name, data)
        archive.writestr("release-manifest.json", json.dumps({"schema": 1, "version": version, "files": entries}))
    return payloads


class UnifiedInstallerTests(unittest.TestCase):
    def test_safe_archive_path_rejects_traversal_and_windows_paths(self):
        for name in ("../escape.txt", "a/../../b", "/absolute.txt", "C:/Windows/file", "a/./b", "a//b", "CON.txt"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                safe_archive_path(name)
        self.assertEqual(safe_archive_path("python/python.exe"), "python/python.exe")
        self.assertFalse(__import__("installer_gui").is_private_release_path("python/Lib/site-packages/requests/cookies.py"))
        self.assertFalse(__import__("installer_gui").is_private_release_path("python/Lib/tokenize.py"))
        self.assertFalse(__import__("installer_gui").is_private_release_path("python/Lib/site-packages/certifi/cacert.pem"))
        self.assertTrue(__import__("installer_gui").is_private_release_path("python/Lib/site-packages/private/client.pem"))
        self.assertTrue(__import__("installer_gui").is_private_release_path("browsers/winldd-1007/PrintDeps.exe"))
        for secret_path in ("python/Lib/site-packages/private/.npmrc", "python/Lib/site-packages/private/id_ed25519",
                            "python/Lib/site-packages/private/secret.token", "python/Lib/site-packages/private/secrets.json"):
            self.assertTrue(__import__("installer_gui").is_private_release_path(secret_path), secret_path)

    def test_manifest_hashes_and_runtime_are_verified(self):
        with tempfile.TemporaryDirectory() as temp:
            bundle = Path(temp) / "valid.zip"
            build_minimal_release(bundle)
            manifest, verified = validate_release_archive(bundle, "v2.1.1")
            self.assertEqual(manifest["version"], "2.1.1")
            self.assertEqual(len(verified), len(manifest["files"]))

    def test_manifest_rejects_private_data_and_hash_mismatch(self):
        with tempfile.TemporaryDirectory() as temp:
            bundle = Path(temp) / "private.zip"
            payloads = build_minimal_release(bundle)
            with zipfile.ZipFile(bundle, "a") as archive:
                archive.writestr("witanime_media.db", b"private database")
            # Any unmanifested member is rejected, even before extraction.
            with self.assertRaises(ValueError):
                validate_release_archive(bundle, "2.1.1")

        with tempfile.TemporaryDirectory() as temp:
            bundle = Path(temp) / "bad-hash.zip"
            payloads = build_minimal_release(bundle)
            with zipfile.ZipFile(bundle, "r") as archive:
                manifest_bytes = archive.read("release-manifest.json")
            payloads["launcher.py"] = b"tampered content"
            with zipfile.ZipFile(bundle, "w", zipfile.ZIP_DEFLATED) as archive:
                for name, data in payloads.items():
                    archive.writestr(name, data)
                archive.writestr("release-manifest.json", manifest_bytes)
            with self.assertRaisesRegex(ValueError, "SHA-256 verification"):
                validate_release_archive(bundle, "2.1.1")

    def test_package_version_must_exactly_match_stable_release_tag(self):
        with tempfile.TemporaryDirectory() as temp:
            bundle = Path(temp) / "prerelease.zip"
            build_minimal_release(bundle, version="2.1.1-rc1")
            with self.assertRaisesRegex(ValueError, "exactly match"):
                validate_release_archive(bundle, "v2.1.1")

    def test_custom_in_install_download_folder_is_migrated_and_remapped(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            target = root / "Programs" / "WitAnime Downloader"
            custom = target / "My Custom Library"
            custom.mkdir(parents=True)
            (custom / "finished.mkv").write_bytes(b"custom completed download")
            external = root / "External Downloads"
            external.mkdir()
            (target / "settings.json").write_text(json.dumps({
                "dir": str(custom), "dir_idx": str(external), "lib_folders": [str(custom), str(external)]
            }), encoding="utf-8")
            appdata = root / "Roaming"
            old = {key: os.environ.get(key) for key in ("APPDATA", "LOCALAPPDATA", "WITDL_USER_DATA_DIR")}
            os.environ["APPDATA"] = str(appdata)
            os.environ.pop("WITDL_USER_DATA_DIR", None)
            try:
                bundle = root / "release.zip"
                build_minimal_release(bundle)
                _, verified = validate_release_archive(bundle, "2.1.1")
                _, backup = perform_install(bundle, verified, target)
                data = appdata / "WitAnime Downloader"
                self.assertEqual((data / "My Custom Library" / "finished.mkv").read_bytes(),
                                 b"custom completed download")
                saved = json.loads((data / "settings.json").read_text(encoding="utf-8"))
                self.assertEqual(saved["dir"], str(data / "My Custom Library"))
                self.assertEqual(saved["dir_idx"], str(external))
                self.assertEqual(saved["lib_folders"], [str(data / "My Custom Library"), str(external)])
                self.assertIsNotNone(backup)
                self.assertTrue((backup / "My Custom Library" / "finished.mkv").exists())
            finally:
                for key, value in old.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value

    def test_symlink_in_custom_in_install_data_cancels_before_replacement(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            target = root / "Programs" / "WitAnime Downloader"
            custom = target / "Linked Library"
            custom.mkdir(parents=True)
            external = root / "outside"
            external.mkdir()
            (external / "media.mkv").write_bytes(b"outside data")
            try:
                (custom / "external-link").symlink_to(external, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("symbolic links are unavailable in this environment")
            (target / "settings.json").write_text(json.dumps({"dir": str(custom)}), encoding="utf-8")
            (target / "old-version.txt").write_text("still here", encoding="utf-8")
            appdata = root / "Roaming"
            old = {key: os.environ.get(key) for key in ("APPDATA", "LOCALAPPDATA", "WITDL_USER_DATA_DIR")}
            os.environ["APPDATA"] = str(appdata)
            os.environ.pop("WITDL_USER_DATA_DIR", None)
            try:
                bundle = root / "release.zip"
                build_minimal_release(bundle)
                _, verified = validate_release_archive(bundle, "2.1.1")
                with self.assertRaisesRegex(RuntimeError, "symbolic link or junction"):
                    perform_install(bundle, verified, target)
                self.assertEqual((target / "old-version.txt").read_text(encoding="utf-8"), "still here")
                self.assertTrue((target / "settings.json").exists())
            finally:
                for key, value in old.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value

    def test_sha256_sidecar_is_strictly_bound_to_required_asset(self):
        digest = "a" * 64
        self.assertEqual(parse_sha256_sidecar(f"{digest}  WitAnime-Downloader-Windows.zip\n".encode("ascii")), digest)
        for bad in (
            f"{digest}  other.zip\n".encode("ascii"),
            f"{digest}\n{digest}\n".encode("ascii"),
            b"not-a-checksum\n",
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse_sha256_sidecar(bad)

    def test_install_preserves_legacy_data_and_replaces_only_app_files(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            target = root / "Programs" / "WitAnime Downloader"
            target.mkdir(parents=True)
            (target / "settings.json").write_text('{"quality":"HD"}', encoding="utf-8")
            (target / "witanime_media.db").write_bytes(b"existing-db-bytes")
            (target / "downloads").mkdir()
            (target / "downloads" / "episode.mkv").write_bytes(b"finished-download")
            appdata = root / "AppData"
            old = {key: os.environ.get(key) for key in ("APPDATA", "LOCALAPPDATA", "WITDL_USER_DATA_DIR")}
            os.environ["APPDATA"] = str(appdata)
            os.environ.pop("WITDL_USER_DATA_DIR", None)
            try:
                bundle = root / "release.zip"
                build_minimal_release(bundle)
                _, verified = validate_release_archive(bundle, "2.1.1")
                _, backup = perform_install(bundle, verified, target)
                data = appdata / "WitAnime Downloader"
                self.assertEqual((data / "settings.json").read_text(encoding="utf-8"), '{"quality":"HD"}')
                self.assertEqual((data / "witanime_media.db").read_bytes(), b"existing-db-bytes")
                self.assertEqual((data / "downloads" / "episode.mkv").read_bytes(), b"finished-download")
                self.assertTrue((target / MAIN_EXE).is_file())
                self.assertFalse((target / "settings.json").exists())
                # Legacy files remain in the previous-install backup until the new
                # application has passed its startup check.
                self.assertIsNotNone(backup)
                self.assertEqual((backup / "witanime_media.db").read_bytes(), b"existing-db-bytes")
                self.assertEqual((backup / "downloads" / "episode.mkv").read_bytes(), b"finished-download")
            finally:
                for key, value in old.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value

    def test_incomplete_staging_does_not_replace_existing_install(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            target = root / "app"
            target.mkdir()
            (target / "sentinel.txt").write_text("old version", encoding="utf-8")
            bundle = root / "bad.zip"
            payloads = build_minimal_release(bundle)
            _, verified = validate_release_archive(bundle, "2.1.1")
            # Drop the setup entry from the extracted set to trigger the stage guard.
            verified = [(p, h) for p, h in verified if p != SETUP_EXE]
            with self.assertRaises(RuntimeError):
                perform_install(bundle, verified, target)
            self.assertEqual((target / "sentinel.txt").read_text(encoding="utf-8"), "old version")

    def test_insufficient_space_aborts_before_copying_or_replacing(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            target = root / "app"
            target.mkdir()
            (target / "settings.json").write_text('{"quality":"HD"}', encoding="utf-8")
            appdata = root / "AppData"
            saved = {key: os.environ.get(key) for key in ("APPDATA", "LOCALAPPDATA", "WITDL_USER_DATA_DIR")}
            try:
                os.environ["APPDATA"] = str(appdata)
                os.environ.pop("LOCALAPPDATA", None)
                os.environ.pop("WITDL_USER_DATA_DIR", None)
                bundle = root / "release.zip"
                build_minimal_release(bundle)
                _, verified = validate_release_archive(bundle, "2.1.1")
                with patch("installer_gui.shutil.disk_usage", return_value=SimpleNamespace(free=1)):
                    with self.assertRaisesRegex(OSError, "Not enough free space"):
                        perform_install(bundle, verified, target)
                self.assertTrue((target / "settings.json").is_file())
                self.assertFalse((appdata / "WitAnime Downloader" / "settings.json").exists())
            finally:
                for key, value in saved.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value

    def test_fresh_install_checks_first_launch_and_keeps_user_data_if_launch_fails(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            target = root / "Programs" / "WitAnime Downloader"
            bundle = root / "release.zip"
            build_minimal_release(bundle)
            _, verified = validate_release_archive(bundle, "2.1.1")
            old = {key: os.environ.get(key) for key in ("APPDATA", "LOCALAPPDATA", "WITDL_USER_DATA_DIR")}
            os.environ["APPDATA"] = str(root / "Roaming")
            os.environ["LOCALAPPDATA"] = str(root / "Local")
            os.environ.pop("WITDL_USER_DATA_DIR", None)
            try:
                with patch("installer_gui._launch_app"), patch("installer_gui.wait_for_health", return_value=False):
                    with self.assertRaisesRegex(RuntimeError, "first launch did not complete"):
                        run_fresh_install_transaction(bundle, verified, target, {"version": "2.1.1"})
                self.assertFalse(target.exists())
                # Setup does not erase per-user data when cleaning up a failed first launch.
                self.assertTrue((root / "Roaming" / "WitAnime Downloader").is_dir())
            finally:
                for key, value in old.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value

    def test_fresh_install_without_launch_option_does_not_start_application(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); target = root / "Programs" / "WitAnime Downloader"
            bundle = root / "release.zip"; build_minimal_release(bundle)
            _, verified = validate_release_archive(bundle, "2.1.1")
            with patch("installer_gui._launch_app") as launch:
                result = run_fresh_install_transaction(bundle, verified, target,
                                                        {"version": "2.1.1"}, launch_after_install=False)
            self.assertEqual(result, "2.1.1")
            launch.assert_not_called()
            self.assertTrue((target / MAIN_EXE).is_file())

    def test_failed_update_restores_previous_app_and_legacy_data(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            target = root / "Programs" / "WitAnime Downloader"
            target.mkdir(parents=True)
            (target / MAIN_EXE).write_bytes(b"old launcher")
            (target / "app_backend.py").write_text('APP_VERSION = "2.1.0"\n', encoding="utf-8")
            (target / "settings.json").write_text('{"quality":"HD"}', encoding="utf-8")
            (target / "witanime_media.db").write_bytes(b"old db")
            (target / "downloads").mkdir()
            (target / "downloads" / "movie.mkv").write_bytes(b"completed media")

            appdata = root / "AppData"
            saved = {key: os.environ.get(key) for key in ("APPDATA", "LOCALAPPDATA", "WITDL_USER_DATA_DIR")}
            try:
                os.environ["APPDATA"] = str(appdata)
                os.environ.pop("LOCALAPPDATA", None)
                os.environ.pop("WITDL_USER_DATA_DIR", None)
                bundle = root / "release.zip"
                build_minimal_release(bundle, version="2.1.1")
                _, verified = validate_release_archive(bundle, "2.1.1")
                with patch("installer_gui._launch_app", side_effect=RuntimeError("simulated launch failure")):
                    with self.assertRaisesRegex(RuntimeError, "simulated launch failure"):
                        run_update_transaction_from_verified(
                            target, bundle, {"version": "2.1.1"}, verified
                        )
                # Old binaries and their original data are back at the install path.
                self.assertEqual((target / MAIN_EXE).read_bytes(), b"old launcher")
                self.assertEqual((target / "app_backend.py").read_text(encoding="utf-8"), 'APP_VERSION = "2.1.0"\n')
                self.assertEqual((target / "settings.json").read_text(encoding="utf-8"), '{"quality":"HD"}')
                self.assertEqual((target / "witanime_media.db").read_bytes(), b"old db")
                self.assertEqual((target / "downloads" / "movie.mkv").read_bytes(), b"completed media")
                # A copy is also safely retained in AppData for the new layout.
                data = appdata / "WitAnime Downloader"
                self.assertEqual((data / "witanime_media.db").read_bytes(), b"old db")
            finally:
                for key, value in saved.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value


if __name__ == "__main__":
    unittest.main()


def test_interrupted_release_download_discards_partial_file(tmp_path):
    import requests
    from types import SimpleNamespace
    class InterruptedResponse:
        url = f"https://github.com/{REPOSITORY}/releases/download/v2.1.1/{PACKAGE_ASSET}"
        headers = {"Content-Length": "10"}

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def raise_for_status(self):
            return None

        def iter_content(self, _chunk_size):
            yield b"partial"
            raise requests.ConnectionError("simulated connection drop")

    class FakeClient:
        def get(self, *_args, **_kwargs):
            return InterruptedResponse()

    destination = tmp_path / PACKAGE_ASSET
    asset = {"browser_download_url": InterruptedResponse.url}
    with pytest.raises(requests.ConnectionError):
        _download_asset(asset, destination, session=FakeClient())
    assert not destination.exists()
    assert not destination.with_suffix(destination.suffix + ".part").exists()
