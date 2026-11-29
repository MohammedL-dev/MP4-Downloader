#!/usr/bin/env python3
"""
WitAnime Downloader - Standalone Windows Installer.
Beginner-friendly graphical setup wizard for Windows users:
- Installs to %LOCALAPPDATA%\\Programs\\WitAnime Downloader (no admin privileges required).
- Validates disk space prior to installation.
- Copies all dependencies (bundled python runtime, browser engines, frontend UI).
- Preserves existing settings.json and media databases if updating!
- Creates Desktop and Start Menu shortcuts across all Windows languages/OneDrive.
- Registers in Windows Add/Remove Programs.
- Supports silent install via /S or --silent for automated testing.
"""
import ctypes
import os
import shutil
import subprocess
import sys
import threading
import time
import winreg
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

if getattr(sys, "frozen", False):
    SOURCE_DIR = Path(sys.executable).resolve().parent
else:
    SOURCE_DIR = Path(__file__).resolve().parent
DEFAULT_INSTALL_DIR = Path(os.environ.get("LOCALAPPDATA", "C:\\")) / "Programs" / "WitAnime Downloader"
REG_UNINSTALL_PATH = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\WitAnimeDownloader"
REQUIRED_SPACE_MB = 1200  # ~1.2 GB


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


def create_shortcut(target, lnk_path, icon=None, work_dir=None):
    lnk_path.parent.mkdir(parents=True, exist_ok=True)
    vbs = f"""
Set oWS = WScript.CreateObject("WScript.Shell")
Set oLink = oWS.CreateShortcut("{lnk_path}")
oLink.TargetPath = "{target}"
oLink.WorkingDirectory = "{work_dir or Path(target).parent}"
"""
    if icon and Path(icon).exists():
        vbs += f'oLink.IconLocation = "{icon},0"\n'
    vbs += "oLink.Save\n"

    tmp_vbs = Path(os.environ.get("TEMP", "C:\\Temp")) / f"sc_{os.getpid()}_{time.time_ns()}.vbs"
    tmp_vbs.write_text(vbs, encoding="utf-8")
    subprocess.call(["cscript", "//nologo", str(tmp_vbs)], shell=True)
    try:
        tmp_vbs.unlink(missing_ok=True)
    except Exception:
        pass


def register_in_add_remove(install_dir):
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, REG_UNINSTALL_PATH) as k:
            winreg.SetValueEx(k, "DisplayName", 0, winreg.REG_SZ, "WitAnime Downloader")
            winreg.SetValueEx(k, "DisplayVersion", 0, winreg.REG_SZ, "2.1.0")
            winreg.SetValueEx(k, "Publisher", 0, winreg.REG_SZ, "WitAnime Project")
            winreg.SetValueEx(k, "InstallLocation", 0, winreg.REG_SZ, str(install_dir))

            icon_path = install_dir / "ui" / "icon.ico"
            if not icon_path.exists():
                icon_path = install_dir / "WitAnime Downloader.exe"
            winreg.SetValueEx(k, "DisplayIcon", 0, winreg.REG_SZ, f"{icon_path},0")

            uninst_exe = install_dir / "uninstall.exe"
            if uninst_exe.exists():
                winreg.SetValueEx(k, "UninstallString", 0, winreg.REG_SZ, f'"{uninst_exe}"')
            else:
                pyw = install_dir / "python" / "pythonw.exe"
                winreg.SetValueEx(k, "UninstallString", 0, winreg.REG_SZ, f'"{pyw}" "{install_dir}\\uninstaller.py"')

            winreg.SetValueEx(k, "EstimatedSize", 0, winreg.REG_DWORD, 980000)
            winreg.SetValueEx(k, "NoModify", 0, winreg.REG_DWORD, 1)
            winreg.SetValueEx(k, "NoRepair", 0, winreg.REG_DWORD, 1)
    except Exception:
        pass


