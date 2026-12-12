# WitAnime Downloader — unified Windows installer and release process

This project now uses one Windows Setup executable for first installation, in-app updates, and uninstall. The Setup executable downloads only the fixed Windows release package and its SHA-256 sidecar from the public GitHub Releases endpoint for `MohammedL-dev/MP4-Downloader`.

## Build a release on the development PC

Use a Windows 10/11 development PC and a **64-bit Python 3.12** installation. This is a maintainer build prerequisite only; friends installing the app do not need Python, Git, or development tools. The repository's embedded `python/` runtime is packaged for end users and is not the PyInstaller build environment.

1. Open PowerShell in the project root.
2. Install the build dependency into the developer Python 3.12 environment:

   ```powershell
   py -3.12 -m pip install --upgrade pip
   py -3.12 -m pip install -r requirements.txt -r requirements-test.txt pyinstaller
   ```

3. Run the project deployment tests, then build both one-file Windows executables and the complete runtime package:

   ```powershell
   py -3.12 -m pytest -q
   ```

   ```powershell
   py -3.12 .\build_windows_release.py
   ```

The script refuses to run outside Windows, with a Python version other than 3.12, or with 32-bit Python. It requires the existing `ui\icon.ico`, the bundled `python\` runtime, and `browsers\` Chromium/FFmpeg runtime. It builds the app launcher and Setup with PyInstaller, then creates an explicit allowlist staging directory and a SHA-256 manifest.

## Review before publishing

Inspect these outputs under `dist\`:

- `WitAnime-Downloader-Setup.exe` — the single file friends download.
- `WitAnime-Downloader-Windows.zip` — complete ready-to-run app, embedded Python, browser and FFmpeg runtime, app icon, and an in-package copy of Setup.
- `WitAnime-Downloader-Windows.zip.sha256` — checksum sidecar required by Setup.
- `RELEASE_CONTENTS.txt` — exact package path inventory.
- `RELEASE_SECURITY_REPORT.txt` — file count, expanded size, and package exclusions.

The builder reopens the finished ZIP, verifies its CRCs, manifest/file-set equality, and every payload SHA-256. It does not push to GitHub or publish a release. Review the inventory and security report yourself before uploading anything.

The current application version is declared as `APP_VERSION` in `app_backend.py`. The release tag must be the exact stable version with a `v` prefix, for example `v2.1.2` for version `2.1.2`. Do not publish a tag/package version mismatch.

## Publish the first release manually

1. Commit and push the reviewed source changes using your normal Git workflow. `BACKUP_TO_GITHUB.bat` is now review-first: it lists the exact staged files, asks before a local commit, then audits outgoing commit contents and asks separately before a push. It may refuse to proceed until previously tracked runtime/build/private files have been explicitly untracked. That operation removes them from the current Git index while keeping local working copies; it does not erase prior public history.
2. Open the GitHub Releases page for `MohammedL-dev/MP4-Downloader` and create a new release with the version-matching tag (for example `v2.1.2`). Use a stable, non-prerelease release.
3. Attach **only these three release assets**: `WitAnime-Downloader-Setup.exe`, `WitAnime-Downloader-Windows.zip`, and `WitAnime-Downloader-Windows.zip.sha256`.
4. Publish the release. Do not attach the source ZIP, project folder, `build\`, `dist\`, staging directory, databases, settings, browser profiles, logs, screenshots, or backups.

The updater queries the latest stable release and requires exactly these three assets—no missing, duplicate, or extra assets. The Setup EXE asset is required as part of the distribution contract. It does not clone the repository, fetch source archives, use GitHub authentication, or fall back to arbitrary repository files.

## What friends do

1. Download `WitAnime-Downloader-Setup.exe` from the GitHub Release.
2. Double-click it and follow Setup. No terminal, Git, Python, Node.js, FFmpeg, modern .NET Runtime, or environment-variable configuration is needed. The modern WebView uses the .NET Framework already included with supported Windows 10/11 installations; a Tk fallback remains available if that Windows component is unavailable.
3. Setup downloads the fixed Windows ZIP and checksum over HTTPS, verifies the checksum, release version, complete manifest, every file hash, ZIP integrity, and safe extraction paths. It then stages and replaces only application files under `%LOCALAPPDATA%\Programs\WitAnime Downloader`.
4. Setup creates Start Menu and desktop shortcuts and offers to launch the app.
5. Later, the app checks GitHub Releases. When a newer stable release exists it offers **Update now** and **Later**. Update now launches the same installed Setup executable from a temporary copy, closes the app gracefully, and uses the same verified install/rollback transaction.

**Existing installations need one bootstrap run:** before the new in-app updater can work, a person already using an older build must download and run the new `WitAnime-Downloader-Setup.exe` once. This replaces the old updater path with the unified one. After that, normal updates use the in-app notification and the same Setup system.

User data is kept separately under `%APPDATA%\WitAnime Downloader`. Legacy in-install settings, database/history/watchlist, profiles, index cache, and downloads are copied without overwriting newer per-user files. User-selected download/library folders outside the old install remain at their existing locations. A custom folder located inside the old application directory is copied and its settings path is remapped. A symlink/junction in such an in-install data folder causes Setup to stop before replacement rather than guess how to migrate it. Uninstall keeps per-user data by default; deletion requires the user to uncheck the keep-data option and confirm.

## WebView2 and compatibility

The app's modern interface uses Microsoft Edge WebView2 through pywebview. Setup checks for the Evergreen Runtime and, when missing, downloads Microsoft's official bootstrapper over HTTPS, checks its Microsoft Authenticode signature, and runs it without requesting elevation. The Windows Edge/pywebview backend also relies on the **.NET Framework 4.6.2 or newer**; this is distinct from the modern .NET/.NET Core runtime. Standard Windows 10 22H2 and Windows 11 installations include a compatible .NET Framework version, so a separate modern .NET Runtime installation is not part of this app's setup. Note that normal Windows 10 consumer support ended on October 14, 2025; use Windows 11 or a Windows 10 installation still covered by ESU/LTSC security servicing. On a customized Windows image where the framework is disabled or absent, or when WebView2 initialization fails, the existing classic Tk interface is the fallback. No Windows security feature is disabled.

## Security and release caveats

- The SHA-256 sidecar detects corruption and is cross-checked against GitHub's asset digest when GitHub returns one. It is not a substitute for a signed release: this project does not yet configure a publisher Authenticode certificate or signed release manifest. Consider signing the standalone Setup and the launcher with a trusted Windows code-signing certificate before broad distribution. SmartScreen may show an unfamiliar-app warning until the executable has reputation or is signed. Do not tell friends to bypass security protections.
- The release ZIP is large because Python, Chromium, and FFmpeg are bundled. The present source archive contains approximately 168 MB of embedded Python and 740 MB of browser/FFmpeg resources before release filtering. `python\Scripts` is excluded: those generated command wrappers contain this developer PC’s absolute interpreter path and the application uses Python APIs instead. The real Python runtime, Playwright driver, Chromium, and FFmpeg remain included. Check the generated sizes and available storage before publishing.
- Development/source launches explicitly disable GitHub update checks and cannot launch the installed updater. Only the frozen launcher inside a managed installation enables release checks. This keeps local development separate from the friend’s installed copy.
- The release builder rejects symlinks/junctions rather than following a link outside the project while staging files.
- The archive provided for this work does not contain `.git` metadata. Therefore the actual local Git index, all branches, and full commit history could not be audited from that ZIP. The helper audits the current checkout's tracked files and outgoing commits when run inside the real Git clone. It cannot erase or conclusively audit content already present in remote history. Rotate any credentials that may previously have been committed or pushed.
- Windows-only behavior (real PyInstaller output, Explorer shortcuts, registry entries, WebView2 installer, Defender/SmartScreen behavior, clean-PC install/update/uninstall, and rollback on Windows) must be validated on a Windows test machine before a public release. The focused automated tests run here cover archive validation, allowlisting, migration, updater release-asset validation, install-target guards, and backup safety. The complete project suite exceeded the execution time limit in this Linux environment, so it is not reported as passing. These tests do not replace Windows integration tests.
