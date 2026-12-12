#!/usr/bin/env python3
"""Unified per-user installer and updater for WitAnime Downloader.

The same frozen Setup executable is used for first installation, in-app updates,
and uninstall. It downloads only the named Windows Release ZIP from the configured
public GitHub repository, verifies its detached SHA-256 sidecar and signed-by-hash
manifest, stages on the destination volume, then performs a rename-based swap.
"""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import zipfile
from pathlib import Path, PurePosixPath, PureWindowsPath
from urllib.parse import urlsplit

import requests
import tkinter as tk
from tkinter import ttk, messagebox

try:  # winreg exists only on Windows; importing this module remains testable elsewhere.
    import winreg
except ImportError:  # pragma: no cover - Windows-only integration
    winreg = None

APP_NAME = "WitAnime Downloader"
REPOSITORY = "MohammedL-dev/MP4-Downloader"
API_URL = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
PACKAGE_ASSET = "WitAnime-Downloader-Windows.zip"
CHECKSUM_ASSET = PACKAGE_ASSET + ".sha256"
SETUP_EXE = "WitAnime-Downloader-Setup.exe"
MAIN_EXE = "WitAnime Downloader.exe"
MANIFEST_NAME = "release-manifest.json"
USER_AGENT = "WitAnime-Downloader-Setup"
DEFAULT_INSTALL_DIR = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Programs" / APP_NAME
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\WitAnimeDownloader"
ALLOWED_DOWNLOAD_HOSTS = {"github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com"}
MAX_FILES = 12000
MAX_UNCOMPRESSED_BYTES = 3 * 1024 * 1024 * 1024
MAX_DOWNLOAD_BYTES = 2 * 1024 * 1024 * 1024
MIN_FREE_MARGIN = 160 * 1024 * 1024
WEBVIEW2_GUID = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
WEBVIEW2_BOOTSTRAPPER_URL = "https://go.microsoft.com/fwlink/p/?LinkId=2124703"
WEBVIEW2_ALLOWED_HOST_SUFFIXES = (".microsoft.com", ".microsoft.net")
MAX_WEBVIEW2_BOOTSTRAPPER_BYTES = 20 * 1024 * 1024


def version_tuple(value: str | None):
    match = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)(?:[-+][A-Za-z0-9.-]+)?", str(value or "").strip(), re.I)
    return tuple(int(x) for x in match.groups()) if match else None


def _asset_map(release: dict) -> dict[str, dict]:
    """Require the exact three public release assets; reject duplicates and extras."""
    expected = {SETUP_EXE, PACKAGE_ASSET, CHECKSUM_ASSET}
    result: dict[str, dict] = {}
    unexpected: list[str] = []
    for asset in release.get("assets") or []:
        name = str(asset.get("name") or "")
        if name not in expected:
            unexpected.append(name or "<unnamed asset>")
            continue
        if name in result:
            raise RuntimeError(f"The GitHub release contains duplicate asset {name!r}.")
        result[name] = asset
    missing = sorted(expected - set(result))
    if missing:
        raise RuntimeError("The latest release is missing required asset(s): " + ", ".join(missing))
    if unexpected:
        raise RuntimeError("The latest release contains unexpected assets; only Setup.exe, the Windows ZIP, "
                           "and its SHA-256 sidecar are allowed: " + ", ".join(unexpected[:10]))
    return result


def _trusted_github_url(url: str) -> bool:
    try:
        parsed = urlsplit(url)
        return parsed.scheme == "https" and (parsed.hostname or "").lower() in ALLOWED_DOWNLOAD_HOSTS
    except Exception:
        return False


def _trusted_release_asset_url(url: str) -> bool:
    try:
        parsed = urlsplit(str(url or ""))
        return (parsed.scheme == "https" and parsed.hostname == "github.com"
                and parsed.path.startswith(f"/{REPOSITORY}/releases/download/"))
    except Exception:
        return False


def webview2_version() -> str | None:
    """Return an installed Evergreen WebView2 Runtime version, if present."""
    if winreg is None:
        return None
    paths = (
        (winreg.HKEY_CURRENT_USER, rf"Software\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_GUID}"),
        (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_GUID}"),
        (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_GUID}"),
    )
    for hive, key_path in paths:
        try:
            with winreg.OpenKey(hive, key_path) as key:
                value, _ = winreg.QueryValueEx(key, "pv")
            parsed = version_tuple(str(value))
            if parsed and any(parsed):
                return str(value)
        except OSError:
            continue
    return None


def _verify_microsoft_authenticode(executable: Path) -> None:
    """Require a valid Windows Authenticode signature issued to Microsoft."""
    powershell = shutil.which("powershell.exe") or shutil.which("powershell")
    if not powershell:
        raise RuntimeError("Windows PowerShell is unavailable, so the Microsoft runtime installer cannot be signature-verified.")
    escaped = str(executable.resolve()).replace("'", "''")
    command = (
        f"$s = Get-AuthenticodeSignature -LiteralPath '{escaped}'; "
        "if ($s.Status -ne 'Valid' -or $s.SignerCertificate.Subject -notlike '*Microsoft Corporation*') { exit 1 }; exit 0"
    )
    result = subprocess.run(
        [powershell, "-NoProfile", "-NonInteractive", "-Command", command],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False, timeout=30,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode != 0:
        raise RuntimeError("The downloaded WebView2 bootstrapper does not have a valid Microsoft Authenticode signature.")


def ensure_webview2_runtime(progress=None, session=None) -> str | None:
    """Install the official Evergreen WebView2 Runtime per-user when missing.

    The bootstrapper is fetched from Microsoft's official HTTPS distribution URL,
    its final host and Authenticode signature are checked, and it runs unelevated.
    """
    if os.name != "nt":
        return None
    installed = webview2_version()
    if installed:
        return installed

    cache = Path(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()) / "WitAnimeDownloader" / "runtime-cache"
    cache.mkdir(parents=True, exist_ok=True)
    bootstrapper = cache / "MicrosoftEdgeWebView2Setup.exe"
    partial = bootstrapper.with_suffix(".exe.part")
    client = session or requests.Session()
    try:
        with client.get(WEBVIEW2_BOOTSTRAPPER_URL, headers={"User-Agent": USER_AGENT},
                        timeout=(10, 90), stream=True, allow_redirects=True) as response:
            response.raise_for_status()
            final_url = urlsplit(response.url)
            host = (final_url.hostname or "").lower()
            if final_url.scheme != "https" or not (host == "microsoft.com" or host.endswith(WEBVIEW2_ALLOWED_HOST_SUFFIXES)):
                raise RuntimeError("Microsoft's WebView2 download redirected to an untrusted host.")
            expected = int(response.headers.get("Content-Length") or 0)
            received = 0
            with partial.open("wb") as stream:
                for chunk in response.iter_content(256 * 1024):
                    if not chunk:
                        continue
                    received += len(chunk)
                    if received > MAX_WEBVIEW2_BOOTSTRAPPER_BYTES:
                        raise RuntimeError("The WebView2 bootstrapper exceeded the expected download size.")
                    stream.write(chunk)
                    if progress:
                        progress("Downloading Microsoft's WebView2 runtime", received, expected)
            if not received or (expected and received != expected):
                raise RuntimeError("The WebView2 bootstrapper download was incomplete.")
        _verify_microsoft_authenticode(partial)
        partial.replace(bootstrapper)
        if progress:
            progress("Installing Microsoft's WebView2 runtime", 0, 0)
        result = subprocess.run(
            [str(bootstrapper), "/silent", "/install"], check=False, timeout=600,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        # WebView2 setup may return 0 or a reboot-required success code.
        if result.returncode not in (0, 3010, 1641):
            detail = (result.stderr or result.stdout or b"").decode("utf-8", "replace")[-1000:]
            raise RuntimeError(f"The Microsoft WebView2 installer failed ({result.returncode}). {detail}")
        installed = webview2_version()
        if not installed:
            raise RuntimeError("Microsoft's installer finished, but the WebView2 Runtime was not detected in the registry.")
        return installed
    finally:
        partial.unlink(missing_ok=True)
        bootstrapper.unlink(missing_ok=True)


def fetch_latest_release(session=None, timeout=(5, 15)) -> dict:
    """Fetch the latest stable GitHub release and enforce the fixed asset contract."""
    client = session or requests.Session()
    response = client.get(API_URL, headers={"Accept": "application/vnd.github+json", "User-Agent": USER_AGENT},
                          timeout=timeout)
    if response.status_code == 403 and response.headers.get("X-RateLimit-Remaining") == "0":
        raise RuntimeError("GitHub's public API rate limit has been reached. Please try again later.")
    if response.status_code == 404:
        raise RuntimeError("No stable GitHub Release exists yet. The maintainer must publish the first Windows release.")
    response.raise_for_status()
    release = response.json()
    if release.get("draft") or release.get("prerelease"):
        raise RuntimeError("GitHub did not return a stable, published release.")
    tag = str(release.get("tag_name") or "").strip()
    if not re.fullmatch(r"v?\d+\.\d+\.\d+", tag, re.I):
        raise RuntimeError("The latest release tag is not a stable semantic version.")
    assets = _asset_map(release)
    for name in (SETUP_EXE, PACKAGE_ASSET, CHECKSUM_ASSET):
        url = str(assets[name].get("browser_download_url") or "")
        if not _trusted_release_asset_url(url):
            raise RuntimeError(f"The release asset URL for {name} is not the expected HTTPS GitHub Release URL.")
    return {
        "tag": tag,
        "version": tag.lstrip("v"),
        "name": str(release.get("name") or tag),
        "notes": str(release.get("body") or "")[:8000],
        "html_url": str(release.get("html_url") or ""),
        "setup": assets[SETUP_EXE],
        "package": assets[PACKAGE_ASSET],
        "checksum": assets[CHECKSUM_ASSET],
    }


DOWNLOAD_MAX_ATTEMPTS = 4
DOWNLOAD_TIMEOUT = (30, 120)  # connect, read; release-assets can be slow to establish a TLS connection
RETRYABLE_HTTP_STATUSES = {408, 425, 429, 500, 502, 503, 504}


def _download_asset(asset: dict, destination: Path, session=None, progress=None, label="Downloading") -> None:
    """Download a trusted GitHub asset with bounded retries for transient network failures."""
    url = str(asset.get("browser_download_url") or "")
    if not url.startswith(f"https://github.com/{REPOSITORY}/releases/download/"):
        raise RuntimeError("Refusing an asset URL that is not from the configured GitHub release.")
    client = session or requests.Session()
    destination.parent.mkdir(parents=True, exist_ok=True)
    temp = destination.with_suffix(destination.suffix + ".part")
    last_network_error = None

    for attempt in range(1, DOWNLOAD_MAX_ATTEMPTS + 1):
        temp.unlink(missing_ok=True)
        try:
            with client.get(url, headers={"User-Agent": USER_AGENT}, timeout=DOWNLOAD_TIMEOUT, stream=True,
                            allow_redirects=True) as response:
                status = int(getattr(response, "status_code", 200))
                if status in RETRYABLE_HTTP_STATUSES:
                    if attempt < DOWNLOAD_MAX_ATTEMPTS:
                        retry_after = response.headers.get("Retry-After", "")
                        try:
                            delay = min(8.0, max(0.5, float(retry_after)))
                        except (TypeError, ValueError):
                            delay = min(6.0, 0.75 * (2 ** (attempt - 1)))
                        time.sleep(delay)
                        continue
                    raise RuntimeError(
                        f"{label} failed because GitHub returned HTTP {status} after {DOWNLOAD_MAX_ATTEMPTS} attempts."
                    )
                response.raise_for_status()
                if not _trusted_github_url(response.url):
                    raise RuntimeError("GitHub redirected the download to an untrusted host.")
                expected = int(response.headers.get("Content-Length") or asset.get("size") or 0)
                received = 0
                with temp.open("wb") as stream:
                    for chunk in response.iter_content(1024 * 1024):
                        if not chunk:
                            continue
                        received += len(chunk)
                        if received > MAX_DOWNLOAD_BYTES:
                            raise RuntimeError("The release asset exceeds the supported download size.")
                        if expected and received > expected:
                            raise RuntimeError("The downloaded asset exceeded its advertised size.")
                        stream.write(chunk)
                        if progress:
                            progress(label, received, expected)
                if expected and received != expected:
                    raise requests.exceptions.ConnectionError(
                        "The download ended before the complete GitHub asset was received."
                    )
            temp.replace(destination)
            return
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError,
                requests.exceptions.ChunkedEncodingError) as exc:
            last_network_error = exc
            temp.unlink(missing_ok=True)
            if attempt < DOWNLOAD_MAX_ATTEMPTS:
                time.sleep(min(6.0, 0.75 * (2 ** (attempt - 1))))
                continue
            break
        except Exception:
            temp.unlink(missing_ok=True)
            raise

    # Do not expose the signed release-assets URL (which contains a long-lived token)
    # in the UI. The user needs a useful explanation, not hundreds of URL characters.
    raise RuntimeError(
        f"{label} could not connect to GitHub's release server after {DOWNLOAD_MAX_ATTEMPTS} attempts. "
        "Check your internet connection and try again."
    ) from last_network_error


def parse_sha256_sidecar(data: bytes, expected_name=PACKAGE_ASSET) -> str:
    text = data.decode("ascii", errors="strict").strip()
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) != 1:
        raise ValueError("The SHA-256 sidecar must contain exactly one checksum line.")
    match = re.fullmatch(r"([0-9a-fA-F]{64})(?:\s+\*?(.+))?", lines[0])
    if not match:
        raise ValueError("The release SHA-256 sidecar is malformed.")
    filename = (match.group(2) or expected_name).strip()
    if filename != expected_name:
        raise ValueError("The SHA-256 file names a different package than the required Windows asset.")
    return match.group(1).lower()


