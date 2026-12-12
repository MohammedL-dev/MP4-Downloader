"""Per-user data paths and one-time migration from legacy in-install data.

Application binaries live under LocalAppData\\Programs; mutable user data lives
under Roaming AppData. Updates therefore replace only the application directory.
"""
from __future__ import annotations

import atexit
import os
import shutil
from pathlib import Path

APP_NAME = "WitAnime Downloader"
LEGACY_ITEMS = (
    "settings.json", "witanime_media.db", "witanime_media.db-wal", "witanime_media.db-shm",
    "download_history.sqlite3", "download_history.sqlite3-wal", "download_history.sqlite3-shm",
    "session.json", "plan_111477.json", "cooldown_state.json", "tmdb_config.json",
    "setup_done.flag", "browser_profile", "browser_profile_111477", "index_cache",
    "downloads",
)


def user_data_dir() -> Path:
    override = os.environ.get("WITDL_USER_DATA_DIR")
    if override:
        return Path(override).expanduser().resolve()
    base = Path(os.environ.get("APPDATA") or os.environ.get("LOCALAPPDATA") or Path.home())
    return base / APP_NAME


def configure_user_data(app_dir: Path | str | None = None) -> Path:
    """Set child-process data paths, then safely migrate any legacy files once.

    Migration is copy-only and non-overwriting. The source remains untouched until
    an installer transaction replaces the application directory; every destination
    that already exists wins, so a newer profile is never overwritten by stale data.
    """
    app_dir = Path(app_dir or Path(__file__).resolve().parent).resolve()
    data = user_data_dir()
    data.mkdir(parents=True, exist_ok=True)
    os.environ["WITDL_USER_DATA_DIR"] = str(data)
    os.environ["WITDL_SETTINGS"] = str(data / "settings.json")
    os.environ["WITDL_DB"] = str(data / "witanime_media.db")
    os.environ["WITDL_DOWNLOAD_HISTORY_DB"] = str(data / "download_history.sqlite3")
    os.environ["WITDL_SESSION"] = str(data / "session.json")
    os.environ["WITDL_TMDB_CONFIG"] = str(data / "tmdb_config.json")
    os.environ["WITDL_PLAN_FILE"] = str(data / "plan_111477.json")
    os.environ["WITDL_STATE_DIR"] = str(data)
    os.environ["WITDL_PROFILE_WIT"] = str(data / "browser_profile")
    os.environ["WITDL_PROFILE_IDX"] = str(data / "browser_profile_111477")
    os.environ["WITDL_INDEX_CACHE"] = str(data / "index_cache")
    os.environ["WITDL_DOWNLOADS_DIR"] = str(data / "downloads")
    logs = data / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    os.environ["WITDL_LOG_DIR"] = str(logs)

    # Historical diagnostics belong with the per-user logs, not beside the app.
    for name in ("gui_error.log", "crash.log", "probe_report.txt"):
        src, dst = app_dir / name, logs / name
        if src.is_file() and not dst.exists():
            try:
                shutil.copy2(src, dst)
            except OSError as exc:
                raise RuntimeError(f"Could not preserve existing diagnostic file {name!r}: {exc}") from exc

    for name in LEGACY_ITEMS:
        src, dst = app_dir / name, data / name
        if not src.exists() or dst.exists():
            continue
        try:
            if src.is_dir():
                shutil.copytree(src, dst, dirs_exist_ok=True)
            elif src.is_file():
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
        except OSError as exc:
            raise RuntimeError(f"Could not preserve existing user data item {name!r}: {exc}") from exc

    # Copy legacy subdirectory contents that may coexist with a newer destination.
    for name in ("browser_profile", "browser_profile_111477", "index_cache", "downloads"):
        src, dst = app_dir / name, data / name
        if src.is_dir() and dst.is_dir():
            for item in src.rglob("*"):
                try:
                    rel = item.relative_to(src)
                    target = dst / rel
                    if item.is_dir():
                        target.mkdir(parents=True, exist_ok=True)
                    elif not target.exists():
                        target.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(item, target)
                except OSError as exc:
                    raise RuntimeError(f"Could not preserve existing user data file {item}: {exc}") from exc
    return data


def mark_startup_ready() -> None:
    """Signal a pending update transaction once a real application window exists."""
    marker = os.environ.get("WITDL_UPDATE_HEALTH_FILE")
    if not marker:
        return
    try:
        path = Path(marker)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("ready", encoding="ascii")
    except OSError:
        pass


def register_running_process() -> None:
    """Write the GUI process PID for safe installer/uninstaller hand-off."""
    path = user_data_dir() / "app.pid"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        pid = os.getpid()
        path.write_text(str(pid), encoding="ascii")
    except OSError:
        return

    def cleanup():
        try:
            if path.read_text(encoding="ascii").strip() == str(pid):
                path.unlink(missing_ok=True)
        except OSError:
            pass
    atexit.register(cleanup)
