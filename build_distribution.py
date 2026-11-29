#!/usr/bin/env python3
"""
build_distribution.py - Automates building all Windows executables for WitAnime Downloader:
1. WitAnime Downloader.exe (native launcher)
2. uninstall.exe (standalone clean uninstaller)
3. WitAnime-Downloader-Setup.exe (standalone graphical installer wizard)
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist"
BUILD = ROOT / "build"
ICON = ROOT / "ui" / "icon.ico"


def run_pyinstaller(name, script_path, icon=None, noconsole=True):
    print(f"[*] Building {name} from {script_path.name}...")
    cmd = [
        "pyinstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--name", name,
    ]
    if noconsole:
        cmd.append("--noconsole")
    if icon and Path(icon).exists():
        cmd.extend(["--icon", str(icon)])
    cmd.append(str(script_path))

    res = subprocess.run(cmd, cwd=str(ROOT))
    if res.returncode != 0:
        print(f"[!] Error building {name}", file=sys.stderr)
        return False
    print(f"[+] Successfully built {name}")
    return True


def main():
    print("=" * 60)
    print(" WitAnime Downloader - Windows Distribution Build")
    print("=" * 60)

    # 1. Build launcher
    if not run_pyinstaller("WitAnime Downloader", ROOT / "launcher.py", icon=ICON):
        sys.exit(1)

    # Copy launcher to root
    launcher_exe = DIST / "WitAnime Downloader.exe"
    if launcher_exe.exists():
        shutil.copy2(launcher_exe, ROOT / "WitAnime Downloader.exe")

    # 2. Build uninstaller
    if not run_pyinstaller("uninstall", ROOT / "uninstaller.py", icon=ICON):
        sys.exit(1)

    # Copy uninstaller to root
    uninst_exe = DIST / "uninstall.exe"
    if uninst_exe.exists():
        shutil.copy2(uninst_exe, ROOT / "uninstall.exe")

    # 3. Build setup installer
    if not run_pyinstaller("WitAnime-Downloader-Setup", ROOT / "installer_gui.py", icon=ICON):
        sys.exit(1)

    print("\n" + "=" * 60)
    print(" Build Complete!")
    print(f" Standalone Setup: {DIST / 'WitAnime-Downloader-Setup.exe'}")
    print("=" * 60)


if __name__ == "__main__":
    main()
