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

# Give the Python-hosted WebView its own Windows identity and native app icon.
# This replaces the generic Python icon in the title bar/taskbar while keeping
# the normal Windows caption buttons, resizing, snapping, and accessibility.
_APP_ICON_HANDLES = []

def _set_windows_app_identity():
    if not IS_WIN:
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("WitAnime.Downloader")
    except Exception:
        pass


def _apply_windows_window_icon(window):
    """Apply the branded icon to the actual WebView HWND (not just its launcher).

    WebView2 may not have created its native HWND during ``before_show`` on all
    pywebview versions. The caller therefore invokes this both before and after
    the window is shown. Setting the class icons as well as WM_SETICON helps
    Windows use the correct image for the taskbar button and Alt+Tab switcher.
    """
    if not IS_WIN:
        return False
    icon_path = UI_DIR / "icon-window.ico"
    if not icon_path.is_file():
        return False
    try:
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                                      ctypes.c_int, ctypes.c_int, wintypes.UINT]
        user32.LoadImageW.restype = wintypes.HANDLE
        user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.SendMessageW.restype = wintypes.LPARAM

        native = getattr(window, "native", None)
        raw_handle = getattr(native, "Handle", None) if native is not None else None
        if raw_handle is None and native is not None:
            raw_handle = getattr(native, "hwnd", None) or getattr(native, "_hwnd", None)
        if raw_handle is None:
            return False
        try:
            hwnd = int(raw_handle.ToInt64())
        except Exception:
            hwnd = int(raw_handle)
        if not hwnd:
            return False

        # IMAGE_ICON + LR_LOADFROMFILE + LR_DEFAULTSIZE. Keep HICON alive while
        # the window exists; Windows may continue using it for taskbar rendering.
        hicon = user32.LoadImageW(None, str(icon_path), 1, 0, 0, 0x0050)
        if not hicon:
            return False

        user32.SendMessageW(hwnd, 0x0080, 0, hicon)  # WM_SETICON / ICON_SMALL
        user32.SendMessageW(hwnd, 0x0080, 1, hicon)  # WM_SETICON / ICON_BIG

        # GCLP_HICON / GCLP_HICONSM. SetClassLongPtrW is pointer-size safe.
        set_class_long = getattr(user32, "SetClassLongPtrW", user32.SetClassLongW)
        set_class_long.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
        set_class_long.restype = ctypes.c_void_p
        set_class_long(hwnd, -14, hicon)
        set_class_long(hwnd, -34, hicon)
        _APP_ICON_HANDLES.append(hicon)
        return True
    except Exception:
        # Icon failure must never prevent the app from opening.
        return False


_set_windows_app_identity()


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
    from app_data import mark_startup_ready

    holder = {}
    api = Api(lambda: holder.get("window"))
    try:
        window = webview.create_window(
            "WitAnime Downloader", url=str(UI_DIR / "index.html"), js_api=api, width=1180, height=780,
            min_size=(940, 640), background_color="#F5F6F8", text_select=True)
    except Exception:
        return False
    holder["window"] = window
    if IS_WIN:
        # before_show is useful when the HWND already exists; shown is essential
        # for WebView2/pywebview builds that create it only during window startup.
        for event_name in ("before_show", "shown"):
            try:
                getattr(window.events, event_name).__iadd__(
                    lambda *args, _window=window: (_apply_windows_window_icon(_window), mark_startup_ready())
                )
            except Exception:
                # Older pywebview versions may not expose both events.
                pass
        # Attempt once immediately too; the shown callback retries if the HWND
        # has not been created yet.
        _apply_windows_window_icon(window)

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
        (Path(os.environ.get("WITDL_LOG_DIR") or APP_DIR) / "gui_error.log").write_text(traceback.format_exc(), encoding="utf-8")
        return False
    return True


if __name__ == "__main__":
    sys.exit(0 if launch() else 1)
