#!/usr/bin/env python3
"""
app.py - starts the new WitAnime Downloader window (HTML interface inside pywebview / Edge WebView2).

If the new window cannot start on this PC (pywebview or the WebView2 runtime is missing), `launch()` returns False
and witanime_gui.py falls back to the old window, so the program always opens.
"""
import ctypes
import os
import sys
import traceback
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
UI_DIR = APP_DIR / "ui"
IS_WIN = os.name == "nt"
WEBVIEW2_URL = "https://developer.microsoft.com/microsoft-edge/webview2/"


def webview2_installed():
    """True when the Edge WebView2 runtime is installed (always preinstalled on Windows 11)."""
    if not IS_WIN:
        return True
    try:
        import winreg
    except ImportError:
        return True
    guid = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    for hive, path in ((winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\\" + guid),
                       (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\EdgeUpdate\Clients\\" + guid),
                       (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\EdgeUpdate\Clients\\" + guid)):
        try:
            with winreg.OpenKey(hive, path) as k:
                v, _ = winreg.QueryValueEx(k, "pv")
                if v and v != "0.0.0.0":
                    return True
        except OSError:
            continue
    return False


def message_box(title, text):
    try:
        if IS_WIN:
            ctypes.windll.user32.MessageBoxW(0, text, title, 0x40)
        else:
            print(f"{title}: {text}")
    except Exception:
        pass


def launch():
    """Open the window and block until it is closed. Returns False if it could not start."""
    try:
        import webview
    except Exception:
        return False
    if not webview2_installed():
        message_box("WitAnime Downloader",
                    "The modern window needs Microsoft Edge WebView2, which is not installed on this PC.\n"
                    f"The classic window will open instead. To get the modern one, install WebView2 from:\n{WEBVIEW2_URL}")
        return False
    from app_backend import Api

    holder = {}
    api = Api(lambda: holder.get("window"))
    try:
        window = webview.create_window(
            "WitAnime Downloader", url=str(UI_DIR / "index.html"), js_api=api, width=1180, height=780,
            min_size=(940, 640), background_color="#F5F6F8", text_select=True)
    except Exception:
        return False
    holder["window"] = window

    def on_closing():
        if api.job_proc and api.job and api.job.status == "running":
            try:
                if not window.create_confirmation_dialog(
                        "Download in progress", "A download is still running. Stop it and close the program?"):
                    return False
            except Exception:
                pass
        api.shutdown()
        return True

    window.events.closing += on_closing
    try:
        webview.start(gui="edgechromium" if IS_WIN else None, debug=bool(os.environ.get("WITDL_DEBUG")))
    except Exception:
        (APP_DIR / "gui_error.log").write_text(traceback.format_exc(), encoding="utf-8")
        return False
    return True


if __name__ == "__main__":
    sys.exit(0 if launch() else 1)
