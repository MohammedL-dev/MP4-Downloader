"""In-app release detection and hand-off to the unified Setup executable.

This module never downloads or extracts application archives. The exact same
WitAnime-Downloader-Setup.exe used for first installation owns all verification,
staging, replacement and rollback operations.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path
from urllib.parse import urlsplit

import requests

APP_DIR = Path(__file__).resolve().parent
REPOSITORY = "MohammedL-dev/MP4-Downloader"
API_URL = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
PACKAGE_ASSET = "WitAnime-Downloader-Windows.zip"
CHECKSUM_ASSET = PACKAGE_ASSET + ".sha256"
SETUP_EXE = "WitAnime-Downloader-Setup.exe"
USER_AGENT = "WitAnime-Downloader-Updater"


def _version_tuple(value):
    match = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)(?:[-+][A-Za-z0-9.-]+)?", str(value or "").strip(), re.I)
    return tuple(int(x) for x in match.groups()) if match else None


def check_for_update(current_version, dismissed_version=""):
    """Query only the latest stable GitHub Release and require the named Windows assets."""
    current = _version_tuple(current_version)
    if not current:
        return {"ok": False, "configured": True, "available": False,
                "error": "The installed application version is invalid."}
    try:
        response = requests.get(API_URL, headers={"Accept": "application/vnd.github+json", "User-Agent": USER_AGENT},
                                timeout=(5, 15))
        if response.status_code == 404:
            return {"ok": False, "configured": True, "available": False,
                    "error": "No stable GitHub Release has been published yet."}
        if response.status_code == 403 and response.headers.get("X-RateLimit-Remaining") == "0":
            return {"ok": False, "configured": True, "available": False,
                    "error": "GitHub's public API rate limit has been reached. Try again later."}
        response.raise_for_status()
        release = response.json()
        tag = str(release.get("tag_name") or "").strip()
        latest = _version_tuple(tag)
        stable_tag = bool(re.fullmatch(r"v?\d+\.\d+\.\d+", tag, re.I))
        if release.get("draft") or release.get("prerelease") or not latest or not stable_tag:
            return {"ok": False, "configured": True, "available": False,
                    "error": "GitHub did not return a valid stable release."}
        if latest <= current:
            return {"ok": True, "configured": True, "available": False,
                    "latest_version": tag, "current_version": current_version,
                    "release_url": release.get("html_url", "")}
        if tag == str(dismissed_version or ""):
            return {"ok": True, "configured": True, "available": False,
                    "dismissed": True, "latest_version": tag, "current_version": current_version}
        expected_assets = {SETUP_EXE, PACKAGE_ASSET, CHECKSUM_ASSET}
        assets = {}
        unexpected = []
        for asset in release.get("assets") or []:
            name = str(asset.get("name") or "")
            if name not in expected_assets:
                unexpected.append(name or "<unnamed asset>")
                continue
            if name in assets:
                return {"ok": False, "configured": True, "available": False,
                        "error": f"Release {tag} contains duplicate asset {name}."}
            assets[name] = asset
        missing = sorted(expected_assets - set(assets))
        if missing:
            return {"ok": False, "configured": True, "available": False,
                    "error": f"Release {tag} is missing required asset(s): {', '.join(missing)}.",
                    "release_url": release.get("html_url", "")}
        if unexpected:
            return {"ok": False, "configured": True, "available": False,
                    "error": f"Release {tag} contains unexpected asset(s): {', '.join(unexpected[:10])}.",
                    "release_url": release.get("html_url", "")}
        for name in (SETUP_EXE, PACKAGE_ASSET, CHECKSUM_ASSET):
            url = str(assets[name].get("browser_download_url") or "")
            parsed = urlsplit(url)
            if (parsed.scheme != "https" or parsed.hostname != "github.com"
                    or parsed.path.split("/")[:4] != ["", REPOSITORY.split("/")[0], REPOSITORY.split("/")[1], "releases"] 
                    or "/download/" not in parsed.path):
                return {"ok": False, "configured": True, "available": False,
                        "error": f"Release {tag} contains an untrusted URL for {name}."}
        return {"ok": True, "configured": True, "available": True,
                "latest_version": tag, "current_version": current_version,
                "release_name": release.get("name") or tag,
                "release_notes": str(release.get("body") or "")[:6000],
                "release_url": release.get("html_url", ""),
                "asset_name": PACKAGE_ASSET,
                "asset_digest": assets[PACKAGE_ASSET].get("digest") or ""}
    except requests.RequestException as exc:
        return {"ok": False, "configured": True, "available": False,
                "error": f"Could not check GitHub Releases: {exc}"}
    except (ValueError, TypeError) as exc:
        return {"ok": False, "configured": True, "available": False,
                "error": f"GitHub returned an invalid release response: {exc}"}


def download_and_launch_update(update_info, current_version):
    """Start a temporary copy of the already-installed unified Setup executable."""
    if os.environ.get("WITDL_MANAGED_INSTALL") != "1":
        return {"ok": False, "error": "Automatic updates are disabled in development/source mode."}
    if os.name != "nt":
        return {"ok": False, "error": "Automatic Windows installation is available only on Windows."}
    installer = APP_DIR / SETUP_EXE
    if not installer.is_file():
        return {"ok": False, "error": "The unified installer is missing. Reinstall WitAnime Downloader."}
    try:
        cache = Path(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()) / "WitAnimeDownloader" / "installer-cache"
        cache.mkdir(parents=True, exist_ok=True)
        copied = cache / f"Setup-{uuid.uuid4().hex}.exe"
        shutil.copy2(installer, copied)
        args = [str(copied), "--update", "--wait-pid", str(os.getpid())]
        flags = (getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
                 | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
                 | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
        subprocess.Popen(args, cwd=str(cache), creationflags=flags, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
        return {"ok": True, "scheduled": True, "version": update_info.get("latest_version")}
    except Exception as exc:
        return {"ok": False, "error": f"Could not start the unified installer: {exc}"}
