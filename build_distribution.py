#!/usr/bin/env python3
"""Compatibility entry point; automatically relaunches with 64-bit Python 3.12."""
from __future__ import annotations

import os
import struct
import subprocess
import sys
from pathlib import Path


def main() -> int:
    if os.name == "nt" and (sys.version_info[:2] != (3, 12) or struct.calcsize("P") != 8):
        try:
            print(f"Detected Python {sys.version.split()[0]}; retrying with 64-bit Python 3.12...")
            result = subprocess.run(["py", "-3.12", str(Path(__file__).resolve())], cwd=Path(__file__).resolve().parent)
            return result.returncode
        except FileNotFoundError:
            print("ERROR: Python 3.12 was not found. Install 64-bit Python 3.12 and run this again.")
            return 1

    from build_windows_release import main as build_main
    try:
        build_main()
        return 0
    except Exception as exc:
        print(f"Build failed: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
