WitAnime Downloader — Library timeline and scan-root fix

Changes
- Episode metadata now discovers every non-empty season from TMDB TV details, then loads each season's episode list. It no longer limits the show's timeline to seasons that currently have files on disk.
- Episode names and air dates continue to come from TMDB's TV season endpoint. Missing/future episodes are represented by the existing Library UI states.
- When the configured download folders change, a successful scan prunes stale Library index rows outside the new configured roots. It does not delete media files, History, Watchlist, settings, or user data. If one or more configured roots are unavailable, pruning is skipped to avoid accidentally clearing an unplugged drive's index.
- This is a source-only patch. It does not include any database, anime titles, Re:Zero/Made in Abyss/Ben 10 records, history, settings, credentials, downloads, browser profiles, caches, or installer files.
- Installer and WebView2 setup code are not modified.

Apply
1. Close WitAnime Downloader.
2. Extract the ZIP over the project root, preserving the WitAnime-Downloader folder.
3. Reopen the app and run a Library scan. Open each title once to load its full TMDB season/episode timeline.

Notes
- Changing the download path does not automatically create an isolated app-data database. The Library index is stored in the app's user-data database and can therefore be shared by separate copies that use the same Windows user-data location. This patch makes a successful scan reconcile the index to the currently configured roots.
- If TMDB credentials are missing, invalid, or the network is unavailable, the app cannot fetch episode names/schedules; local files remain indexed and can be retried later.

Verification
- Focused Library, History, and UI contract tests: 23 passed.
- Python compilation and JavaScript syntax checks are expected to be run against the updated project before release.
