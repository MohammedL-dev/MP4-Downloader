#!/usr/bin/env python3
"""Retired legacy update worker.

WitAnime Downloader now has one supported update path: the installed
WitAnime-Downloader-Setup.exe. This compatibility stub intentionally performs
no download, extraction, file replacement, or restart.
"""
from __future__ import annotations

import sys


def main() -> int:
    print(
        "This legacy update worker has been retired. "
        "Use the installed WitAnime-Downloader-Setup.exe or the in-app Update now action.",
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
