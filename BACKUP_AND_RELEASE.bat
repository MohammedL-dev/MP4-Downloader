@echo off
setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0"
title WitAnime Downloader - Backup and Release

echo ============================================================
echo  WitAnime Downloader - Backup + GitHub Release
echo ============================================================
echo.
echo Checking critical source files and release allowlists...

rem These files form the current 111477/search pipeline. A file can exist
rem locally but still be omitted if either Python allowlist is not updated.
set "CHECK_FAILED=0"
for %%F in (app_backend.py witanime_gui.py gui_index.py index_core.py index_dl.py tmdb_match.py unified_search.py wit_search.py wit_resolver.py library_metadata.py ratings.py) do (
    if not exist "%~dp0%%F" (
        echo [MISSING] %%F
        set "CHECK_FAILED=1"
    )
    findstr /i /c:"%%F" "%~dp0build_windows_release.py" >nul
    if errorlevel 1 (
        echo [NOT IN WINDOWS RELEASE] %%F
        set "CHECK_FAILED=1"
    )
    findstr /i /c:"%%F" "%~dp0git_backup_safety.py" >nul
    if errorlevel 1 (
        echo [NOT IN GITHUB SOURCE BACKUP] %%F
        set "CHECK_FAILED=1"
    )
)
if not "!CHECK_FAILED!"=="0" (
    echo.
    echo ERROR: The 111477/search source set is incomplete or absent from an allowlist.
    echo Do not publish. Update build_windows_release.py and/or git_backup_safety.py,
    echo then run this BAT again.
    pause
    exit /b 1
)
echo [OK] Critical 111477/search files exist and are listed in both allowlists.
echo.

rem Release builds must use 64-bit Python 3.12. Never fall back to Python 3.13+.
set "PYCMD="
if exist "%~dp0python\python.exe" (
    "%~dp0python\python.exe" -c "import sys,struct; raise SystemExit(0 if sys.version_info[:2] == (3,12) and struct.calcsize('P') == 8 else 1)" >nul 2>&1
    if not errorlevel 1 set "PYCMD="%~dp0python\python.exe""
)
if not defined PYCMD (
    where py >nul 2>&1
    if errorlevel 1 (
        echo ERROR: Python Launcher was not found.
        echo Install 64-bit Python 3.12, including the Python Launcher, then run this file again.
        pause
        exit /b 1
    )
    py -3.12 -c "import sys,struct; raise SystemExit(0 if sys.version_info[:2] == (3,12) and struct.calcsize('P') == 8 else 1)" >nul 2>&1
    if errorlevel 1 (
        echo ERROR: 64-bit Python 3.12 is not installed or unavailable through the Python Launcher.
        echo Python 3.13 cannot build this release.
        pause
        exit /b 1
    )
    set "PYCMD=py -3.12"
)

echo Python command: %PYCMD%
echo.
echo   [1] ONE-CLICK RELEASE  (version confirmation, build, source backup, publish)
echo   [2] Back up source to GitHub only
echo   [3] Re-publish current version (NO version bump; users get no update)
echo   [4] Rebuild and publish current version (NO version bump)
echo   [5] Check existing release files without publishing (dry run)
echo.
choice /c 12345 /n /m "Choose 1-5: "
set "PICK=!ERRORLEVEL!"
echo.

if "!PICK!"=="1" goto one_click
if "!PICK!"=="2" goto backup_only
if "!PICK!"=="3" goto release_only
if "!PICK!"=="4" goto build
if "!PICK!"=="5" goto dry_run
exit /b 1

:one_click
echo --- One-click release: version, build, source backup, and publish ---
%PYCMD% "%~dp0publish_release.py" --one-click
set "RESULT=!ERRORLEVEL!"
goto finish

:build
echo --- Step 1 of 3: build using the current APP_VERSION ---
%PYCMD% "%~dp0build_windows_release.py"
if errorlevel 1 (
    echo.
    echo Build failed. Nothing was backed up or published.
    pause
    exit /b 1
)
echo.
echo --- Step 2 of 3: source backup (review-first) ---
%PYCMD% "%~dp0git_backup_safety.py"
if errorlevel 1 (
    echo.
    echo Backup stopped. The release was NOT published.
    pause
    exit /b 1
)
echo.
echo --- Step 3 of 3: GitHub Release ---
%PYCMD% "%~dp0publish_release.py" --yes
set "RESULT=!ERRORLEVEL!"
goto finish

:backup_only
%PYCMD% "%~dp0git_backup_safety.py"
set "RESULT=!ERRORLEVEL!"
goto finish

:release_only
%PYCMD% "%~dp0publish_release.py" --yes
set "RESULT=!ERRORLEVEL!"
goto finish

:dry_run
%PYCMD% "%~dp0publish_release.py" --dry-run
set "RESULT=!ERRORLEVEL!"
goto finish

:finish
echo.
if not "!RESULT!"=="0" echo Stopped with exit code !RESULT!. Read the message above.
pause
exit /b !RESULT!