def safe_archive_path(value: str) -> str:
    text = str(value or "").replace("\\", "/")
    p = PurePosixPath(text)
    wp = PureWindowsPath(text)
    if (not text or "\x00" in text or text.startswith("/") or p.is_absolute() or wp.is_absolute()
            or wp.drive or p.as_posix() != text or any(part in ("", ".", "..") for part in p.parts)
            or any(":" in part for part in p.parts)):
        raise ValueError(f"Unsafe path inside release package: {value!r}")
    # Windows device names and ambiguous trailing dots/spaces are not valid release paths.
    for part in p.parts:
        stem = part.split(".", 1)[0].upper()
        if part.endswith((".", " ")) or stem in {"CON", "PRN", "AUX", "NUL"} \
                or re.fullmatch(r"COM[1-9]|LPT[1-9]", stem):
            raise ValueError(f"Invalid Windows path inside release package: {value!r}")
    return p.as_posix()


def is_private_release_path(relative: str) -> bool:
    # This exact public CA bundle is needed by requests for HTTPS verification.
    if str(relative).replace("\\", "/").lower() == "python/lib/site-packages/certifi/cacert.pem":
        return False
    parts = [p.lower() for p in PurePosixPath(relative).parts]
    name = parts[-1] if parts else ""
    if len(parts) > 1 and parts[0] == "python" and parts[1] == "scripts":
        return True
    banned_anywhere = {".git", ".github-private", "__pycache__", ".pytest_cache", ".venv", "venv", ".links"}
    banned_root = {"tests", "test", "test_data", "qa", "dist", "build", "downloads", "backups", "logs",
                   "browser_profile", "browser_profile_111477", "index_cache", "screenshots", "screen-shots",
                   "captures", "recordings"}
    banned_names = {"settings.json", "session.json", "tmdb_config.json", "cooldown_state.json",
                    "plan_111477.json", "witanime_media.db", "witanime_media.db-wal",
                    "witanime_media.db-shm", "cookies.txt", "cookies.sqlite", "login data",
                    "local state", "secrets.json", "credentials.json", "token.json", ".npmrc", ".pypirc"}
    if any(part in banned_anywhere or part.startswith("winldd-") for part in parts) or (parts and parts[0] in banned_root):
        return True
    if (name in banned_names or name in {"cookies", "cookies.json", "cookies.sqlite-wal", "cookies.sqlite-shm",
                                         "cookies.sqlite-journal"} or name == ".env" or name.startswith(".env.")):
        return True
    if (name.endswith((".pem", ".key", ".p12", ".pfx", ".jks", ".ppk", ".p8", ".kdbx",
                       ".credentials", ".secret", ".secrets", ".token", ".tokens"))
            or name.startswith(("id_rsa", "id_ed25519", "id_ecdsa", "api_key.", "api-key.",
                                "access_token.", "access-token.", "client_secret."))):
        return True
    if any("profile" in part for part in parts[:-1]):
        return True
    if name.endswith((".db", ".sqlite", ".sqlite3", ".log", ".tmp", ".temp", ".bak", ".old", ".pyc", ".pyo",
                      "-wal", "-shm", "-journal", ".mp4", ".mkv", ".avi", ".mov", ".wmv", ".m4v",
                      ".mpeg", ".mpg", ".webm", ".mp3", ".m4a", ".aac", ".flac", ".wav", ".ogg")):
        return True
    if name.endswith((".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz")) and relative != "python/python312.zip":
        return True
    return False


def validate_release_archive(bundle_path: Path, expected_version: str) -> tuple[dict, list[tuple[str, str]]]:
    """Validate every archive member and manifest hash before extracting any bytes."""
    with zipfile.ZipFile(bundle_path, "r") as archive:
        infos = archive.infolist()
        if len(infos) > MAX_FILES:
            raise ValueError("The release package contains an unreasonable number of files.")
        file_infos = [info for info in infos if not info.is_dir()]
        names, normalized = set(), set()
        total = 0
        for info in file_infos:
            rel = safe_archive_path(info.filename)
            key = rel.casefold()
            if key in normalized:
                raise ValueError(f"The release package contains duplicate paths: {rel}")
            normalized.add(key)
            names.add(rel)
            if is_private_release_path(rel):
                raise ValueError(f"The release package contains a prohibited data/build file: {rel}")
            mode = (info.external_attr >> 16) & 0xFFFF
            if (mode & 0o170000) == 0o120000:
                raise ValueError(f"The release package contains a symbolic link: {rel}")
            if info.flag_bits & 0x1:
                raise ValueError("Encrypted ZIP members are not supported.")
            total += info.file_size
            if total > MAX_UNCOMPRESSED_BYTES:
                raise ValueError("The release package is larger than the supported extraction limit.")
        if MANIFEST_NAME not in names:
            raise ValueError("The Windows package is missing its release manifest.")
        try:
            manifest = json.loads(archive.read(MANIFEST_NAME).decode("utf-8"))
        except Exception as exc:
            raise ValueError(f"The release manifest is invalid: {exc}") from exc
        version = str(manifest.get("version") or "")
        expected = str(expected_version).strip()
        expected = expected[1:] if expected.lower().startswith("v") else expected
        if not re.fullmatch(r"\d+\.\d+\.\d+", version) or version != expected:
            raise ValueError("The package version does not exactly match the latest stable GitHub Release tag.")
        entries = manifest.get("files")
        if not isinstance(entries, list) or not entries or len(entries) > MAX_FILES:
            raise ValueError("The release manifest has an invalid file list.")
        declared = set()
        verified = []
        for item in entries:
            if not isinstance(item, dict):
                raise ValueError("The release manifest contains an invalid entry.")
            rel = safe_archive_path(item.get("path"))
            if rel == MANIFEST_NAME:
                raise ValueError("The manifest may not list itself as a payload file.")
            if is_private_release_path(rel):
                raise ValueError(f"The manifest includes a prohibited path: {rel}")
            if rel in declared:
                raise ValueError(f"The manifest repeats a file: {rel}")
            declared.add(rel)
            digest = str(item.get("sha256") or "").lower()
            if not re.fullmatch(r"[0-9a-f]{64}", digest):
                raise ValueError(f"The manifest has an invalid SHA-256 value for {rel}.")
            if rel not in names:
                raise ValueError(f"The package is missing a manifest file: {rel}")
            info = next(i for i in file_infos if i.filename == rel)
            actual = hashlib.sha256()
            with archive.open(info, "r") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    actual.update(chunk)
            if actual.hexdigest() != digest:
                raise ValueError(f"The package file failed SHA-256 verification: {rel}")
            verified.append((rel, digest))
        if declared != names - {MANIFEST_NAME}:
            extra = sorted((names - {MANIFEST_NAME}) - declared)
            missing = sorted(declared - (names - {MANIFEST_NAME}))
            raise ValueError(f"The package contains unmanifested or missing files (extra={extra[:3]}, missing={missing[:3]}).")
        required = {MAIN_EXE, SETUP_EXE, "launcher.py", "witanime_gui.py", "app_backend.py", "app_data.py",
                    "python/python.exe", "python/pythonw.exe", "python/python312.dll"}
        absent = sorted(required - declared)
        if absent:
            raise ValueError("The package is incomplete; missing required file(s): " + ", ".join(absent))
        if not any(path.startswith("browsers/") and path.lower().endswith("chrome.exe") for path, _ in verified):
            raise ValueError("The package is missing its bundled Chromium browser.")
        if not any(path.startswith("browsers/") and "ffmpeg" in path.lower() and path.lower().endswith(".exe")
                   for path, _ in verified):
            raise ValueError("The package is missing its bundled FFmpeg executable.")
        return manifest, verified


