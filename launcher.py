#!/usr/bin/env python3
"""
Launcher executable for WitAnime Downloader.
Compiled into "WitAnime Downloader.exe" to provide a seamless native Windows entrypoint.
- Eliminates console window flash.
- Sets PLAYWRIGHT_BROWSERS_PATH to local bundled browsers.
- Ensures local embedded python environment is on PATH.
- Gracefully handles missing WebView2 runtime or crashes.
"""
import ctypes
import os
import subprocess
import sys
import traceback
from pathlib import Path

# In a frozen PyInstaller application, __file__ is in a temporary extraction folder (_MEIPASS).
# sys.executable is the path to the actual .exe in the installation folder.
if getattr(sys, "frozen", False):
    APP_DIR = Path(sys.executable).resolve().parent
else:
    APP_DIR = Path(__file__).resolve().parent

IS_WIN = os.name == "nt"


def show_error(title, message):
    if IS_WIN:
        ctypes.windll.user32.MessageBoxW(0, message, title, 0x10)  # MB_ICONERROR
    else:
        print(f"[{title}] {message}", file=sys.stderr)


def main():
    # Set environment variables for embedded python and browser runtime
    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(APP_DIR / "browsers")
    python_dir = APP_DIR / "python"
    if python_dir.is_dir():
        current_path = os.environ.get("PATH", "")
        os.environ["PATH"] = f"{python_dir};{python_dir / 'Scripts'};{current_path}"

    # Target script is witanime_gui.py (which handles webview launch + fallback)
    target_script = APP_DIR / "witanime_gui.py"
    if not target_script.exists():
        show_error(
            "WitAnime Downloader - File Missing",
            f"Could not locate the main application script (witanime_gui.py).\n"
            f"Searched folder: {APP_DIR}\n\n"
            "Your files and settings are safe. Please reinstall WitAnime Downloader to restore missing files."
        )
        return 1

    # Check for python executable (bundled embedded python)
    pyw_candidates = [
        APP_DIR / "python" / "pythonw.exe",
        APP_DIR / "python" / "python.exe",
    ]
    # If not in bundled python, look for system pythonw/python if not frozen
    if not getattr(sys, "frozen", False):
        pyw_candidates.extend([
            Path(sys.executable).parent / "pythonw.exe",
            Path(sys.executable),
        ])

    py_bin = None
    for cand in pyw_candidates:
        if cand.exists():
            py_bin = str(cand)
            break

    if not py_bin:
        show_error(
            "WitAnime Downloader - Python Missing",
            f"Could not find the application runtime in:\n{APP_DIR / 'python'}\n\n"
            "Your anime downloads and settings are safe. Please reinstall WitAnime Downloader."
        )
        return 1

    try:
        creationflags = 0
        if IS_WIN:
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

        # Run process
        subprocess.Popen(
            [py_bin, str(target_script)],
            cwd=str(APP_DIR),
            creationflags=creationflags
        )
        return 0
    except Exception as exc:
        err_msg = traceback.format_exc()
        try:
            (APP_DIR / "gui_error.log").write_text(err_msg, encoding="utf-8")
        except Exception:
            pass
        show_error(
            "WitAnime Downloader - Startup Error",
            f"An error occurred while starting WitAnime Downloader:\n{exc}\n\n"
            "Your downloads and settings are completely safe.\n"
            "Details have been recorded in gui_error.log."
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
