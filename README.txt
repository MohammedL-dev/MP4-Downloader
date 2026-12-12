WitAnime Downloader - UI Release and GitHub Allowlist Fix

WHAT THIS PATCH FIXES
- Adds ui/redesign.css and ui/palettes.css to the Windows release package.
- Adds ui/icon-sparkle.png and all four UI SVG logo variants to the Windows release package.
- Adds those same UI assets to the GitHub source-backup allowlist.
- Adds history_sync.py to both the Windows release source list and GitHub source-backup allowlist.
- Adds regression tests so these files cannot silently disappear from future release/backup allowlists.

APPLY
1. Extract this ZIP into the root of your WitAnime-Downloader project folder.
2. Allow it to replace build_windows_release.py and git_backup_safety.py.
3. Allow it to replace the two files under tests\.
4. Run BACKUP_AND_RELEASE.bat and choose option 1 (one-click release).
5. Review the source files the backup script proposes. Confirm the UI assets and history_sync.py are included, then approve the GitHub backup/push.
6. Publish as a NEW version. Do not overwrite the already-published broken release version.

IMPORTANT
- The patch does not contain your UI assets; it updates the allowlists so the existing files in your project are included.
- Confirm these files still exist in your project before releasing:
  ui\redesign.css
  ui\palettes.css
  ui\icon-sparkle.png
  ui\logo.svg
  ui\logo-black.svg
  ui\logo-white.svg
  ui\logo-with-sparkles.svg
  history_sync.py
- Windows installer/build execution must be performed on your Windows development PC.