def _github_sha256(asset: dict) -> str | None:
    """Return a validated SHA-256 published in GitHub's Release Asset API metadata."""
    digest = str((asset or {}).get("digest") or "").strip().lower()
    if not digest:
        return None
    match = re.fullmatch(r"sha256:([0-9a-f]{64})", digest)
    if not match:
        raise ValueError("GitHub returned an unsupported or malformed package digest.")
    return match.group(1)


def verify_downloaded_package(bundle: Path, checksum_file: Path | None, release: dict) -> tuple[dict, list[tuple[str, str]]]:
    """Verify against GitHub's API digest, falling back to the detached sidecar if needed."""
    github_sha = _github_sha256(release.get("package") or {})
    sidecar_sha = None
    if checksum_file is not None and checksum_file.is_file():
        sidecar_sha = parse_sha256_sidecar(checksum_file.read_bytes())
    expected_sha = github_sha or sidecar_sha
    if not expected_sha:
        raise ValueError("No trusted SHA-256 checksum is available for the Windows package.")
    if github_sha and sidecar_sha and github_sha != sidecar_sha:
        raise ValueError("The checksum sidecar does not match GitHub's published asset digest.")

    actual_sha = hashlib.sha256()
    with bundle.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            actual_sha.update(chunk)
    if actual_sha.hexdigest() != expected_sha:
        raise ValueError("The Windows package failed its published SHA-256 checksum.")
    return validate_release_archive(bundle, release["version"])


def download_and_verify_release(release: dict, work_dir: Path, progress=None, session=None):
    """Use the API-published digest where available, avoiding a second fragile download."""
    work_dir.mkdir(parents=True, exist_ok=True)
    bundle = work_dir / PACKAGE_ASSET
    checksum = work_dir / CHECKSUM_ASSET
    has_api_digest = _github_sha256(release.get("package") or {}) is not None
    if not has_api_digest:
        # Older GitHub API responses may not include asset.digest; remain fail-closed
        # and retrieve the detached checksum with the same retry protections.
        _download_asset(release["checksum"], checksum, session=session, progress=progress,
                        label="Downloading checksum")
    _download_asset(release["package"], bundle, session=session, progress=progress,
                    label="Downloading application")
    manifest, verified = verify_downloaded_package(bundle, checksum if checksum.exists() else None, release)
    return bundle, manifest, verified


def request_close_pid(pid: int) -> None:
    """Send WM_CLOSE to windows owned by a process; never force-kill during install."""
    if os.name != "nt" or pid <= 0:
        return
    try:
        user32 = ctypes.windll.user32
        callback_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        def visit(hwnd, _):
            process_id = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(process_id))
            if process_id.value == int(pid) and user32.IsWindowVisible(hwnd):
                user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
            return True
        callback = callback_type(visit)
        user32.EnumWindows(callback, 0)
    except Exception:
        pass


def _wait_for_pid_exit(pid: int, timeout: int = 120) -> bool:
    if pid <= 0:
        return True
    if os.name != "nt":
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
            except OSError:
                return True
            time.sleep(0.25)
        return False
    kernel = ctypes.windll.kernel32
    handle = kernel.OpenProcess(0x00100000 | 0x1000, False, int(pid))
    if not handle:
        return True
    try:
        result = kernel.WaitForSingleObject(handle, int(timeout * 1000))
        return result == 0
    finally:
        kernel.CloseHandle(handle)


def _extract_verified(bundle: Path, staging: Path, verified: list[tuple[str, str]], progress=None):
    wanted = {path for path, _ in verified}
    staging.mkdir(parents=True, exist_ok=False)
    with zipfile.ZipFile(bundle, "r") as archive:
        infos = {safe_archive_path(i.filename): i for i in archive.infolist() if not i.is_dir()}
        for index, rel in enumerate(sorted(wanted)):
            info = infos[rel]
            destination = staging.joinpath(*PurePosixPath(rel).parts)
            destination.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info, "r") as src, destination.open("xb") as dst:
                shutil.copyfileobj(src, dst, 1024 * 1024)
            if progress:
                progress("Extracting application", index + 1, len(wanted))


LEGACY_DATA_FILES = ("settings.json", "witanime_media.db", "witanime_media.db-wal",
                     "witanime_media.db-shm", "session.json", "plan_111477.json",
                     "cooldown_state.json", "tmdb_config.json", "setup_done.flag")
LEGACY_DATA_DIRS = ("downloads", "browser_profile", "browser_profile_111477", "index_cache")


