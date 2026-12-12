"""Tests for the explicit Windows release-package allowlist and final ZIP audit."""
from __future__ import annotations

import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import build_windows_release as builder
from installer_gui import validate_release_archive


class ReleaseStagingTests(unittest.TestCase):
    def test_allowlist_builds_verified_package_and_excludes_private_runtime_files(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "project"
            root.mkdir()
            dist = Path(temp) / "dist"
            staging = Path(temp) / "staging"
            build = Path(temp) / "build"

            for rel in builder.APP_SOURCE_FILES + builder.UI_FILES + builder.LOGO_FILES:
                path = root / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("# approved source\n", encoding="utf-8")

            runtime_files = {
                "python/python.exe": b"python exe",
                "python/pythonw.exe": b"pythonw exe",
                "python/python312.dll": b"python dll",
                "python/python3.dll": b"python3 dll",
                "python/vcruntime140.dll": b"runtime dll",
                "python/Lib/os.py": b"os module",
                "python/Lib/tkinter/__init__.py": b"tkinter",
                "python/DLLs/tcl86t.dll": b"tcl dll",
                "python/DLLs/tk86t.dll": b"tk dll",
                "python/Lib/site-packages/playwright/driver/node.exe": b"node runtime",
                "python/Lib/site-packages/playwright/__init__.py": b"playwright",
                "python/Lib/site-packages/requests/__init__.py": b"requests",
                "python/Lib/site-packages/webview/__init__.py": b"webview",
                "python/Lib/site-packages/proxy_tools/__init__.py": b"proxy tools",
                "python/Lib/site-packages/bottle.py": b"bottle",
                "python/Lib/site-packages/private/.env": b"DO_NOT_SHIP=secret",
                "python/Lib/site-packages/private/__pycache__/module.pyc": b"bytecode",
                "python/Lib/site-packages/private/private.db": b"user database",
                "browsers/chromium/chrome.exe": b"chromium",
                "browsers/ffmpeg/ffmpeg-win64.exe": b"ffmpeg",
                "browsers/.links/marker": b"C:\\Users\\Developer\\private\\path",
                "python/Lib/site-packages/private/cookies.sqlite": b"browser cookies",
                "python/Lib/site-packages/private/backup.zip": b"private archive",
                "python/Lib/site-packages/private/client.key": b"private key",
                "python/Lib/site-packages/private/secrets.json": b"private config",
                "python/Lib/site-packages/private/witanime_media.db-wal": b"database sidecar",
                "python/Lib/site-packages/private/id_ed25519": b"ssh private key",
                "python/Lib/site-packages/private/.npmrc": b"npm auth token",
                "python/Lib/site-packages/requests/cookies.py": b"requests cookie module",
                "python/Lib/site-packages/certifi/cacert.pem": b"public certificate authority roots",
                "python/Lib/site-packages/private/client.pem": b"private certificate",
                "python/Scripts/bottle.py": b"#!C:\\\\Users\\\\SomeUser\\\\OneDrive\\\\project\\\\python\\\\python.exe\\nprint('generated wrapper')",
                "python/Lib/http/cookiejar.py": b"stdlib cookiejar module",
                "python/Lib/tokenize.py": b"stdlib tokenize module",
                "python/Lib/secrets.py": b"stdlib secrets module",
                "python/Lib/site-packages/private/__pycache__/module.pyc": b"bytecode",
                "browsers/runtime.tmp": b"temporary",
                "browsers/winldd-1007/PrintDeps.exe": b"development dependency-inspection utility",
            }
            for rel, content in runtime_files.items():
                path = root / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)

            launcher = Path(temp) / builder.MAIN_NAME
            setup = Path(temp) / builder.SETUP_NAME
            launcher.write_bytes(b"launcher placeholder")
            setup.write_bytes(b"setup placeholder")

            with patch.object(builder, "ROOT", root), patch.object(builder, "DIST", dist), \
                 patch.object(builder, "STAGING", staging), patch.object(builder, "BUILD_WORK", build):
                files = builder.collect_allowlisted_files(launcher, setup)
                names = {rel for _, rel in files}
                self.assertIn("app_data.py", names)
                self.assertIn("logo-pack/favicon.ico", names)
                self.assertIn("logo-pack/color/logo-color-64.png", names)
                self.assertIn("logo-pack/white/logo-white-64.png", names)
                self.assertIn("ui/icon-window.ico", names)
                self.assertIn("ui/redesign.css", names)
                self.assertIn("ui/palettes.css", names)
                self.assertIn("ui/icon-sparkle.png", names)
                self.assertIn("ui/logo.svg", names)
                self.assertIn("ui/logo-black.svg", names)
                self.assertIn("ui/logo-white.svg", names)
                self.assertIn("ui/logo-with-sparkles.svg", names)
                self.assertIn("history_sync.py", names)
                self.assertIn("python/python.exe", names)
                self.assertIn("browsers/chromium/chrome.exe", names)
                self.assertNotIn("python/Lib/site-packages/private/.env", names)
                self.assertNotIn("python/Lib/site-packages/private/__pycache__/module.pyc", names)
                self.assertNotIn("python/Lib/site-packages/private/private.db", names)
                self.assertNotIn("browsers/.links/marker", names)
                self.assertNotIn("browsers/runtime.tmp", names)
                self.assertNotIn("browsers/winldd-1007/PrintDeps.exe", names)
                self.assertNotIn("python/Lib/site-packages/private/cookies.sqlite", names)
                self.assertNotIn("python/Lib/site-packages/private/backup.zip", names)
                self.assertNotIn("python/Lib/site-packages/private/client.key", names)
                self.assertNotIn("python/Lib/site-packages/private/secrets.json", names)
                self.assertNotIn("python/Lib/site-packages/private/witanime_media.db-wal", names)
                self.assertNotIn("python/Lib/site-packages/private/id_ed25519", names)
                self.assertNotIn("python/Lib/site-packages/private/.npmrc", names)
                self.assertIn("python/Lib/site-packages/requests/cookies.py", names)
                self.assertIn("python/Lib/site-packages/certifi/cacert.pem", names)
                self.assertNotIn("python/Lib/site-packages/private/client.pem", names)
                self.assertNotIn("python/Scripts/bottle.py", names)
                self.assertNotIn("python/Scripts/playwright.exe", names)
                self.assertIn("python/Lib/http/cookiejar.py", names)
                self.assertIn("python/Lib/tokenize.py", names)
                self.assertIn("python/Lib/secrets.py", names)

                package, checksum, contents, packaged_names = builder.make_package(files, "2.1.2")
                builder.inspect_package(package)
                manifest, verified = validate_release_archive(package, "v2.1.2")

            self.assertTrue(checksum.is_file())
            self.assertTrue(contents.is_file())
            self.assertEqual(set(packaged_names), names | {"release-manifest.json"})
            self.assertEqual(set(path for path, _ in verified), names)
            self.assertEqual(manifest["version"], "2.1.2")
            with zipfile.ZipFile(package) as archive:
                self.assertEqual(archive.testzip(), None)
                self.assertNotIn("browsers/.links/marker", archive.namelist())


if __name__ == "__main__":
    unittest.main()


def test_release_builder_refuses_symbolic_link_sources(tmp_path):
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp) / "project"
        root.mkdir()
        outside = Path(temp) / "outside.py"
        outside.write_text("# outside the project\n", encoding="utf-8")
        for rel in builder.APP_SOURCE_FILES + builder.UI_FILES + builder.LOGO_FILES:
            target = root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            if rel == "app.py":
                try:
                    target.symlink_to(outside)
                except OSError as exc:
                    raise unittest.SkipTest(f"symbolic links are unavailable: {exc}")
            else:
                target.write_text("# approved source\n", encoding="utf-8")
        launcher = Path(temp) / builder.MAIN_NAME
        setup = Path(temp) / builder.SETUP_NAME
        launcher.write_bytes(b"launcher")
        setup.write_bytes(b"setup")
        with patch.object(builder, "ROOT", root):
            with unittest.TestCase().assertRaisesRegex(RuntimeError, "symbolic link or junction"):
                builder.collect_allowlisted_files(launcher, setup)
