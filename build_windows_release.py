#!/usr/bin/env python3
"""Build the one-file Windows installer and a complete, allowlisted release ZIP.

Run on a Windows development PC with Python 3.12 and PyInstaller installed.
The staging tree is created from an explicit allowlist; it never copies the repo
root wholesale and never includes private application state or source archives.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import struct
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist"
STAGING = ROOT / "release-staging"
BUILD_WORK = ROOT / "release-build-work"
ICON = ROOT / "ui" / "icon.ico"
PACKAGE_NAME = "WitAnime-Downloader-Windows.zip"
CHECKSUM_NAME = PACKAGE_NAME + ".sha256"
SETUP_NAME = "WitAnime-Downloader-Setup.exe"
MAIN_NAME = "WitAnime Downloader.exe"

# Only files needed to run the existing app. QA, tests, docs, dev servers,
# backup tools, old installers, local backups and user data are not copied.
APP_SOURCE_FILES = (
    "app.py", "app_backend.py", "app_data.py", "cooldown.py", "db.py", "gui_index.py",
    "index_core.py", "index_dl.py", "launcher.py", "library_manager.py", "library_metadata.py", "mediaserver_client.py",
    "profiles.py", "queue_manager.py", "security.py", "subtitle_manager.py", "tmdb_client.py",
    "tmdb_match.py", "unified_search.py", "updater.py", "watchlist_manager.py", "wit_search.py",
    "witanime_dl.py", "witanime_gui.py", "history_sync.py", "ratings.py", "wit_resolver.py",
)
UI_FILES = (
    "ui/index.html", "ui/app.js", "ui/styles.css", "ui/redesign.css", "ui/palettes.css",
    "ui/icon.ico", "ui/icon-window.ico", "ui/icon-sparkle.png",
    "ui/logo.svg", "ui/logo-black.svg", "ui/logo-white.svg", "ui/logo-with-sparkles.svg",
)
LOGO_FILES = ("logo-pack/favicon.ico", "logo-pack/color/logo-color-64.png", "logo-pack/white/logo-white-64.png")
BINARY_SUFFIXES = {".exe", ".dll", ".zip", ".pak", ".dat", ".bin", ".png", ".ico", ".jpg", ".jpeg",
                  ".webp", ".woff", ".woff2", ".ttf", ".otf", ".mp3", ".mp4", ".webm", ".pdf"}


def app_version() -> str:
    text = (ROOT / "app_backend.py").read_text(encoding="utf-8")
    import re
    match = re.search(r'^APP_VERSION\s*=\s*[\'\"]([^\'\"]+)', text, re.M)
    if not match:
        raise RuntimeError("APP_VERSION was not found in app_backend.py")
    return match.group(1)


def _run_pyinstaller(script: Path, name: str) -> Path:
    command = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile",
               "--windowed", "--name", name, "--distpath", str(DIST), "--workpath", str(BUILD_WORK / name),
               "--specpath", str(BUILD_WORK / "specs")]
    if ICON.is_file():
        command += ["--icon", str(ICON)]
    if name == "WitAnime-Downloader-Setup":
        command += ["--collect-all", "requests"]
    command.append(str(script))
    print("[BUILD]", name)
    subprocess.run(command, cwd=ROOT, check=True)
    output = DIST / f"{name}.exe"
    if not output.is_file():
        raise RuntimeError(f"PyInstaller did not produce {output}")
    return output


def build_executables() -> tuple[Path, Path]:
    if os.name != "nt":
        raise RuntimeError("The release executables must be built on Windows. This script cannot produce a Windows installer from this OS.")
    if sys.version_info[:2] != (3, 12):
        raise RuntimeError(f"Use Python 3.12 for the Windows release build; detected {sys.version.split()[0]}.")
    if struct.calcsize("P") != 8:
        raise RuntimeError("Build the Windows release with 64-bit Python 3.12; 32-bit Python is not supported.")
    if not ICON.is_file():
        raise RuntimeError("The existing application icon ui/icon.ico is missing.")
    DIST.mkdir(parents=True, exist_ok=True)
    setup = _run_pyinstaller(ROOT / "installer_gui.py", "WitAnime-Downloader-Setup")
    launcher = _run_pyinstaller(ROOT / "launcher.py", "WitAnime Downloader")
    return launcher, setup


def _excluded_runtime_file(path: Path, runtime_name: str = "") -> bool:
    parts = [part.lower() for part in path.parts]
    name = path.name.lower()
    # certifi's public CA root bundle is required for HTTPS verification. It is
    # a certificate bundle, not a private key, and must remain in the runtime.
    if runtime_name == "python" and path.as_posix().lower() == "lib/site-packages/certifi/cacert.pem":
        return False
    private_dirs = {"__pycache__", ".pytest_cache", "tests", "test", "qa", "logs", "backups", ".git", ".links",
                    ".venv", "venv", "downloads", "browser_profile", "browser_profile_111477",
                    "index_cache", "screenshots", "screen-shots", "captures", "recordings"}
    if any(part in private_dirs or part.startswith("winldd-") for part in parts):
        return True
    # python/Scripts contains pip/Playwright console wrappers generated on the
    # developer machine. They embed the developer's absolute interpreter path
    # and the app uses Python APIs rather than these command-line entry points.
    if runtime_name == "python" and parts and parts[0].lower() == "scripts":
        return True
    if name.endswith((".pyc", ".pyo", ".log", ".tmp", ".temp", ".bak", ".old", ".db", ".sqlite", ".sqlite3",
                      ".db-wal", ".db-shm", ".db-journal", ".sqlite-wal", ".sqlite-shm", ".sqlite-journal",
                      ".pem", ".key", ".p12", ".pfx", ".jks",
                      ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz", ".mp4", ".mkv", ".avi", ".mov",
                      ".wmv", ".m4v", ".mpeg", ".mpg", ".webm", ".mp3", ".m4a", ".aac", ".flac",
                      ".wav", ".ogg")) or (name.endswith(".zip") and not (runtime_name == "python" and path.as_posix() == "python312.zip")):
        return True
    if (name.startswith((".env", "id_rsa", "id_ed25519", "id_ecdsa"))
            or name in {".npmrc", ".pypirc", "cookies", "cookies.txt", "cookies.json", "cookies.sqlite",
                        "cookies.sqlite-wal", "cookies.sqlite-shm", "cookies.sqlite-journal", "login data",
                        "local state", "web data", "secrets.json", "credentials.json", "token.json"}
            or name.endswith((".credentials", ".secret", ".secrets", ".token", ".tokens"))
            or name.startswith(("api_key.", "api-key.", "access_token.", "access-token.", "client_secret."))):
        return True
    if name in {"settings.json", "session.json", "tmdb_config.json", "cooldown_state.json", "plan_111477.json",
                "setup_done.flag", "app.pid", "cookies.sqlite", "cookies.txt", "local state", "login data", "web data",
                "secrets.json", "credentials.json", "token.json"}:
        return True
    return False


def collect_allowlisted_files(launcher_exe: Path, setup_exe: Path) -> list[tuple[Path, str]]:
    collected: dict[str, Path] = {}

    def add(src: Path, rel: str):
        if src.is_symlink():
            raise RuntimeError(f"Refusing to package a symbolic link or junction: {src}")
        if not src.is_file():
            raise RuntimeError(f"Required release file is missing: {src}")
        rel = Path(rel).as_posix()
        if rel in collected:
            raise RuntimeError(f"Duplicate release destination: {rel}")
        collected[rel] = src

    add(launcher_exe, MAIN_NAME)
    add(setup_exe, SETUP_NAME)
    for rel in APP_SOURCE_FILES + UI_FILES + LOGO_FILES:
        add(ROOT / rel, rel)

    # The embedded Python runtime and Playwright browser bundle are required for
    # clean-PC operation. Copy them, but filter caches and user-state patterns.
    for dirname in ("python", "browsers"):
        base = ROOT / dirname
        if not base.is_dir():
            raise RuntimeError(f"Required bundled runtime folder is missing: {base}")
        for src in sorted(base.rglob("*")):
            if src.is_file() and not _excluded_runtime_file(src.relative_to(base), dirname):
                rel = (Path(dirname) / src.relative_to(base)).as_posix()
                add(src, rel)

    required_runtime = (
        "python/python.exe", "python/pythonw.exe", "python/python312.dll", "python/python3.dll",
        "python/vcruntime140.dll", "python/Lib/os.py", "python/Lib/tkinter/__init__.py",
        "python/DLLs/tcl86t.dll", "python/DLLs/tk86t.dll",
        "python/Lib/site-packages/playwright/driver/node.exe",
        "python/Lib/site-packages/certifi/cacert.pem",
        "python/Lib/site-packages/requests/cookies.py", "python/Lib/http/cookiejar.py",
    )
    names = set(collected)
    missing = [name for name in required_runtime if name not in names]
    if missing:
        raise RuntimeError("Embedded Python is incomplete: " + ", ".join(missing))
    if not any(p.startswith("python/Lib/site-packages/playwright/") for p in names):
        raise RuntimeError("Bundled Python does not contain Playwright; release cannot run the browser engine.")
    if not any(p.startswith("python/Lib/site-packages/requests/") for p in names):
        raise RuntimeError("Bundled Python does not contain requests; release cannot run network features.")
    for runtime_module in ("webview/__init__.py", "proxy_tools/__init__.py", "bottle.py"):
        if f"python/Lib/site-packages/{runtime_module}" not in names:
            raise RuntimeError(f"Bundled Python is missing the WebView dependency: {runtime_module}")
    if not any(p.startswith("browsers/") and p.lower().endswith("chrome.exe") for p in names):
        raise RuntimeError("Bundled Chromium chrome.exe was not found.")
    if not any(p.startswith("browsers/") and "ffmpeg" in p.lower() and p.lower().endswith(".exe") for p in names):
        raise RuntimeError("Bundled FFmpeg executable was not found.")
    return sorted(((src, rel) for rel, src in collected.items()), key=lambda item: item[1].casefold())


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def make_package(files: list[tuple[Path, str]], version: str) -> tuple[Path, Path, Path, list[str]]:
    if STAGING.exists():
        shutil.rmtree(STAGING)
    STAGING.mkdir(parents=True)
    content_names, manifest_files = [], []
    for src, rel in files:
        dest = STAGING / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        digest = _sha256_file(dest)
        manifest_files.append({"path": rel, "sha256": digest, "size": dest.stat().st_size})
        content_names.append(rel)

    manifest = {"schema": 1, "product": "WitAnime Downloader", "version": version,
                "repository": "MohammedL-dev/MP4-Downloader", "files": manifest_files}
    (STAGING / "release-manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    content_names.append("release-manifest.json")

    DIST.mkdir(parents=True, exist_ok=True)
    package = DIST / PACKAGE_NAME
    with zipfile.ZipFile(package, "w", allowZip64=True) as archive:
        for src, rel in files:
            info = zipfile.ZipInfo(rel)
            info.date_time = (2026, 1, 1, 0, 0, 0)
            info.compress_type = zipfile.ZIP_STORED if Path(rel).suffix.lower() in BINARY_SUFFIXES else zipfile.ZIP_DEFLATED
            info.external_attr = (0o100644 & 0xFFFF) << 16
            with (STAGING / rel).open("rb") as source, archive.open(info, "w") as destination:
                shutil.copyfileobj(source, destination, 1024 * 1024)
        info = zipfile.ZipInfo("release-manifest.json")
        info.date_time = (2026, 1, 1, 0, 0, 0)
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = (0o100644 & 0xFFFF) << 16
        archive.writestr(info, (STAGING / "release-manifest.json").read_bytes(), compress_type=zipfile.ZIP_DEFLATED)

    digest = _sha256_file(package)
    checksum = DIST / (PACKAGE_NAME + ".sha256")
    checksum.write_text(f"{digest}  {PACKAGE_NAME}\n", encoding="ascii")
    contents = DIST / "RELEASE_CONTENTS.txt"
    contents.write_text("WitAnime Downloader Windows Release Contents\n"
                         f"Version: {version}\nFiles in package: {len(content_names)}\n\n" +
                         "\n".join(sorted(content_names, key=str.casefold)) + "\n", encoding="utf-8")
    report = DIST / "RELEASE_SECURITY_REPORT.txt"
    total = sum((STAGING / rel).stat().st_size for rel in content_names)
    report.write_text(
        "WitAnime Downloader Release Security Report\n"
        f"Version: {version}\nFiles: {len(content_names)}\nExpanded bytes: {total}\n"
        f"Package bytes: {package.stat().st_size}\nSHA-256: {digest}\n\n"
        "Package selection: explicit application-source allowlist + bundled Python runtime + bundled browser runtime.\n"
        "Excluded: Git metadata, tests/QA, build/dist trees, __pycache__/bytecode, .env/secrets, logs, backups,\n"
        "databases, settings, sessions, plans, cookies, browser profiles, index cache, downloads, and archives.\n"
        "No Git push or GitHub Release publication was performed by this script.\n", encoding="utf-8")
    return package, checksum, contents, content_names


def inspect_package(package: Path) -> None:
    """Re-open the final ZIP and independently check its paths, manifest and CRCs."""
    with zipfile.ZipFile(package, "r") as archive:
        bad = archive.testzip()
        if bad:
            raise RuntimeError(f"The finished release ZIP failed CRC verification: {bad}")
        names = [p for p in archive.namelist() if not p.endswith("/")]
        if len(names) != len(set(x.casefold() for x in names)):
            raise RuntimeError("The release ZIP contains case-insensitive duplicate file paths.")
        forbidden = [name for name in names if _is_forbidden_packaged_name(name)]
        if forbidden:
            raise RuntimeError("The release ZIP includes prohibited paths: " + ", ".join(forbidden[:20]))
        manifest = json.loads(archive.read("release-manifest.json").decode("utf-8"))
        declared = {f["path"] for f in manifest["files"]}
        actual = set(names) - {"release-manifest.json"}
        if declared != actual:
            raise RuntimeError("The final release manifest does not exactly match the ZIP contents.")
        for entry in manifest["files"]:
            digest = hashlib.sha256()
            with archive.open(entry["path"], "r") as source:
                for chunk in iter(lambda: source.read(1024 * 1024), b""):
                    digest.update(chunk)
            if digest.hexdigest() != entry["sha256"]:
                raise RuntimeError(f"Final package hash mismatch: {entry['path']}")


def _is_forbidden_packaged_name(value: str) -> bool:
    parts = [p.lower() for p in Path(value).parts]
    name = parts[-1]
    if value.replace("\\", "/").lower() == "python/lib/site-packages/certifi/cacert.pem":
        return False
    private_dirs = {".git", "__pycache__", ".pytest_cache", "tests", "test", "qa", "downloads", "backups",
                    "browser_profile", "browser_profile_111477", "index_cache", ".links", "logs",
                    "screenshots", "screen-shots", "captures", "recordings", ".venv", "venv"}
    if (any(part in private_dirs or part.startswith("winldd-") for part in parts)
            or any("profile" in part for part in parts[:-1])):
        return True
    if len(parts) > 1 and parts[0] == "python" and parts[1] == "scripts":
        return True
    if name.endswith((".pyc", ".pyo", ".db", ".sqlite", ".sqlite3", ".log", ".bak", ".tmp", ".old",
                      ".db-wal", ".db-shm", ".db-journal", ".sqlite-wal", ".sqlite-shm", ".sqlite-journal",
                      ".pem", ".key", ".p12", ".pfx", ".jks",
                      ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz", ".mp4", ".mkv", ".avi", ".mov",
                      ".wmv", ".m4v", ".mpeg", ".mpg", ".webm", ".mp3", ".m4a", ".aac", ".flac",
                      ".wav", ".ogg")) or (name.endswith(".zip") and value != "python/python312.zip"):
        return True
    if (name.startswith((".env", "id_rsa", "id_ed25519", "id_ecdsa"))
            or name in {".npmrc", ".pypirc", "cookies", "cookies.txt", "cookies.json", "cookies.sqlite",
                        "cookies.sqlite-wal", "cookies.sqlite-shm", "cookies.sqlite-journal", "login data",
                        "local state", "web data", "secrets.json", "credentials.json", "token.json"}
            or name.endswith((".credentials", ".secret", ".secrets", ".token", ".tokens"))
            or name.startswith(("api_key.", "api-key.", "access_token.", "access-token.", "client_secret."))):
        return True
    if name in {"settings.json", "session.json", "tmdb_config.json", "cooldown_state.json", "plan_111477.json",
                "setup_done.flag", "app.pid", "cookies.txt", "cookies.sqlite", "login data", "local state", "web data",
                "secrets.json", "credentials.json", "token.json"}:
        return True
    return False


def main():
    if os.name != "nt":
        raise SystemExit("Build the Windows executables on your Windows development PC; no cross-compiled EXE is produced here.")
    version = app_version()
    print(f"WitAnime Downloader release build {version}")
    launcher, setup = build_executables()
    files = collect_allowlisted_files(launcher, setup)
    package, checksum, contents, names = make_package(files, version)
    inspect_package(package)
    print("\nRelease artifacts built and inspected (NOT uploaded):")
    for path in (setup, package, checksum, contents, DIST / "RELEASE_SECURITY_REPORT.txt"):
        print(f"  {path} ({path.stat().st_size:,} bytes)")
    print(f"Package entries: {len(names):,}. See {contents} for the exact package file list.")
    print("Next: inspect all artifacts, then manually create a GitHub Release and attach only:")
    print(f"  {SETUP_NAME}\n  {PACKAGE_NAME}\n  {CHECKSUM_NAME}")


if __name__ == "__main__":
    main()