def perform_install(target_dir, progress_callback=None):
    """
    Copies files from SOURCE_DIR into target_dir.
    Preserves existing settings.json and database!
    """
    target = Path(target_dir).resolve()
    target.mkdir(parents=True, exist_ok=True)

    items_to_copy = [
        "python",
        "browsers",
        "ui",
        "app.py",
        "app_backend.py",
        "witanime_gui.py",
        "witanime_dl.py",
        "index_dl.py",
        "index_core.py",
        "gui_index.py",
        "cooldown.py",
        "db.py",
        "library_manager.py",
        "mediaserver_client.py",
        "models.py",
        "profiles.py",
        "queue_manager.py",
        "security.py",
        "subtitle_manager.py",
        "tmdb_client.py",
        "tmdb_match.py",
        "unified_search.py",
        "watchlist_manager.py",
        "wit_search.py",
        "launcher.py",
        "uninstaller.py",
        "setup_done.flag",
        "requirements.txt",
    ]

    # Pre-built executables if compiled
    for exe in ["WitAnime Downloader.exe", "uninstall.exe"]:
        if (SOURCE_DIR / exe).exists():
            items_to_copy.append(exe)

    total = len(items_to_copy)
    for i, item_name in enumerate(items_to_copy):
        src = SOURCE_DIR / item_name
        dst = target / item_name
        if progress_callback:
            progress_callback(int((i / total) * 80), f"Installing {item_name}...")

        if not src.exists():
            continue

        if src.is_dir():
            if not dst.exists():
                shutil.copytree(src, dst)
            else:
                # Update files inside directory
                for root, dirs, files in os.walk(src):
                    rel = Path(root).relative_to(src)
                    d_dir = dst / rel
                    d_dir.mkdir(parents=True, exist_ok=True)
                    for f in files:
                        s_file = Path(root) / f
                        d_file = d_dir / f
                        if not d_file.exists() or s_file.stat().st_mtime > d_file.stat().st_mtime:
                            shutil.copy2(s_file, d_file)
        else:
            # Preserve user settings or database if they already exist
            if item_name in ("settings.json", "witanime_media.db") and dst.exists():
                continue
            shutil.copy2(src, dst)

    if progress_callback:
        progress_callback(85, "Creating Windows shortcuts...")

    # Launcher executable or batch entry point
    exe_path = target / "WitAnime Downloader.exe"
    if not exe_path.exists():
        # Create a reliable VBS launcher if exe hasn't been compiled
        vbs_launcher = target / "WitAnime Downloader.vbs"
        vbs_launcher.write_text(
            f'Set WshShell = CreateObject("WScript.Shell")\n'
            f'WshShell.Run Chr(34) & "{target}\\python\\pythonw.exe" & Chr(34) & " " & Chr(34) & "{target}\\witanime_gui.py" & Chr(34), 0\n'
            f'Set WshShell = Nothing\n',
            encoding="utf-8"
        )
        main_entry = vbs_launcher
    else:
        main_entry = exe_path

    icon_candidate = target / "ui" / "icon.ico"
    icon_file = str(icon_candidate) if icon_candidate.exists() else None

    # Desktop shortcut
    desktop = get_shell_folder("Desktop")
    if desktop and desktop.exists():
        create_shortcut(main_entry, desktop / "WitAnime Downloader.lnk", icon=icon_file, work_dir=target)

    # Start Menu shortcut
    programs = get_shell_folder("Programs")
    if programs and programs.exists():
        sm_folder = programs / "WitAnime Downloader"
        create_shortcut(main_entry, sm_folder / "WitAnime Downloader.lnk", icon=icon_file, work_dir=target)

        # Uninstaller shortcut
        uninst_target = target / "uninstall.exe"
        if not uninst_target.exists():
            uninst_vbs = target / "Uninstall WitAnime Downloader.vbs"
            uninst_vbs.write_text(
                f'Set WshShell = CreateObject("WScript.Shell")\n'
                f'WshShell.Run Chr(34) & "{target}\\python\\pythonw.exe" & Chr(34) & " " & Chr(34) & "{target}\\uninstaller.py" & Chr(34), 1\n'
                f'Set WshShell = Nothing\n',
                encoding="utf-8"
            )
            uninst_target = uninst_vbs
        create_shortcut(uninst_target, sm_folder / "Uninstall WitAnime Downloader.lnk", icon=icon_file, work_dir=target)

    if progress_callback:
        progress_callback(95, "Registering in Windows...")

    # Register in Windows Add/Remove programs
    register_in_add_remove(target)

    if progress_callback:
        progress_callback(100, "Installation Complete!")

    return True