def _legacy_custom_directories(install_dir: Path, data_dir: Path) -> list[Path]:
    """Find user-selected directories lexically located inside the old app folder."""
    settings_file = data_dir / "settings.json"
    if not settings_file.is_file():
        settings_file = install_dir / "settings.json"
    try:
        settings = json.loads(settings_file.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return []
    values = []
    for key in ("dir", "dir_idx"):
        if isinstance(settings.get(key), str) and settings[key].strip():
            values.append(settings[key])
    folders = settings.get("lib_folders")
    if isinstance(folders, list):
        values.extend(value for value in folders if isinstance(value, str) and value.strip())
    install_root = install_dir.resolve()
    relatives: set[Path] = set()
    for value in values:
        try:
            absolute = Path(os.path.abspath(str(Path(value).expanduser())))
            relative = absolute.relative_to(install_root)
            if relative != Path(".") and (install_dir / relative).is_dir():
                relatives.add(relative)
        except (OSError, ValueError):
            continue
    return sorted(relatives, key=lambda item: item.as_posix().casefold())


def _assert_no_reparse_points(source: Path) -> None:
    """Do not guess how a custom junction/symlink should be relocated."""
    for current, dirs, files in os.walk(source, followlinks=False):
        for name in dirs + files:
            candidate = Path(current) / name
            is_junction = getattr(candidate, "is_junction", lambda: False)
            if candidate.is_symlink() or is_junction():
                raise RuntimeError(
                    "A user-data folder inside the old application contains a symbolic link or junction. "
                    "The update was cancelled before replacing files so the original data remains safe. "
                    "Move that linked folder outside the application directory, then retry."
                )


def _copy_directory_missing(source: Path, destination: Path) -> None:
    """Merge a directory tree without overwriting any existing user file."""
    _assert_no_reparse_points(source)
    destination.mkdir(parents=True, exist_ok=True)
    for current, dirs, files in os.walk(source, followlinks=False):
        current_path = Path(current)
        relative = current_path.relative_to(source)
        target_dir = destination / relative
        target_dir.mkdir(parents=True, exist_ok=True)
        for name in dirs:
            (target_dir / name).mkdir(parents=True, exist_ok=True)
        for name in files:
            src = current_path / name
            dst = target_dir / name
            if not dst.exists():
                shutil.copy2(src, dst)


def preserve_legacy_user_data(install_dir: Path) -> Path:
    """Copy legacy in-install state to per-user storage without touching the source.

    The original files stay inside the previous installation directory until the
    new version has passed its startup health check. This is essential for rollback:
    an older version may still expect its data beside the executable.
    """
    configured = os.environ.get("WITDL_USER_DATA_DIR")
    base = Path(os.environ.get("APPDATA") or os.environ.get("LOCALAPPDATA") or Path.home())
    data_dir = Path(configured).expanduser() if configured else base / APP_NAME
    data_dir.mkdir(parents=True, exist_ok=True)

    for name in LEGACY_DATA_FILES:
        src, dst = install_dir / name, data_dir / name
        if src.is_file() and not dst.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)

    # Copy missing entries only. Never move/delete the old tree before commit.
    directory_names = set(LEGACY_DATA_DIRS)
    directory_names.update(rel.as_posix() for rel in _legacy_custom_directories(install_dir, data_dir))
    for name in sorted(directory_names, key=str.casefold):
        src, dst = install_dir / name, data_dir / name
        if src.is_dir():
            _copy_directory_missing(src, dst)

    # Remap only settings paths that pointed inside the old install folder; user-selected
    # locations elsewhere (for example Downloads\WitAnime) remain unchanged.
    settings_file = data_dir / "settings.json"
    if settings_file.is_file():
        try:
            saved = json.loads(settings_file.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                changed = False
                for key in ("dir", "dir_idx"):
                    value = saved.get(key)
                    if isinstance(value, str) and value.strip():
                        try:
                            old_path = Path(os.path.abspath(str(Path(value).expanduser())))
                            relative = old_path.relative_to(install_dir.resolve())
                            saved[key] = str(data_dir / relative)
                            changed = True
                        except (ValueError, OSError):
                            pass
                folders = saved.get("lib_folders")
                if isinstance(folders, list):
                    remapped = []
                    for value in folders:
                        try:
                            rel = Path(os.path.abspath(str(Path(str(value)).expanduser()))).relative_to(install_dir.resolve())
                            remapped.append(str(data_dir / rel)); changed = True
                        except (ValueError, OSError):
                            remapped.append(value)
                    saved["lib_folders"] = remapped
                if changed:
                    temp = settings_file.with_suffix(".migration.tmp")
                    temp.write_text(json.dumps(saved, indent=2, ensure_ascii=False), encoding="utf-8")
                    temp.replace(settings_file)
        except (OSError, ValueError, TypeError):
            # Keep unrecognized settings untouched; the original remains in the backup.
            pass

    log_dir = data_dir / "logs"
    log_dir.mkdir(exist_ok=True)
    for name in ("gui_error.log", "crash.log"):
        src, dst = install_dir / name, log_dir / name
        if src.is_file() and not dst.exists():
            shutil.copy2(src, dst)
    return data_dir


def _legacy_copy_bytes(install_dir: Path, data_dir: Path) -> int:
    total = 0
    for name in LEGACY_DATA_FILES:
        src, dst = install_dir / name, data_dir / name
        if src.is_file() and not dst.exists():
            total += src.stat().st_size
    directory_names = set(LEGACY_DATA_DIRS)
    directory_names.update(rel.as_posix() for rel in _legacy_custom_directories(install_dir, data_dir))
    seen_sources: set[str] = set()
    for name in sorted(directory_names, key=str.casefold):
        src, dst = install_dir / name, data_dir / name
        if not src.is_dir():
            continue
        identity = os.path.normcase(str(src.resolve()))
        if identity in seen_sources:
            continue
        seen_sources.add(identity)
        _assert_no_reparse_points(src)
        for current, _dirs, files in os.walk(src, followlinks=False):
            current_path = Path(current)
            relative = current_path.relative_to(src)
            target_dir = dst / relative
            for filename in files:
                source_file = current_path / filename
                target_file = target_dir / filename
                if not target_file.exists():
                    total += source_file.stat().st_size
    for name in ("gui_error.log", "crash.log", "probe_report.txt"):
        src, dst = install_dir / name, data_dir / "logs" / name
        if src.is_file() and not dst.exists():
            total += src.stat().st_size
    return total


def perform_install(bundle: Path, verified: list[tuple[str, str]], target_dir: Path,
                    progress=None) -> tuple[Path, Path | None]:
    """Stage on target volume, then swap directory names with rollback on any error."""
    unresolved_target = Path(target_dir).expanduser()
    if unresolved_target.exists() and _is_reparse_point(unresolved_target):
        raise RuntimeError("The installation folder is a symbolic link or junction. Setup stopped without changing it.")
    target = unresolved_target.resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    data_base = Path(os.environ.get("APPDATA") or os.environ.get("LOCALAPPDATA") or Path.home())
    configured_data = os.environ.get("WITDL_USER_DATA_DIR")
    data_dir = Path(configured_data).expanduser() if configured_data else data_base / APP_NAME
    data_dir.mkdir(parents=True, exist_ok=True)
    legacy_bytes = _legacy_copy_bytes(target, data_dir) if target.exists() else 0
    disk_target = shutil.disk_usage(target.parent)
    disk_data = shutil.disk_usage(data_dir)
    with zipfile.ZipFile(bundle, "r") as archive:
        expanded = sum(i.file_size for i in archive.infolist() if not i.is_dir())
    same_volume = target.parent.resolve().anchor.casefold() == data_dir.resolve().anchor.casefold()
    if same_volume:
        required = expanded + legacy_bytes + MIN_FREE_MARGIN
        available = disk_target.free
        label = str(target.parent.drive or target.parent)
    else:
        required = expanded + MIN_FREE_MARGIN
        available = disk_target.free
        label = str(target.parent.drive or target.parent)
        if legacy_bytes and disk_data.free < legacy_bytes + MIN_FREE_MARGIN:
            need = legacy_bytes + MIN_FREE_MARGIN - disk_data.free
            raise OSError(f"Not enough free space for preserving existing user data on {data_dir}: "
                          f"{need / (1024**2):.0f} MB more is required.")
    if available < required:
        raise OSError(f"Not enough free space on {label}: {(required - available) / (1024**2):.0f} MB more is required. "
                      "Your existing installation has not been changed.")
    # Preserve data only after the free-space preflight has succeeded. Source files
    # remain in the old installation until the replacement passes its health check.
    if target.exists():
        preserve_legacy_user_data(target)

    stage = target.parent / f".{target.name}.staging-{uuid.uuid4().hex}"
    backup = None
    try:
        _extract_verified(bundle, stage, verified, progress)
        if not (stage / MAIN_EXE).is_file() or not (stage / SETUP_EXE).is_file():
            raise RuntimeError("The staged application is incomplete; existing installation was not changed.")
        if target.exists():
            backup = target.parent / f".{target.name}.previous-{int(time.time())}-{uuid.uuid4().hex[:8]}"
            target.replace(backup)
        try:
            stage.replace(target)
        except Exception:
            if backup and backup.exists() and not target.exists():
                backup.replace(target)
            raise
        if progress:
            progress("Installation files committed", 1, 1)
        return target, backup
    except Exception:
        shutil.rmtree(stage, ignore_errors=True)
        if backup and backup.exists() and not target.exists():
            try:
                backup.replace(target)
            except OSError:
                pass
        raise


def get_registered_install_dir() -> Path | None:
    if winreg is None:
        return None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as key:
            value, _ = winreg.QueryValueEx(key, "InstallLocation")
            display_name, _ = winreg.QueryValueEx(key, "DisplayName")
        path = Path(value)
        if str(display_name).strip() != APP_NAME:
            return None
        return path if path.is_dir() else None
    except OSError:
        return None


def _is_reparse_point(path: Path) -> bool:
    """Detect symlinks and Windows junctions without following them."""
    try:
        if path.is_symlink():
            return True
        stat_result = path.lstat()
        attributes = getattr(stat_result, "st_file_attributes", 0)
        return bool(attributes & 0x400)  # FILE_ATTRIBUTE_REPARSE_POINT
    except OSError:
        return False


def is_known_installation(path: Path) -> bool:
    """Identify an existing legacy install by application files, not folder name alone."""
    path = Path(path)
    required = (
        path / "app_backend.py",
        path / "witanime_gui.py",
        path / "witanime_dl.py",
        path / "ui" / "index.html",
    )
    if not path.is_dir() or not all(item.is_file() for item in required):
        return False
    try:
        backend = (path / "app_backend.py").read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return False
    return bool(re.search(r"^APP_VERSION\s*=\s*['\"]\d+\.\d+\.\d+['\"]", backend, re.M))


def validate_install_target(path: Path, registered: bool = False) -> None:
    """Refuse to replace an unrelated directory that happens to share the default name."""
    path = Path(path).expanduser()
    if not path.exists():
        return
    if not path.is_dir():
        raise RuntimeError(f"Setup found a file where the install folder should be: {path}. "
                           "Nothing was changed; move that file and run Setup again.")
    if _is_reparse_point(path):
        raise RuntimeError(f"Setup will not replace a symbolic link or junction: {path}. Nothing was changed.")
    if not is_known_installation(path):
        raise RuntimeError(
            f"A folder already exists at the expected install location, but it does not contain a recognizable "
            f"WitAnime Downloader installation (even if an uninstall registry entry exists):\n{path}\n\n"
            "Setup stopped rather than replacing unrelated files. Rename or move that folder yourself only after "
            "checking its contents, then run Setup again."
        )


def _shell_folder(name: str) -> Path:
    if winreg is not None:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as key:
                value, _ = winreg.QueryValueEx(key, name)
            return Path(os.path.expandvars(value))
        except OSError:
            pass
    if name == "Desktop":
        return Path.home() / "Desktop"
    return Path(os.environ.get("APPDATA") or Path.home()) / "Microsoft" / "Windows" / "Start Menu" / "Programs"


def create_shortcut(target: Path, shortcut: Path, icon: Path, working_dir: Path, arguments: str = "") -> bool:
    if os.name != "nt":
        return
    shortcut.parent.mkdir(parents=True, exist_ok=True)
    def vbs_escape(value: str) -> str:
        return value.replace('"', '""')
    script = (
        'Set shell = CreateObject("WScript.Shell")\n'
        f'Set link = shell.CreateShortcut("{vbs_escape(str(shortcut))}")\n'
        f'link.TargetPath = "{vbs_escape(str(target))}"\n'
        f'link.WorkingDirectory = "{vbs_escape(str(working_dir))}"\n'
        f'link.Arguments = "{vbs_escape(arguments)}"\n'
        f'link.IconLocation = "{vbs_escape(str(icon))},0"\n'
        'link.Save\n'
    )
    temp = Path(os.environ.get("TEMP") or tempfile.gettempdir()) / f"witanime-shortcut-{uuid.uuid4().hex}.vbs"
    try:
        temp.write_text(script, encoding="utf-8")
        subprocess.run(["cscript.exe", "//nologo", str(temp)], check=True, stdout=subprocess.DEVNULL,
                       stderr=subprocess.PIPE, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return True
    except Exception:
        return False
    finally:
        temp.unlink(missing_ok=True)


def register_application(target: Path, version: str) -> None:
    if winreg is None:
        return
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as key:
            values = {
                "DisplayName": ("WitAnime Downloader", winreg.REG_SZ),
                "DisplayVersion": (version.lstrip("v"), winreg.REG_SZ),
                "Publisher": ("WitAnime Project", winreg.REG_SZ),
                "InstallLocation": (str(target), winreg.REG_SZ),
                "DisplayIcon": (f"{target / 'ui' / 'icon.ico'},0", winreg.REG_SZ),
                "UninstallString": (f'"{target / SETUP_EXE}" --uninstall', winreg.REG_SZ),
                "NoModify": (1, winreg.REG_DWORD),
                "NoRepair": (1, winreg.REG_DWORD),
            }
            for name, (value, kind) in values.items():
                winreg.SetValueEx(key, name, 0, kind, value)
    except OSError:
        pass


def create_all_shortcuts(target: Path) -> bool:
    if os.name != "nt":
        return True
    exe = target / MAIN_EXE
    icon = target / "ui" / "icon.ico"
    desktop = _shell_folder("Desktop") / f"{APP_NAME}.lnk"
    start = _shell_folder("Programs") / APP_NAME
    results = (
        create_shortcut(exe, desktop, icon, target),
        create_shortcut(exe, start / f"{APP_NAME}.lnk", icon, target),
        create_shortcut(target / SETUP_EXE, start / "Uninstall WitAnime Downloader.lnk", icon, target, "--uninstall"),
    )
    return all(results)


def _read_app_pid(data_dir: Path) -> int | None:
    path = data_dir / "app.pid"
    try:
        value = int(path.read_text(encoding="ascii").strip())
        if value > 0:
            return value
    except Exception:
        pass
    return None


def _find_running_app_pid() -> int | None:
    """Find older app versions that predate the per-user app.pid file."""
    if os.name != "nt":
        return None
    found = []
    try:
        user32 = ctypes.windll.user32
        callback_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def visit(hwnd, _):
            if not user32.IsWindowVisible(hwnd):
                return True
            title = ctypes.create_unicode_buffer(512)
            user32.GetWindowTextW(hwnd, title, len(title))
            if "witanime downloader" in title.value.casefold():
                process_id = ctypes.c_ulong()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(process_id))
                if process_id.value and process_id.value != os.getpid():
                    found.append(int(process_id.value))
            return True

        callback = callback_type(visit)
        user32.EnumWindows(callback, 0)
    except Exception:
        return None
    return found[0] if found else None


def _kill_pid_tree(pid: int) -> None:
    if os.name == "nt":
        subprocess.run(["taskkill.exe", "/PID", str(pid), "/T", "/F"], stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    else:
        try:
            os.kill(pid, 15)
        except OSError:
            pass


def _launch_app(target: Path, health_file: Path | None = None, pid_file: Path | None = None):
    exe = target / MAIN_EXE
    if not exe.is_file():
        raise RuntimeError("The installed application launcher is missing.")
    env = os.environ.copy()
    if health_file:
        env["WITDL_UPDATE_HEALTH_FILE"] = str(health_file)
    if pid_file:
        env["WITDL_UPDATE_APP_PID_FILE"] = str(pid_file)
    return subprocess.Popen([str(exe)], cwd=str(target), env=env,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def wait_for_health(health_file: Path, pid_file: Path, timeout=60) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if health_file.is_file():
            return True
        try:
            pid = int(pid_file.read_text(encoding="ascii").strip())
            if pid > 0 and os.name == "nt":
                # Process disappearance before UI readiness is a startup failure.
                handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
                if not handle:
                    return False
                ctypes.windll.kernel32.CloseHandle(handle)
        except FileNotFoundError:
            pass
        except Exception:
            pass
        time.sleep(0.3)
    return health_file.is_file()


def rollback_install(target: Path, backup: Path, pid_file: Path | None = None) -> None:
    if pid_file and pid_file.exists():
        try:
            pid = int(pid_file.read_text(encoding="ascii").strip())
            _kill_pid_tree(pid)
            if not _wait_for_pid_exit(pid, timeout=20):
                raise RuntimeError("The updated application process could not be closed; the old version remains available.")
        except RuntimeError:
            raise
        except Exception:
            pass
    failed = target.parent / f".{target.name}.failed-{int(time.time())}-{uuid.uuid4().hex[:6]}"
    if target.exists():
        target.replace(failed)
    if backup.exists():
        backup.replace(target)
    shutil.rmtree(failed, ignore_errors=True)


def _copy_self_to_temp_and_run(arguments: list[str]) -> None:
    source = Path(sys.executable).resolve()
    temp_root = Path(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()) / "WitAnimeDownloader" / "installer-cache"
    temp_root.mkdir(parents=True, exist_ok=True)
    destination = temp_root / f"Setup-{uuid.uuid4().hex}.exe"
    shutil.copy2(source, destination)
    flags = getattr(subprocess, "DETACHED_PROCESS", 0x00000008) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200) | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    subprocess.Popen([str(destination), *arguments], cwd=str(temp_root), creationflags=flags,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)


# ---------------------------------------------------------------------------
# Setup window design (dark, DPI-aware). Pure presentation: no install logic.
# ---------------------------------------------------------------------------
def format_setup_failure(error: Exception) -> str:
    """Turn low-level installer failures into concise, non-sensitive UI messages."""
    if isinstance(error, requests.exceptions.ConnectTimeout):
        return ("Couldn't connect to GitHub's download server. This is usually temporary. "
                "Check your internet connection, then choose Try again.\n\nNothing was installed.")
    if isinstance(error, requests.exceptions.ReadTimeout):
        return ("GitHub's download server stopped responding before the download finished. "
                "Check your connection, then choose Try again.\n\nNothing was installed.")
    if isinstance(error, requests.exceptions.SSLError):
        return ("A secure connection to GitHub could not be established. Check your date, time, "
                "network, or security software, then try again.\n\nNothing was installed.")
    if isinstance(error, requests.exceptions.ConnectionError):
        return ("The connection to GitHub's download server was interrupted. "
                "Check your connection, then choose Try again.\n\nNothing was installed.")
    if isinstance(error, requests.exceptions.HTTPError):
        status = getattr(getattr(error, "response", None), "status_code", None)
        if status in RETRYABLE_HTTP_STATUSES:
            return ("GitHub's download service is temporarily unavailable. Please try again later. "
                    "Nothing was installed.")
    message = str(error).strip() or error.__class__.__name__
    # Never show signed GitHub redirect URLs or their query-string credentials.
    message = re.sub(r"https?://[^\s]+", "[download link hidden]", message)
    message = re.sub(r"(?i)(sig|jwt|token|authorization)=([^&\s]+)", r"\1=[hidden]", message)
    if len(message) > 520:
        message = message[:517].rstrip() + "..."
    return f"{message}\n\nNothing unverified was installed. You can safely try again."


PALETTE = {
    "bg": "#0B1020", "surface": "#131A2E", "card": "#18213A", "border": "#26314F",
    "text": "#EEF2FF", "muted": "#9AA7C7", "accent": "#6C7BFF", "accent_hover": "#8591FF",
    "accent_dark": "#4F5BD9", "ok": "#34D399", "warn": "#FBBF24", "err": "#F87171",
    "danger": "#E5484D", "danger_hover": "#F26065", "disabled": "#2A3556",
}
FONT = "Segoe UI"


def enable_dpi_awareness() -> None:
    """Crisp text on high-DPI screens (must run before the first Tk window)."""
    if os.name != "nt":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


class _ProgressBar(tk.Canvas):
    """Rounded progress bar with a determinate and an animated indeterminate mode."""

    def __init__(self, master, px, **kw):
        self._h = px(8)
        super().__init__(master, height=self._h, bg=PALETTE["card"], highlightthickness=0, bd=0, **kw)
        self._fraction = 0.0
        self._indeterminate = False
        self._phase = 0.0
        self._job = None
        self.bind("<Configure>", lambda _e: self._draw())

    def _pill(self, x0, x1, color):
        r = self._h / 2
        if x1 - x0 < self._h:
            x1 = x0 + self._h
        self.create_line(x0 + r, r, x1 - r, r, width=self._h, capstyle="round", fill=color)

    def _draw(self):
        self.delete("all")
        width = max(self.winfo_width(), 2)
        self._pill(0, width, PALETTE["border"])
        if self._indeterminate:
            seg = width * 0.32
            start = (width + seg) * self._phase - seg
            self._pill(max(0, start), min(width, start + seg), PALETTE["accent"])
        elif self._fraction > 0:
            self._pill(0, width * self._fraction, PALETTE["accent"])

    def _tick(self):
        self._phase = (self._phase + 0.012) % 1.0
        self._draw()
        self._job = self.after(16, self._tick)

    def set_indeterminate(self):
        self._indeterminate = True
        if self._job is None:
            self._tick()

    def set_value(self, fraction: float, color: str | None = None):
        self._indeterminate = False
        if self._job is not None:
            self.after_cancel(self._job)
            self._job = None
        self._fraction = max(0.0, min(1.0, fraction))
        self._draw()


class _Check(tk.Frame):
    """Dark-theme checkbox (the native one is unreadable on dark backgrounds)."""

    def __init__(self, master, text, variable, px, bg):
        super().__init__(master, bg=bg, cursor="hand2")
        self._var, self._px = variable, px
        size = px(20)
        self._box = tk.Canvas(self, width=size, height=size, bg=bg, highlightthickness=0, bd=0)
        self._box.pack(side="left")
        self._label = tk.Label(self, text=text, bg=bg, fg=PALETTE["text"], font=(FONT, 10), cursor="hand2")
        self._label.pack(side="left", padx=(px(10), 0))
        for widget in (self, self._box, self._label):
            widget.bind("<Button-1>", lambda _e: self.toggle())
        self._var.trace_add("write", lambda *_: self._draw())
        self._draw()

    def toggle(self):
        if str(self._box.cget("state")) != "disabled":
            self._var.set(not self._var.get())

    def _draw(self):
        c, size, on = self._box, self._px(20), self._var.get()
        c.delete("all")
        pad = 1
        pts = [pad + 5, pad, size - pad - 5, pad, size - pad, pad, size - pad, pad + 5, size - pad, size - pad - 5,
               size - pad, size - pad, size - pad - 5, size - pad, pad + 5, size - pad, pad, size - pad,
               pad, size - pad - 5, pad, pad + 5, pad, pad]
        c.create_polygon(pts, smooth=True, fill=PALETTE["accent"] if on else PALETTE["card"],
                         outline=PALETTE["accent"] if on else PALETTE["muted"], width=1.5)
        if on:
            c.create_line(size * .27, size * .53, size * .43, size * .69, size * .73, size * .33,
                          fill="white", width=max(2, self._px(2)), capstyle="round", joinstyle="round")

    def configure_state(self, enabled: bool):
        self._label.configure(fg=PALETTE["text"] if enabled else PALETTE["muted"])
        self._box.configure(state="normal" if enabled else "disabled")


class _ThemedWindow(tk.Tk):
    """Shared chrome: dark title bar, DPI scaling, header, footer, buttons."""

    def __init__(self, title, width=620):
        super().__init__()
        self.title(title)
        self.configure(bg=PALETTE["bg"])
        self.resizable(False, False)
        try:
            self._scale = max(1.0, float(self.winfo_fpixels("1i")) / 96.0)
        except Exception:
            self._scale = 1.0
        self._width = self.px(width)

    def px(self, value) -> int:
        return int(round(value * self._scale))

    def apply_dark_titlebar(self):
        if os.name != "nt":
            return
        try:
            self.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(self.winfo_id())
            for attribute in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (Win10 2004+/Win11, older builds)
                ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(ctypes.c_int(1)), 4)
        except Exception:
            pass

    def logo(self, parent, size=56):
        s = self.px(size)
        canvas = tk.Canvas(parent, width=s, height=s, bg=PALETTE["bg"], highlightthickness=0, bd=0)
        r = s * 0.28
        pts = [r, 0, s - r, 0, s, 0, s, r, s, s - r, s, s, s - r, s, r, s, 0, s, 0, s - r, 0, r, 0, 0]
        canvas.create_polygon(pts, smooth=True, fill=PALETTE["accent"], outline="")
        w = max(3, self.px(4))
        cx = s / 2
        canvas.create_line(cx, s * .24, cx, s * .58, fill="white", width=w, capstyle="round")
        canvas.create_line(cx - s * .17, s * .43, cx, s * .60, cx + s * .17, s * .43,
                           fill="white", width=w, capstyle="round", joinstyle="round")
        canvas.create_line(s * .26, s * .76, s * .74, s * .76, fill="white", width=w, capstyle="round")
        return canvas

    def header(self, title, subtitle, badge=None):
        frame = tk.Frame(self, bg=PALETTE["bg"], padx=self.px(28), pady=self.px(24))
        frame.pack(fill="x")
        self.logo(frame).pack(side="left")
        text = tk.Frame(frame, bg=PALETTE["bg"])
        text.pack(side="left", padx=(self.px(16), 0))
        tk.Label(text, text=title, font=(FONT, 19, "bold"), bg=PALETTE["bg"], fg=PALETTE["text"]).pack(anchor="w")
        tk.Label(text, text=subtitle, font=(FONT, 10), bg=PALETTE["bg"], fg=PALETTE["muted"]).pack(anchor="w")
        if badge:
            tk.Label(frame, text=f"  {badge}  ", font=(FONT, 9, "bold"), bg=PALETTE["border"],
                     fg=PALETTE["accent_hover"], pady=self.px(3)).pack(side="right", anchor="n")
        return frame

    def footer(self, note=""):
        bar = tk.Frame(self, bg=PALETTE["surface"], padx=self.px(24), pady=self.px(16))
        bar.pack(fill="x", side="bottom")
        if note:
            tk.Label(bar, text=note, font=(FONT, 9), bg=PALETTE["surface"], fg=PALETTE["muted"]).pack(side="left")
        return bar

    def button(self, parent, text, command, kind="secondary"):
        base = {"primary": PALETTE["accent"], "danger": PALETTE["danger"], "secondary": PALETTE["card"]}[kind]
        hover = {"primary": PALETTE["accent_hover"], "danger": PALETTE["danger_hover"], "secondary": PALETTE["border"]}[kind]
        fg = PALETTE["text"] if kind == "secondary" else "white"
        btn = tk.Button(parent, text=text, command=command, relief="flat", bd=0, cursor="hand2",
                        font=(FONT, 10, "bold" if kind != "secondary" else "normal"), bg=base, fg=fg,
                        activebackground=hover, activeforeground=fg, disabledforeground=PALETTE["muted"],
                        padx=self.px(22), pady=self.px(8), highlightthickness=0, takefocus=True)
        btn._base, btn._hover = base, hover
        btn.bind("<Enter>", lambda _e: btn["state"] == "normal" and btn.configure(bg=btn._hover))
        btn.bind("<Leave>", lambda _e: btn.configure(bg=btn._base if btn["state"] == "normal" else PALETTE["disabled"]))
        return btn

    def set_button_enabled(self, btn, enabled: bool):
        btn.configure(state="normal" if enabled else "disabled", bg=btn._base if enabled else PALETTE["disabled"])

    def card(self, **pack):
        outer = tk.Frame(self, bg=PALETTE["border"], padx=1, pady=1)
        outer.pack(fill="x", padx=self.px(28), **pack)
        inner = tk.Frame(outer, bg=PALETTE["card"], padx=self.px(22), pady=self.px(18))
        inner.pack(fill="both", expand=True)
        return inner

    def finish_layout(self):
        """Size the wizard inside the monitor work area, above the taskbar."""
        self.update_idletasks()
        screen_width = max(1, self.winfo_screenwidth())
        screen_height = max(1, self.winfo_screenheight())
        left, top, right, bottom = 0, 0, screen_width, screen_height
        if os.name == "nt":
            try:
                class _RECT(ctypes.Structure):
                    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]
                rect = _RECT()
                # SPI_GETWORKAREA excludes the Windows taskbar and docked toolbars.
                if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
                    left, top, right, bottom = rect.left, rect.top, rect.right, rect.bottom
            except Exception:
                pass
        margin = self.px(20)
        work_width = max(self.px(360), right - left)
        work_height = max(self.px(420), bottom - top)
        width = min(max(self._width, self.winfo_reqwidth()), work_width - margin)
        height = min(self.winfo_reqheight(), work_height - margin)
        x = left + max(0, (work_width - width) // 2)
        y = top + max(0, (work_height - height) // 2)
        self.geometry(f"{width}x{height}+{x}+{y}")
        self.minsize(min(width, self._width), min(height, self.px(420)))
        self.maxsize(width, height)
        self.apply_dark_titlebar()


class InstallerWizard(_ThemedWindow):
    def __init__(self, update_mode=False, wait_pid=0):
        registered_target = get_registered_install_dir()
        target_dir = registered_target or DEFAULT_INSTALL_DIR
        initial_problem = ""
        try:
            validate_install_target(target_dir, registered=registered_target is not None)
        except RuntimeError as exc:
            if registered_target is not None:
                raise  # never touch a broken registered install; the user must look at it first
            initial_problem = ("The default folder already contains other files, so it was not selected. "
                               "Choose another location.")
        super().__init__("WitAnime Downloader Setup")
        self.wait_pid = wait_pid
        self.registered_install = registered_target is not None
        self.target_dir = target_dir
        self.update_mode = bool(update_mode or self.registered_install or is_known_installation(self.target_dir))
        self.location_locked = self.update_mode  # updates always go to the existing install folder
        self.path_var = tk.StringVar(value=str(self.target_dir))
        self.hint = tk.StringVar(value=initial_problem)
        self.busy = False
        self.finished = False
        self.launch_on_finish = True
        self.status = tk.StringVar(value="Preparing your update…" if self.update_mode
                                   else "Ready to install the latest stable version.")
        self.progress_text = tk.StringVar(value="")
        self.percent_text = tk.StringVar(value="")
        self.launch_after_install = tk.BooleanVar(value=True)

        try:
            icon = self.target_dir / "ui" / "icon.ico"
            if icon.is_file():
                self.iconbitmap(str(icon))
        except Exception:
            pass

        P = PALETTE
        # Footer first so it can never be squeezed out of the window.
        footer = self.footer("Installs for your account only · no administrator rights")
        self.install = self.button(footer, "Update now" if self.update_mode else "Install", self.start, "primary")
        self.install.pack(side="right")
        self.cancel = self.button(footer, "Cancel", self.close_window, "secondary")
        self.cancel.pack(side="right", padx=(0, self.px(10)))

        self.header("WitAnime Downloader", "Verified installer and updater",
                    badge="UPDATE" if self.update_mode else "NEW INSTALL")

        card = self.card(pady=(0, self.px(14)))
        self.action_title = tk.Label(card, text="Update WitAnime Downloader" if self.update_mode
                                     else "Install WitAnime Downloader",
                                     font=(FONT, 13, "bold"), bg=P["card"], fg=P["text"])
        self.action_title.pack(anchor="w")
        wrap = self._width - self.px(28 * 2 + 22 * 2 + 4)
        points = ([("The app is asked to close, then updated in place", True),
                   ("Settings, watchlist, history and downloads are kept", True),
                   ("Every file is checked against its SHA-256 hash", True)] if self.update_mode else
                  [("Downloads the latest stable release (Python, Chromium and FFmpeg included)", True),
                   ("Every file is checked against its SHA-256 hash first", True),
                   ("Nothing else to install: no Python, Git or developer tools", True)])
        for text, _ in points:
            row = tk.Frame(card, bg=P["card"])
            row.pack(fill="x", pady=(self.px(9), 0))
            tk.Label(row, text="✓", font=(FONT, 10, "bold"), bg=P["card"], fg=P["ok"]).pack(side="left", anchor="n")
            tk.Label(row, text=text, font=(FONT, 10), bg=P["card"], fg=P["text"], justify="left",
                     wraplength=wrap - self.px(24)).pack(side="left", padx=(self.px(10), 0))
        tk.Frame(card, bg=P["border"], height=1).pack(fill="x", pady=(self.px(16), self.px(12)))
        tk.Label(card, text="Install location" if not self.location_locked else "Location (kept during updates)",
                 font=(FONT, 9), bg=P["card"], fg=P["muted"]).pack(anchor="w")
        row = tk.Frame(card, bg=P["card"])
        row.pack(fill="x", pady=(self.px(6), 0))
        self.path_entry = tk.Entry(row, textvariable=self.path_var, font=("Consolas", 10), relief="flat", bd=0,
                                   bg=P["surface"], fg=P["text"], insertbackground=P["text"],
                                   disabledbackground=P["surface"], disabledforeground=P["muted"],
                                   highlightthickness=1, highlightbackground=P["border"], highlightcolor=P["accent"])
        self.path_entry.pack(side="left", fill="x", expand=True, ipady=self.px(7), ipadx=self.px(6))
        self.browse = self.button(row, "Browse…", self.browse_folder, "secondary")
        self.browse.configure(padx=self.px(16), pady=self.px(6))
        if self.location_locked:
            self.path_entry.configure(state="readonly", readonlybackground=P["surface"], fg=P["muted"])
        else:
            self.browse.pack(side="left", padx=(self.px(10), 0))
        self.hint_label = tk.Label(card, textvariable=self.hint, font=(FONT, 9), bg=P["card"], fg=P["muted"],
                                   anchor="nw", justify="left", height=2, wraplength=wrap)
        self.hint_label.pack(fill="x", pady=(self.px(6), 0))
        if initial_problem:
            self.hint_label.configure(fg=P["warn"])
        self.path_var.trace_add("write", lambda *_: self._refresh_space())

        progress = tk.Frame(self, bg=P["bg"])
        progress.pack(fill="x", padx=self.px(32), pady=(0, self.px(6)))
        top = tk.Frame(progress, bg=P["bg"])
        top.pack(fill="x")
        self.status_label = tk.Label(top, textvariable=self.status, font=(FONT, 10, "bold"), bg=P["bg"],
                                     fg=P["text"], anchor="w", justify="left", wraplength=wrap - self.px(60))
        self.status_label.pack(side="left", fill="x", expand=True)
        tk.Label(top, textvariable=self.percent_text, font=(FONT, 10, "bold"), bg=P["bg"],
                 fg=P["accent_hover"]).pack(side="right")
        self.bar = _ProgressBar(progress, self.px)
        self.bar.configure(bg=P["bg"])
        self.bar.pack(fill="x", pady=(self.px(8), self.px(6)))
        self.bar.set_value(0)
        self.detail_label = tk.Label(progress, textvariable=self.progress_text, font=(FONT, 9), bg=P["bg"],
                                     fg=P["muted"], anchor="w", justify="left", wraplength=wrap)
        self.detail_label.pack(fill="x")

        self.launch_check = None
        if not self.update_mode:
            self.launch_check = _Check(progress, "Launch WitAnime Downloader when setup finishes",
                                       self.launch_after_install, self.px, P["bg"])
            self.launch_check.pack(anchor="w", pady=(self.px(14), self.px(10)))
            self.launch_check._box.configure(bg=P["bg"])
        else:
            tk.Frame(progress, bg=P["bg"], height=self.px(12)).pack()

        self.protocol("WM_DELETE_WINDOW", self.close_window)
        self.bind("<Escape>", lambda _e: self.close_window())
        self.finish_layout()
        if not initial_problem:
            self._refresh_space()
        self.install.focus_set()
        if self.update_mode and update_mode:
            self.after(250, self.start)

    # ---- install location -------------------------------------------------
    def _set_hint(self, text, level="muted"):
        self.hint.set(text)
        self.hint_label.configure(fg={"muted": PALETTE["muted"], "warn": PALETTE["warn"],
                                      "err": PALETTE["err"], "ok": PALETTE["ok"]}[level])

    def _refresh_space(self):
        if self.location_locked or self.busy or self.finished:
            return
        try:
            probe = Path(os.path.expandvars(self.path_var.get().strip().strip('"'))).expanduser()
            if not probe.is_absolute():
                self._set_hint("Enter a full folder path, for example D:\\Apps\\WitAnime Downloader.", "muted")
                return
            while not probe.exists() and probe.parent != probe:
                probe = probe.parent
            free = shutil.disk_usage(probe).free
        except (OSError, ValueError):
            self._set_hint("")
            return
        drive = probe.drive or str(probe)
        amount = f"{free / 1073741824:,.1f} GB" if free >= 1073741824 else f"{free / 1048576:,.0f} MB"
        if free < 3 * 1073741824:
            self._set_hint(f"Only {amount} free on {drive}. About 3 GB is needed; choose another drive.", "warn")
        else:
            self._set_hint(f"{amount} free on {drive}. About 3 GB is needed.", "muted")

    def _resolve_chosen_path(self) -> Path:
        raw = self.path_var.get().strip().strip('"')
        if not raw:
            raise RuntimeError("Choose a folder to install into.")
        path = Path(os.path.expandvars(raw)).expanduser()
        if not path.is_absolute():
            raise RuntimeError("Enter a full folder path, for example D:\\Apps\\WitAnime Downloader.")
        try:
            occupied = path.is_dir() and any(path.iterdir())
        except OSError:
            occupied = False
        # A chosen folder that already holds other files gets its own subfolder, so Setup never mixes
        # the app into (or replaces) someone's existing files.
        if (path.parent == path or occupied) and not is_known_installation(path) \
                and path.name.casefold() != APP_NAME.casefold():
            path = path / APP_NAME
        return path

    def browse_folder(self):
        from tkinter import filedialog
        start = Path(os.path.expandvars(self.path_var.get().strip().strip('"') or str(DEFAULT_INSTALL_DIR)))
        while not start.exists() and start.parent != start:
            start = start.parent
        chosen = filedialog.askdirectory(parent=self, title="Choose where to install WitAnime Downloader",
                                         initialdir=str(start), mustexist=False)
        if not chosen:
            return
        self.path_var.set(str(Path(chosen)))
        try:
            final = self._resolve_chosen_path()
        except RuntimeError as exc:
            self._set_hint(str(exc), "err")
            return
        if str(final) != str(Path(chosen)):
            self.path_var.set(str(final))
            self.update_idletasks()
            self._refresh_space()
            self.hint.set(f"Added a “{APP_NAME}” subfolder so your existing files stay untouched.  "
                          + self.hint.get())

    def _lock_location(self, locked: bool):
        if self.location_locked:
            return
        state = "disabled" if locked else "normal"
        self.path_entry.configure(state=state)
        self.set_button_enabled(self.browse, not locked)

    def close_window(self):
        if not self.busy:
            self.destroy()

    @staticmethod
    def _format_amounts(current, total):
        if total > 100_000:
            return f"{current / 1048576:,.1f} MB of {total / 1048576:,.1f} MB"
        if total > 1:
            return f"{current:,} of {total:,} files"
        return ""

    def set_progress(self, message, current, total):
        def apply():
            if self.finished:
                return
            self.status.set(message)
            if total:
                self.bar.set_value(current / total)
                self.percent_text.set(f"{min(100, int(current * 100 / total))}%")
                self.progress_text.set(self._format_amounts(current, total))
            else:
                self.bar.set_indeterminate()
                self.percent_text.set("")
                self.progress_text.set("")
        self.after(0, apply)

    def start(self):
        if self.busy:
            return
        if not self.location_locked:
            try:
                chosen = self._resolve_chosen_path()
            except RuntimeError as exc:
                self._set_hint(str(exc), "err")
                self.path_entry.focus_set()
                return
            try:
                validate_install_target(chosen, registered=False)
            except RuntimeError:
                self._set_hint("That folder already exists and isn't a WitAnime Downloader install. "
                               "Setup won't touch it; choose another folder.", "err")
                self.path_entry.focus_set()
                return
            self.target_dir = chosen
            self.path_var.set(str(chosen))
        self.busy = True
        self._lock_location(True)
        self.launch_on_finish = bool(self.launch_after_install.get())
        self.status_label.configure(fg=PALETTE["text"])
        self.detail_label.configure(fg=PALETTE["muted"])
        self.set_button_enabled(self.install, False)
        self.set_button_enabled(self.cancel, False)
        if self.launch_check:
            self.launch_check.configure_state(False)
        self.status.set("Starting…")
        self.bar.set_indeterminate()
        threading.Thread(target=self._work, daemon=True).start()

    def _work(self):
        work = Path(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()) / "WitAnimeDownloader" / "staging-downloads" / uuid.uuid4().hex
        try:
            validate_install_target(self.target_dir, registered=self.registered_install)
            existing_install = self.target_dir.exists()
            data_root = Path(os.environ.get("WITDL_USER_DATA_DIR") or (Path(os.environ.get("APPDATA") or os.environ.get("LOCALAPPDATA") or Path.home()) / APP_NAME))
            wait_pid = (self.wait_pid or (_read_app_pid(data_root) if existing_install else 0)
                        or (_find_running_app_pid() if existing_install else 0) or 0)
            if existing_install or self.update_mode:
                self.set_progress("Waiting for the application to close…", 0, 0)
                if not self.wait_pid and wait_pid:
                    request_close_pid(wait_pid)
                if not _wait_for_pid_exit(wait_pid, timeout=150):
                    raise RuntimeError("The application did not close in time. No files were changed.")
            self.set_progress("Checking the latest stable GitHub release…", 0, 0)
            release = fetch_latest_release()
            work.mkdir(parents=True, exist_ok=True)
            bundle, manifest, verified = download_and_verify_release(release, work, progress=self.set_progress)
            self.set_progress("Verifying package integrity…", 1, 1)
            webview_warning = ""
            if os.name == "nt":
                try:
                    ensure_webview2_runtime(progress=self.set_progress)
                except Exception as exc:
                    # The application has a working Tk fallback. Do not block setup,
                    # but report why the modern embedded UI may not be available.
                    webview_warning = str(exc)
            if existing_install:
                version = run_update_transaction_from_verified(self.target_dir, bundle, release, verified,
                                                                progress=self.set_progress)
            else:
                version = run_fresh_install_transaction(
                    bundle, verified, self.target_dir, release,
                    launch_after_install=self.launch_on_finish, progress=self.set_progress
                )
            self.after(0, lambda: self._success(version, webview_warning))
        except Exception as exc:
            self.after(0, lambda error=exc: self._failure(error))
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def _success(self, version, webview_warning=""):
        self.finished = True
        self.busy = False
        self.bar.set_value(1.0)
        self.percent_text.set("100%")
        self.status_label.configure(fg=PALETTE["ok"])
        self.status.set(f"✓  WitAnime Downloader {version} is installed")
        if webview_warning:
            self.detail_label.configure(fg=PALETTE["warn"])
            self.progress_text.set("The classic interface will work, but Microsoft's modern WebView2 runtime "
                                   "could not be installed automatically.\n" + webview_warning[:220])
        else:
            self.progress_text.set(f"Installed to {self.target_dir}\nYour settings and downloads were preserved.")
        self.cancel.pack_forget()
        self.install.configure(text="Close", command=self.destroy)
        self.set_button_enabled(self.install, True)
        self.finish_layout()

    def _failure(self, error):
        self.busy = False
        self.bar.set_value(0)
        self.percent_text.set("")
        self.status_label.configure(fg=PALETTE["err"])
        self.status.set("Setup could not be completed")
        self.detail_label.configure(fg=PALETTE["text"])
        self.progress_text.set(format_setup_failure(error))
        self.install.configure(text="Try again", command=self.retry)
        self.set_button_enabled(self.install, True)
        self.set_button_enabled(self.cancel, True)
        self._lock_location(False)
        if self.launch_check:
            self.launch_check.configure_state(True)
        self.finish_layout()

    def retry(self):
        self.start()



def _installed_version(app_dir: Path) -> str:
    try:
        text = (app_dir / "app_backend.py").read_text(encoding="utf-8")
        match = re.search(r"^APP_VERSION\s*=\s*['\"]([^'\"]+)", text, re.M)
        return match.group(1) if match else "0.0.0"
    except OSError:
        return "0.0.0"


def run_fresh_install_transaction(bundle: Path, verified: list[tuple[str, str]], target: Path,
                                   release: dict, launch_after_install: bool = True, progress=None) -> str:
    """Install and optionally verify first launch; remove only new app files on failure."""
    new_target, backup = perform_install(bundle, verified, target, progress=progress)
    state_root = Path(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()) / "WitAnimeDownloader" / "updates"
    state_root.mkdir(parents=True, exist_ok=True)
    token = uuid.uuid4().hex
    health, pid_file = state_root / f"health-{token}.ok", state_root / f"app-{token}.pid"
    try:
        register_application(new_target, release["version"])
        if not create_all_shortcuts(new_target):
            raise RuntimeError("Windows could not create all application shortcuts. No user data was deleted.")
        if launch_after_install:
            _launch_app(new_target, health, pid_file)
            if not wait_for_health(health, pid_file, timeout=60):
                raise RuntimeError("WitAnime Downloader was installed, but its first launch did not complete successfully.")
        if backup and backup.exists():
            shutil.rmtree(backup, ignore_errors=True)
        return release["version"]
    except Exception:
        try:
            if pid_file.exists():
                pid = int(pid_file.read_text(encoding="ascii").strip())
                _kill_pid_tree(pid)
                _wait_for_pid_exit(pid, timeout=20)
        except Exception:
            pass
        if backup and backup.exists():
            rollback_install(new_target, backup, pid_file)
            register_application(new_target, _installed_version(new_target))
            create_all_shortcuts(new_target)
        else:
            remove_shortcuts_and_registry()
            shutil.rmtree(new_target, ignore_errors=True)
        raise
    finally:
        health.unlink(missing_ok=True)
        pid_file.unlink(missing_ok=True)


def run_update_transaction_from_verified(target: Path, bundle: Path, release: dict,
                                          verified: list[tuple[str, str]], progress=None) -> str:
    old_version = _installed_version(Path(target))
    new_target, backup = perform_install(bundle, verified, target, progress=progress)
    health = pid_file = None
    try:
        register_application(new_target, release["version"])
        if not create_all_shortcuts(new_target):
            raise RuntimeError("Windows could not refresh all application shortcuts. The previous installation will be restored.")
        if backup:
            state_root = Path(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()) / "WitAnimeDownloader" / "updates"
            state_root.mkdir(parents=True, exist_ok=True)
            token = uuid.uuid4().hex
            health, pid_file = state_root / f"health-{token}.ok", state_root / f"app-{token}.pid"
            _launch_app(new_target, health, pid_file)
            if not wait_for_health(health, pid_file, timeout=60):
                raise RuntimeError("The updated application did not finish starting.")
            # Only now is it safe to remove the previous application tree and its
            # legacy in-install data. User data has already been copied to AppData.
            # Startup has passed: cleanup failure must not roll back a healthy new install.
            # A leftover previous-version folder is safer than a half-deleted rollback.
            shutil.rmtree(backup, ignore_errors=True)
            health.unlink(missing_ok=True)
            pid_file.unlink(missing_ok=True)
        else:
            _launch_app(new_target)
        return release["version"]
    except Exception as original_error:
        if backup and backup.exists():
            try:
                rollback_install(new_target, backup, pid_file)
                register_application(new_target, old_version)
                create_all_shortcuts(new_target)
            except Exception as rollback_error:
                raise RuntimeError(
                    f"The update failed ({original_error}) and automatic rollback also failed ({rollback_error}). "
                    f"The previous installation backup remains at: {backup}"
                ) from rollback_error
        raise


class UninstallWizard(_ThemedWindow):
    def __init__(self, target: Path):
        super().__init__("Uninstall WitAnime Downloader", width=560)
        self.target = target
        self.keep_data = tk.BooleanVar(value=True)
        P = PALETTE
        footer = self.footer()
        self.uninstall_button = self.button(footer, "Uninstall", self.do_uninstall, "danger")
        self.uninstall_button.pack(side="right")
        self.button(footer, "Cancel", self.destroy, "secondary").pack(side="right", padx=(0, self.px(10)))
        self.header("Remove WitAnime Downloader", "This will take a few seconds")
        card = self.card(pady=(0, self.px(22)))
        tk.Label(card, text="The application files and shortcuts will be removed.\n"
                            "Your watchlist, settings, history, browser profiles and completed "
                            "downloads are stored separately.",
                 font=(FONT, 10), bg=P["card"], fg=P["text"], justify="left",
                 wraplength=self._width - self.px(28 * 2 + 22 * 2 + 4)).pack(anchor="w")
        _Check(card, "Keep my user data (recommended)", self.keep_data, self.px, P["card"]).pack(
            anchor="w", pady=(self.px(16), 0))
        self.bind("<Escape>", lambda _e: self.destroy())
        self.finish_layout()

    def do_uninstall(self):
        if not messagebox.askyesno("Confirm uninstall", "Uninstall WitAnime Downloader now?"):
            return
        data_dir = Path(os.environ.get("WITDL_USER_DATA_DIR") or (Path(os.environ.get("APPDATA") or os.environ.get("LOCALAPPDATA") or Path.home()) / APP_NAME))
        pid = _read_app_pid(data_dir) or _find_running_app_pid()
        if pid and not _wait_for_pid_exit(pid, timeout=1):
            if not messagebox.askyesno("Application is running", "Ask WitAnime Downloader to close now? It may ask you to stop or finish active downloads."):
                return
            request_close_pid(pid)
            if not _wait_for_pid_exit(pid, timeout=30):
                messagebox.showerror("Uninstall", "The application did not close. Close it normally and try again; no app files were removed.")
                return
        try:
            if self.keep_data.get() and self.target.exists():
                preserve_legacy_user_data(self.target)
            remove_shortcuts_and_registry()
            # Delete the install folder from a detached temporary copy, not from a running EXE in that folder.
            script = Path(os.environ.get("TEMP") or tempfile.gettempdir()) / f"witanime-remove-{uuid.uuid4().hex}.cmd"
            install = str(self.target.resolve())
            lines = ["@echo off", "timeout /t 2 /nobreak >nul", f'rmdir /s /q "{install}"', f'del /f /q "%~f0"']
            script.write_text("\r\n".join(lines), encoding="utf-8")
            subprocess.Popen(["cmd.exe", "/c", str(script)], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if not self.keep_data.get():
                shutil.rmtree(data_dir, ignore_errors=True)
            messagebox.showinfo("Uninstall complete", "WitAnime Downloader has been removed." +
                                (" Your user data was preserved." if self.keep_data.get() else " Your user data was deleted."))
            self.destroy()
        except Exception as exc:
            messagebox.showerror("Uninstall", f"Could not complete the uninstall: {exc}")


def remove_shortcuts_and_registry():
    for path in (_shell_folder("Desktop") / f"{APP_NAME}.lnk",
                 _shell_folder("Programs") / APP_NAME):
        try:
            if path.is_dir():
                shutil.rmtree(path, ignore_errors=True)
            else:
                path.unlink(missing_ok=True)
        except OSError:
            pass
    if winreg is not None:
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY)
        except OSError:
            pass


def main(argv=None):
    parser = argparse.ArgumentParser(add_help=True)
    parser.add_argument("--update", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--wait-pid", type=int, default=0, help=argparse.SUPPRESS)
    parser.add_argument("--uninstall", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--self-test", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.self_test:
        print("installer helpers available")
        return 0

    enable_dpi_awareness()
    if args.uninstall:
        target = get_registered_install_dir() or DEFAULT_INSTALL_DIR
        # Move the running installer outside its installation directory before removal.
        if getattr(sys, "frozen", False) and Path(sys.executable).resolve().parent == target.resolve():
            _copy_self_to_temp_and_run(["--uninstall"])
            return 0
        UninstallWizard(target).mainloop()
        return 0

    update_mode = bool(args.update)
    target = get_registered_install_dir() or DEFAULT_INSTALL_DIR
    if getattr(sys, "frozen", False) and Path(sys.executable).resolve().parent == target.resolve():
        # Never try to replace the directory containing the currently running Setup EXE.
        _copy_self_to_temp_and_run(["--update", "--wait-pid", str(args.wait_pid)])
        return 0
    try:
        app = InstallerWizard(update_mode=update_mode, wait_pid=args.wait_pid)
    except RuntimeError as exc:
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror("Setup stopped safely", str(exc))
        root.destroy()
        return 2
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
