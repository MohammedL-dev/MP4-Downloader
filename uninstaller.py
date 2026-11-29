#!/usr/bin/env python3
"""
WitAnime Downloader - Standalone Uninstaller.
Provides a clean, friendly, reassuring uninstallation experience.
- Priority 5 Trust & Safety: Preserves user downloads and settings by default.
- Removes desktop and Start Menu shortcuts across all localized Windows environments.
- Cleans Windows Add/Remove Programs registry entry.
- Cleans program files without leaving clutter.
"""
import ctypes
import os
import shutil
import subprocess
import sys
import time
import winreg
from pathlib import Path
import tkinter as tk
from tkinter import ttk, messagebox

if getattr(sys, "frozen", False):
    APP_DIR = Path(sys.executable).resolve().parent
else:
    APP_DIR = Path(__file__).resolve().parent
REG_UNINSTALL_PATH = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\WitAnimeDownloader"


def get_shell_folder(name):
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
        ) as k:
            val, _ = winreg.QueryValueEx(k, name)
            return Path(os.path.expandvars(val))
    except Exception:
        if name == "Desktop":
            return Path(os.environ.get("USERPROFILE", "")) / "Desktop"
        elif name == "Programs":
            return Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    return None


def is_running():
    """Check if WitAnime Downloader or its background processes are currently active."""
    try:
        output = subprocess.check_output('tasklist /FI "IMAGENAME eq WitAnime Downloader.exe" /FO CSV /NH', shell=True).decode()
        if "WitAnime Downloader.exe" in output:
            return True
    except Exception:
        pass
    return False


def remove_shortcuts():
    """Removes desktop and Start menu shortcuts dynamically using shell folders."""
    desktop_folder = get_shell_folder("Desktop")
    programs_folder = get_shell_folder("Programs")

    shortcuts = []
    if desktop_folder:
        shortcuts.append(desktop_folder / "WitAnime Downloader.lnk")
    if programs_folder:
        shortcuts.append(programs_folder / "WitAnime Downloader.lnk")
        shortcuts.append(programs_folder / "WitAnime Downloader" / "WitAnime Downloader.lnk")
        shortcuts.append(programs_folder / "WitAnime Downloader" / "Uninstall WitAnime Downloader.lnk")

    # Also fallback standard paths just in case
    shortcuts.append(Path(os.environ.get("USERPROFILE", "")) / "Desktop" / "WitAnime Downloader.lnk")
    shortcuts.append(Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "WitAnime Downloader.lnk")

    for p in shortcuts:
        try:
            if p.exists():
                p.unlink()
        except Exception:
            pass

    if programs_folder:
        start_subfolder = programs_folder / "WitAnime Downloader"
        if start_subfolder.exists() and start_subfolder.is_dir():
            try:
                shutil.rmtree(start_subfolder, ignore_errors=True)
            except Exception:
                pass


def remove_registry():
    """Removes uninstall key from HKCU."""
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, REG_UNINSTALL_PATH)
    except OSError:
        pass


class UninstallerApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("WitAnime Downloader Uninstaller")
        self.geometry("520x350")
        self.resizable(False, False)
        self.configure(bg="#F8FAFC")

        icon_path = APP_DIR / "ui" / "icon.ico"
        if icon_path.exists():
            try:
                self.iconbitmap(str(icon_path))
            except Exception:
                pass

        self.center_window()
        self.create_widgets()

    def center_window(self):
        self.update_idletasks()
        w = self.winfo_width()
        h = self.winfo_height()
        x = (self.winfo_screenwidth() // 2) - (w // 2)
        y = (self.winfo_screenheight() // 2) - (h // 2)
        self.geometry(f"{w}x{h}+{x}+{y}")

    def create_widgets(self):
        # Header banner
        header_frame = tk.Frame(self, bg="#FFFFFF", padx=24, pady=16)
        header_frame.pack(fill="x")

        title_lbl = tk.Label(
            header_frame,
            text="Uninstall WitAnime Downloader",
            font=("Segoe UI", 13, "bold"),
            bg="#FFFFFF",
            fg="#0F172A"
        )
        title_lbl.pack(anchor="w")

        subtitle_lbl = tk.Label(
            header_frame,
            text="Remove the application cleanly from your computer",
            font=("Segoe UI", 9),
            bg="#FFFFFF",
            fg="#64748B"
        )
        subtitle_lbl.pack(anchor="w", pady=(2, 0))

        sep = tk.Frame(self, height=1, bg="#E2E8F0")
        sep.pack(fill="x")

        # Content area
        content_frame = tk.Frame(self, bg="#F8FAFC", padx=24, pady=18)
        content_frame.pack(fill="both", expand=True)

        msg_lbl = tk.Label(
            content_frame,
            text="WitAnime Downloader will be removed from your computer.\n"
                 "Installed location: " + str(APP_DIR),
            font=("Segoe UI", 9),
            bg="#F8FAFC",
            fg="#334155",
            justify="left"
        )
        msg_lbl.pack(anchor="w")

        # Safe data protection options (Priority 5: Trust and Safety)
        options_box = tk.LabelFrame(
            content_frame,
            text=" Your Data & Privacy Protection ",
            font=("Segoe UI", 9, "bold"),
            bg="#F8FAFC",
            fg="#1E293B",
            padx=12,
            pady=10
        )
        options_box.pack(fill="x", pady=12)

        self.keep_settings_var = tk.BooleanVar(value=True)
        keep_chk = tk.Checkbutton(
            options_box,
            text="Keep my preferences and download history (Recommended)",
            variable=self.keep_settings_var,
            font=("Segoe UI", 9),
            bg="#F8FAFC",
            fg="#0F172A",
            activebackground="#F8FAFC"
        )
        keep_chk.pack(anchor="w")

        safety_note = tk.Label(
            options_box,
            text="Note: Your already downloaded video files are completely safe and will NEVER be deleted.",
            font=("Segoe UI", 8),
            bg="#F8FAFC",
            fg="#059669",
            justify="left"
        )
        safety_note.pack(anchor="w", pady=(4, 0))

        # Progress / Status
        self.status_lbl = tk.Label(
            content_frame,
            text="",
            font=("Segoe UI", 9),
            bg="#F8FAFC",
            fg="#0284C7"
        )
        self.status_lbl.pack(anchor="w", pady=(4, 0))

        self.progress = ttk.Progressbar(content_frame, mode="indeterminate")

        # Buttons area
        btn_frame = tk.Frame(self, bg="#F1F5F9", padx=20, pady=12)
        btn_frame.pack(fill="x", side="bottom")

        self.cancel_btn = tk.Button(
            btn_frame,
            text="Cancel",
            font=("Segoe UI", 9),
            bg="#E2E8F0",
            fg="#1E293B",
            relief="flat",
            padx=16,
            pady=4,
            cursor="hand2",
            command=self.destroy
        )
        self.cancel_btn.pack(side="right", padx=(8, 0))

        self.uninstall_btn = tk.Button(
            btn_frame,
            text="Uninstall Now",
            font=("Segoe UI", 9, "bold"),
            bg="#DC2626",
            fg="#FFFFFF",
            relief="flat",
            padx=16,
            pady=4,
            cursor="hand2",
            command=self.start_uninstall
        )
        self.uninstall_btn.pack(side="right")

    def start_uninstall(self):
        if is_running():
            res = messagebox.askyesno(
                "WitAnime Downloader is Running",
                "WitAnime Downloader appears to be currently running.\n"
                "Please close it before continuing.\n\n"
                "Would you like the uninstaller to automatically close it now?"
            )
            if res:
                try:
                    subprocess.call("taskkill /F /IM \"WitAnime Downloader.exe\" /T", shell=True)
                    time.sleep(1)
                except Exception:
                    pass
            else:
                return

        self.uninstall_btn.config(state="disabled")
        self.cancel_btn.config(state="disabled")
        self.progress.pack(fill="x", pady=(4, 0))
        self.progress.start(10)
        self.status_lbl.config(text="Removing shortcuts and registry entries...")

        self.after(300, self.do_uninstall_steps)

    def do_uninstall_steps(self):
        try:
            # 1. Remove shortcuts
            remove_shortcuts()

            # 2. Remove registry entry
            remove_registry()

            # 3. Clean files according to settings preservation choice
            keep_settings = self.keep_settings_var.get()

            # Schedule delayed cleanup of APP_DIR using a helper batch script in TEMP
            temp_dir = Path(os.environ.get("TEMP", os.environ.get("TMP", "C:\\Temp")))
            cleanup_bat = temp_dir / f"witanime_uninstall_{os.getpid()}.bat"

            bat_lines = [
                "@echo off",
                "timeout /t 2 /nobreak > nul",
            ]

            if keep_settings:
                bat_lines.extend([
                    f'del /f /q "{APP_DIR}\\WitAnime Downloader.exe" 2>nul',
                    f'del /f /q "{APP_DIR}\\uninstall.exe" 2>nul',
                    f'del /f /q "{APP_DIR}\\launcher.py" 2>nul',
                    f'del /f /q "{APP_DIR}\\*.bat" 2>nul',
                    f'rmdir /s /q "{APP_DIR}\\python" 2>nul',
                    f'rmdir /s /q "{APP_DIR}\\browsers" 2>nul',
                    f'rmdir /s /q "{APP_DIR}\\ui" 2>nul',
                    f'rmdir /s /q "{APP_DIR}\\__pycache__" 2>nul',
                    f'del /f /q "{cleanup_bat}" 2>nul',
                ])
            else:
                bat_lines.extend([
                    f'rmdir /s /q "{APP_DIR}" 2>nul',
                    f'del /f /q "{cleanup_bat}" 2>nul',
                ])

            cleanup_bat.write_text("\n".join(bat_lines), encoding="utf-8")

            # Launch cleanup detached
            subprocess.Popen(
                ["cmd.exe", "/c", str(cleanup_bat)],
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            )

            self.progress.stop()
            self.progress.pack_forget()

            messagebox.showinfo(
                "Uninstall Complete",
                "WitAnime Downloader has been successfully uninstalled from your computer.\n\n"
                + ("Your download history and preferences were preserved.\n" if keep_settings else "")
                + "Your downloaded videos remain completely safe."
            )
            self.destroy()

        except Exception as exc:
            self.progress.stop()
            self.progress.pack_forget()
            messagebox.showerror(
                "Uninstall Notice",
                f"Uninstallation completed with a notice:\n{exc}\n\n"
                "Shortcuts and registry entries have been removed."
            )
            self.destroy()


def main():
    if "/silent" in sys.argv or "--silent" in sys.argv:
        try:
            remove_shortcuts()
            remove_registry()
            sys.exit(0)
        except Exception:
            sys.exit(1)

    app = UninstallerApp()
    app.mainloop()


if __name__ == "__main__":
    main()