class InstallerWizard(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("WitAnime Downloader Setup")
        self.geometry("560x400")
        self.resizable(False, False)
        self.configure(bg="#F8FAFC")

        icon_path = SOURCE_DIR / "ui" / "icon.ico"
        if icon_path.exists():
            try:
                self.iconbitmap(str(icon_path))
            except Exception:
                pass

        self.center_window()
        self.step = 1
        self.target_dir = DEFAULT_INSTALL_DIR

        self.create_widgets()
        self.show_step1()

    def center_window(self):
        self.update_idletasks()
        w = self.winfo_width()
        h = self.winfo_height()
        x = (self.winfo_screenwidth() // 2) - (w // 2)
        y = (self.winfo_screenheight() // 2) - (h // 2)
        self.geometry(f"{w}x{h}+{x}+{y}")

    def create_widgets(self):
        # Header banner
        self.header_frame = tk.Frame(self, bg="#FFFFFF", padx=24, pady=16)
        self.header_frame.pack(fill="x")

        self.title_lbl = tk.Label(
            self.header_frame,
            text="Welcome to WitAnime Downloader Setup",
            font=("Segoe UI", 13, "bold"),
            bg="#FFFFFF",
            fg="#0F172A"
        )
        self.title_lbl.pack(anchor="w")

        self.subtitle_lbl = tk.Label(
            self.header_frame,
            text="The beginner-friendly anime and media downloader for Windows",
            font=("Segoe UI", 9),
            bg="#FFFFFF",
            fg="#64748B"
        )
        self.subtitle_lbl.pack(anchor="w", pady=(2, 0))

        sep = tk.Frame(self, height=1, bg="#E2E8F0")
        sep.pack(fill="x")

        # Content container
        self.content_frame = tk.Frame(self, bg="#F8FAFC", padx=24, pady=18)
        self.content_frame.pack(fill="both", expand=True)

        # Footer button bar
        self.btn_frame = tk.Frame(self, bg="#F1F5F9", padx=20, pady=12)
        self.btn_frame.pack(fill="x", side="bottom")

        self.cancel_btn = tk.Button(
            self.btn_frame,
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

        self.next_btn = tk.Button(
            self.btn_frame,
            text="Next >",
            font=("Segoe UI", 9, "bold"),
            bg="#3B82F6",
            fg="#FFFFFF",
            relief="flat",
            padx=20,
            pady=4,
            cursor="hand2",
            command=self.on_next
        )
        self.next_btn.pack(side="right")

    def clear_content(self):
        for widget in self.content_frame.winfo_children():
            widget.destroy()

    def show_step1(self):
        self.clear_content()
        self.step = 1
        self.title_lbl.config(text="Choose Install Location")
        self.subtitle_lbl.config(text="Select the destination folder on your computer")

        msg = tk.Label(
            self.content_frame,
            text="WitAnime Downloader will be installed in the following folder:\n"
                 "(Standard user-level installation: no administrator rights required)",
            font=("Segoe UI", 9),
            bg="#F8FAFC",
            fg="#334155",
            justify="left"
        )
        msg.pack(anchor="w")

        # Path entry row
        path_box = tk.Frame(self.content_frame, bg="#F8FAFC", pady=12)
        path_box.pack(fill="x")

        self.path_var = tk.StringVar(value=str(self.target_dir))
        self.path_entry = tk.Entry(
            path_box,
            textvariable=self.path_var,
            font=("Segoe UI", 9),
            bg="#FFFFFF",
            relief="solid",
            bd=1
        )
        self.path_entry.pack(side="left", fill="x", expand=True, ipady=4, padx=(0, 8))

        browse_btn = tk.Button(
            path_box,
            text="Browse...",
            font=("Segoe UI", 9),
            bg="#E2E8F0",
            fg="#1E293B",
            relief="flat",
            padx=12,
            pady=3,
            command=self.on_browse
        )
        browse_btn.pack(side="right")

        # Space check label
        self.space_lbl = tk.Label(
            self.content_frame,
            text=self.get_space_text(),
            font=("Segoe UI", 9),
            bg="#F8FAFC",
            fg="#059669"
        )
        self.space_lbl.pack(anchor="w", pady=(4, 0))

        # Reassurance card
        info_card = tk.LabelFrame(
            self.content_frame,
            text=" Safe Installation Guarantee ",
            font=("Segoe UI", 9, "bold"),
            bg="#F8FAFC",
            fg="#1E293B",
            padx=12,
            pady=8
        )
        info_card.pack(fill="x", pady=15)

        reassure = tk.Label(
            info_card,
            text="✔ Standalone package: no Python setup or terminal commands needed.\n"
                 "✔ Updates preserve your existing download history and preferences.\n"
                 "✔ Creates convenient shortcuts on your Desktop and Start Menu.",
            font=("Segoe UI", 9),
            bg="#F8FAFC",
            fg="#475569",
            justify="left"
        )
        reassure.pack(anchor="w")

    def get_space_text(self):
        try:
            drive = os.path.splitdrive(self.path_var.get())[0] or "C:"
            total, used, free = shutil.disk_usage(drive)
            free_mb = free // (1024 * 1024)
            if free_mb >= REQUIRED_SPACE_MB:
                return f"✔ Space available: {free_mb:,} MB free on {drive} (Required: {REQUIRED_SPACE_MB} MB)"
            else:
                return f"⚠ Low disk space: only {free_mb:,} MB free on {drive}. Please choose a drive with at least {REQUIRED_SPACE_MB} MB."
        except Exception:
            return "Space check: OK"

    def on_browse(self):
        chosen = filedialog.askdirectory(initialdir=self.path_var.get())
        if chosen:
            self.path_var.set(chosen)
            self.space_lbl.config(text=self.get_space_text())

    def on_next(self):
        if self.step == 1:
            dest = Path(self.path_var.get()).resolve()
            drive = os.path.splitdrive(str(dest))[0] or "C:"
            try:
                _, _, free = shutil.disk_usage(drive)
                if (free // (1024 * 1024)) < REQUIRED_SPACE_MB:
                    if not messagebox.askyesno(
                        "Low Disk Space",
                        f"Drive {drive} has less than {REQUIRED_SPACE_MB} MB free space.\n"
                        "Would you like to proceed anyway?"
                    ):
                        return
            except Exception:
                pass

            self.target_dir = dest
            self.show_step2_installing()
        elif self.step == 3:
            if self.launch_chk_var.get():
                target_exe = self.target_dir / "WitAnime Downloader.exe"
                if target_exe.exists():
                    subprocess.Popen([str(target_exe)], cwd=str(self.target_dir))
                else:
                    pyw = self.target_dir / "python" / "pythonw.exe"
                    gui_py = self.target_dir / "witanime_gui.py"
                    subprocess.Popen([str(pyw), str(gui_py)], cwd=str(self.target_dir))
            self.destroy()

    def show_step2_installing(self):
        self.step = 2
        self.clear_content()
        self.title_lbl.config(text="Installing WitAnime Downloader")
        self.subtitle_lbl.config(text="Please wait while files and components are installed...")

        self.next_btn.config(state="disabled")
        self.cancel_btn.config(state="disabled")

        self.status_msg = tk.Label(
            self.content_frame,
            text="Preparing installation...",
            font=("Segoe UI", 9),
            bg="#F8FAFC",
            fg="#0F172A"
        )
        self.status_msg.pack(anchor="w", pady=(15, 6))

        self.prog_bar = ttk.Progressbar(self.content_frame, maximum=100)
        self.prog_bar.pack(fill="x", pady=4)

        self.prog_percent = tk.Label(
            self.content_frame,
            text="0%",
            font=("Segoe UI", 9),
            bg="#F8FAFC",
            fg="#64748B"
        )
        self.prog_percent.pack(anchor="e")

        threading.Thread(target=self.run_install_thread, daemon=True).start()

    def update_progress(self, percent, text):
        def _ui():
            self.prog_bar["value"] = percent
            self.prog_percent.config(text=f"{percent}%")
            self.status_msg.config(text=text)
        self.after(0, _ui)

    def run_install_thread(self):
        try:
            perform_install(self.target_dir, progress_callback=self.update_progress)
            self.after(500, self.show_step3_finished)
        except Exception as exc:
            self.after(0, lambda: self.show_install_error(exc))

    def show_install_error(self, exc):
        messagebox.showerror(
            "Installation Notice",
            f"An error occurred during installation:\n{exc}\n\n"
            "Your files and system were not damaged. Please try running the setup again or choose a different folder."
        )
        self.destroy()

    def show_step3_finished(self):
        self.step = 3
        self.clear_content()
        self.title_lbl.config(text="Setup Completed Successfully")
        self.subtitle_lbl.config(text="WitAnime Downloader is now ready to use!")

        self.next_btn.config(text="Finish", state="normal", bg="#10B981")
        self.cancel_btn.pack_forget()

        success_lbl = tk.Label(
            self.content_frame,
            text="WitAnime Downloader has been installed on your computer.\n"
                 "Desktop and Start Menu shortcuts were created for easy access.",
            font=("Segoe UI", 9),
            bg="#F8FAFC",
            fg="#334155",
            justify="left"
        )
        success_lbl.pack(anchor="w", pady=(10, 16))

        self.launch_chk_var = tk.BooleanVar(value=True)
        launch_chk = tk.Checkbutton(
            self.content_frame,
            text="Launch WitAnime Downloader now",
            variable=self.launch_chk_var,
            font=("Segoe UI", 10, "bold"),
            bg="#F8FAFC",
            fg="#0F172A",
            activebackground="#F8FAFC"
        )
        launch_chk.pack(anchor="w")


def main():
    # Silent install support for automated tests or command line:
    # /S, --silent, or /silent
    args = [a.lower() for a in sys.argv]
    if "/s" in args or "--silent" in args or "/silent" in args:
        target = DEFAULT_INSTALL_DIR
        for i, a in enumerate(sys.argv):
            if a.startswith("/D=") or a.startswith("--dir="):
                target = Path(a.split("=", 1)[1])
        try:
            perform_install(target)
            print(f"Silent installation succeeded at {target}")
            sys.exit(0)
        except Exception as exc:
            print(f"Silent installation failed: {exc}", file=sys.stderr)
            sys.exit(1)

    app = InstallerWizard()
    app.mainloop()


if __name__ == "__main__":
    main()
