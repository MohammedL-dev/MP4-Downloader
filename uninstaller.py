#!/usr/bin/env python3
"""Compatibility shim for older installations; uninstall is owned by Setup.exe."""
from __future__ import annotations
import subprocess
import sys
from pathlib import Path


def main() -> int:
    root = Path(__file__).resolve().parent
    setup = root / "WitAnime-Downloader-Setup.exe"
    if not setup.is_file():
        print("The unified installer is missing. Download the current Setup executable from GitHub Releases.", file=sys.stderr)
        return 1
    return subprocess.call([str(setup), "--uninstall"], cwd=str(root))


if __name__ == "__main__":
    raise SystemExit(main())
