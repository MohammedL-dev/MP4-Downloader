# Additional requested changes

## Automatic updates

- Added a startup check against the latest stable release in a public GitHub repository.
- Added an in-app update banner with **Update now** and **Later** actions.
- Added a version dismissal preference so the same release is not shown repeatedly after choosing Later.
- Added a release ZIP builder with per-file SHA-256 manifest entries and an installer worker that backs up overwritten application files and rolls back failed copies.
- The first Windows installer must copy `updater.py`, `apply_update.py`, and `update_config.json`. These are now in the installer copy list.
- The updater is configured to use `MohammedL-dev/MP4-Downloader`. It will only show an update when that public repository publishes a stable GitHub Release containing `WitAnime-Downloader-Update.zip`. Keep that release asset dedicated to WitAnime Downloader.

## 111477 mixed-release option

A **Mix releases** choice is added only when no single release covers every indexed episode. It chooses an available file for each indexed episode across releases. Episodes absent from every release are not invented or queued. If a single release already covers the full indexed set, the extra option is not shown.

## UI corrections

- Smart-profile alternatives now render strings and structured objects as readable labels/reasons instead of coercing objects to `[object Object]`.
- Watchlist cards detect TMDB poster URLs and send them through the TMDB image loader. TMDB poster URLs remain at the existing `w500` image size, which is suitable for the card display; the bug was the incorrect loader routing, not an intentionally low-resolution TMDB source.

## Windows icon and caption

- The COLOR artwork from `logo-pack/color/` is the multi-size executable, Setup, installer registry, and shortcut icon (`ui/icon.ico`). The icon preserves transparency and includes 16, 32, 48, 64, 128, and 256 px images.
- The WHITE artwork from `logo-pack/white/` is used by the live native window/taskbar icon (`ui/icon-window.ico`) and the sidebar logo. The sidebar places the white artwork on the theme accent surface so it stays visible in light and dark themes.
- The favicon uses `logo-pack/favicon.ico`; the build allowlist packages the exact logo-pack paths used at runtime.
- The Windows AppUserModelID remains `WitAnime.Downloader`. The EXE and shortcuts stay COLOR as requested; Windows shell implementations that choose the embedded executable resource rather than the live HWND icon may still display the COLOR icon on the taskbar.
- The native Windows minimize, maximize, and close buttons remain unchanged.

## Verification and limits

- Python compilation and `node --check ui/app.js` pass.
- Seven focused tests pass for mixed-release selection and updater integrity/path/version behavior.
- The complete pytest collection cannot run on Linux because `tests/test_packaging.py` imports Windows-only `winreg`. A broader run excluding that test timed out, so the remaining suite is not fully verified.
- A real Windows WebView2/title-bar/taskbar test and Windows installer rebuild still need to be performed on Windows.
- The update ZIP produced by `build_update_package.py` is a **code-only release asset**, not an initial full Windows install package.


## Version 2.1.2 changes

- Moved download history into a dedicated per-user `download_history.sqlite3` store. The old `download_history` table is imported idempotently without deleting it; new history entries are committed per episode only after a successful completion and keyed by source/show/season/episode identity.
- Added episode-level retry, Retry all failed, and selected-episode history unmarking. Completed episodes are excluded from retry selections.
- Added the configurable 300 MB default Minimum free disk space reserve (0 disables it), persisted settings migration, current free-space display, and actionable low-space errors.
- Replaced obsolete icon assets with the new logo-pack and corrected COLOR vs WHITE usage across runtime and distribution.
