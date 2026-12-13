# WitAnime Downloader — UI/UX Audit Implementation Notes

## Original UI redesign (earlier patch)

The audit's P0 workflow-correctness items and the principal P1 accessibility and screen-level improvements have been implemented in the UI layer.

- **Search and Library:** the Library toolbar and search field remain mounted while results update; debounced searches reject stale responses; scan failures remain visible with retry; Library cards are keyboard-operable.
- **Download workflow:** Start and Add to Queue share a pending-action guard; source-specific selections are preserved when switching sources; search has a clear action and live status; episode selection exposes state and count to assistive technology.
- **Queue and Watchlist:** queue mutations check API results, show failure feedback, and roll back optimistic controls where appropriate; check/refresh actions expose pending state; watchlist auto-queue changes roll back on failure.
- **Downloads and dialogs:** polling updates stable progress content instead of replacing the whole view; progress and errors are announced accessibly; dialogs have labels, bounded scrolling, and focus restoration.
- **Settings and setup:** settings saves are serialized and report failures persistently; scroll, focus, and disclosure state are preserved across updates; credential actions show inline results; radio groups use roving keyboard focus; wizard validation and save failures remain visible.
- **History and responsive layout:** history search/sort controls remain mounted while filtering; queue and other views adapt to narrow layouts; focus indicators, control sizing, and text contrast are improved.

## Files included in the original UI-only patch

That first patch overlaid these runtime UI files on an existing project:

- `ui/app.js`
- `ui/index.html`
- `ui/styles.css`

At that stage, no backend API or database schema changes were included. The backend integration follow-up below adds those pieces.

## Applying the original UI-only patch

1. Close WitAnime Downloader.
2. Extract `WitAnime-Downloader-UIUX-Patch.zip` into the application folder, allowing it to replace the three files under `ui/`.
3. Reopen the application.

The patch contains no settings, session, watchlist, history, database, or cache files, so it will not replace those user-data files.

## Verification performed

- `node --check ui/app.js` — passed.
- HTML structural check — passed; no duplicate IDs, missing label targets, unnamed input/select/textarea controls, or HTML parser errors detected.
- CSS parse check — passed; no top-level stylesheet parse errors detected.
- Focused regression tests — **50 passed** across settings save, selection, unified search, watchlist, queue, library, history poster migration, and beginner-friendly behavior.

## Verification limits

- The full test suite could not be completed in this Linux environment. `tests/test_packaging.py` imports Windows-only `winreg`, so collection fails outside Windows. A broader run excluding that test timed out; this is not evidence of a test failure, but it remains unverified.
- A real Windows WebView2 / pywebview end-to-end session was not available here. Please smoke-test the actual desktop app before distributing a rebuilt installer, especially downloads, Library scanning, credential tests, and first-run setup.
- This is an updated source package, not a rebuilt Windows executable or installer.


## Backend integration follow-up

The backend follow-up patch adds the data and behavior needed by the redesigned Library and Watchlist screens:

- Library records are reconciled against Download History so canonical show titles, media categories, and saved posters are restored. Leading WitAnime filenames such as `E07 - ...` are parsed as episode 7 of the containing show rather than as a separate movie.
- Episode timelines combine files currently on disk with Download History. The UI can distinguish **On disk**, **Downloaded earlier** (recorded in History but no longer present), and **Not downloaded** (no file or History record).
- The scanner classifies paths relative to the configured scan root, merges conflicting hints for a shared download directory, and supports a persisted per-title category override.
- Library records expose `last_scanned_at` and `added_at`; resolved posters are persisted in the Library database.
- History cards open the shared Library title page. Removing a title from History on that page is a soft delete with an Undo action; video files and Library records are not deleted.
- Unknown settings such as `palette` survive save/load. Watchlist responses include a canonical `url`, `has_new`, and `latest_episode`; pending episodes are acknowledged only after queueing or download completion. Auto-check runs every 30 minutes for shows with Auto-Check enabled while the app is running.

### Files in the backend follow-up patch

- `app_backend.py`
- `db.py`
- `library_manager.py`
- `watchlist_manager.py`
- `ui/app.js`
- `ui/icon.ico` and `ui/icon-window.ico` (regenerated from `ui/logo.svg`)
- Regression tests under `tests/`

### Follow-up verification

- Focused Library, History, Watchlist, settings, and migration tests: **35 passed**.
- Backend API tests: **18 passed**.
- Python compile checks and `node --check ui/app.js`: passed.
- The included sample databases were checked: Re:Zero resolves to its canonical title and saved poster, with episodes 1–6 marked downloaded earlier and episode 7 on disk; Ben 10 is classified as TV.
- The complete test suite was not completed in this environment. Its Windows packaging test requires `winreg`, and a broader Linux run exceeded the available execution window. A real Windows WebView2 session and rebuilt installer remain to be smoke-tested on Windows.

## General Library recognition correction (supersedes the earlier scanner-classification note)

The previous backend follow-up still allowed scan-location/category hints to influence classification in some call paths and relied too much on History matching. The updated Library implementation removes directory-based category inference for automatic scans and resolves episodic series against TMDB metadata instead. Japanese-origin/language animation is categorized as Anime; other animated series and ordinary series are categorized as TV. A manual per-title override remains available.

Filename recognition now handles common season/episode and anime release conventions. Episode-only prefixes are associated with a meaningful show folder, while files without a reliable show identity are skipped. This prevents release-site strings such as `E07 - [site] ...` from being stored as show names. A rescan cleans stale incorrect file associations.

The Library title page now obtains episode titles from TMDB's TV season-details endpoint, caches them in the local Library database, and shows them alongside both on-disk and missing episode states. The filename remains the fallback when TMDB has no usable episode name. Future-dated episodes are excluded from the missing-download checklist until their air date.

The user explicitly requested that title `111477` not be queried to obtain episode names. The new Library metadata module uses TMDB only; it does not use the 111477-specific index, parser, downloader, or plan files. TMDB's API is free for non-commercial use with attribution; the Help/About UI includes TMDB's required notice and a logo/link. Commercial use requires a separate license.

### Files in this implementation update

- `db.py`, `library_manager.py`, `library_metadata.py`, `app_backend.py`
- `ui/app.js`, `ui/styles.css`
- `tests/test_library_general_metadata.py`

### Verification for this update

- 28 focused tests passed.
- Python compilation and JavaScript syntax checks passed.
- A full-suite run and Windows WebView2/installer smoke test remain outstanding.
