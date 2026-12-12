# WitAnime Downloader v2.1.2

Release tag: `v2.1.2`

## Fixes and improvements

- **Download history:** A dedicated SQLite history database now lives in the per-user data folder. Existing rows are imported from the old application database without removing the source rows. New rows are saved immediately after each episode completes successfully, using stable source/show/season/episode identity; deleting the media file no longer clears its downloaded state.
- **History controls:** The episode picker distinguishes files currently on disk from episodes remembered in history. Selected history entries can be unmarked without deleting files. A file that still exists on disk is still skipped, so move or delete it before downloading that episode again. Legacy title-keyed records remain readable.
- **Episode retry:** Failed/attention/stopped episodes can be retried individually or together. The retry request includes only the failed episode IDs, so completed episodes are not selected again. Existing `.part` resume behavior is retained for direct downloads; stale browser-download partials are cleaned before restarting.
- **Disk space:** Added a `Minimum free disk space` setting, defaulting to 300 MB. Set it to 0 MB to disable the reserve. The downloader and legacy Tk fallback share the same setting; low-space messages tell users how to change it. Current free space is shown for both configured download folders.
- **Branding:** Replaced obsolete icon assets with the new `logo-pack`. COLOR multi-size ICO is used for executable/Setup/shortcuts; WHITE is used for the runtime window and sidebar logo. Referenced assets are explicitly added to the complete release build allowlist.
- **Version:** Bumped from 2.1.1 to 2.1.2. Installer identity and install location are unchanged to preserve in-place upgrades and user data.

## Release validation

The supplied project archive contains no `.git` metadata, so its local tags and branches could not be inspected. The GitHub Releases page identifies `v2.1.1` as the latest stable release (published December 1, 2026). Publish this version as the next stable release with tag `v2.1.2` after a Windows build and integration test. Attach the three assets required by the existing updater: `WitAnime-Downloader-Setup.exe`, `WitAnime-Downloader-Windows.zip`, and `WitAnime-Downloader-Windows.zip.sha256`.

The updater already compares semantic version tuples (including tags with a leading `v`), so `2.1.2` is newer than `2.1.1`. The Windows PyInstaller/installer/WebView2/taskbar and in-place upgrade flows still require final testing on Windows; they cannot be executed in this Linux workspace.
