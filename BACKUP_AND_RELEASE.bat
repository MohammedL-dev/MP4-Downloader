@echo off
setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0"
title WitAnime Downloader - Backup and Release

rem Release builds must use 64-bit Python 3.12. Never fall back to the newest
rem installed Python, because that may be 3.13+ and cannot build this release.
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
        echo ERROR: 64-bit Python 3.12 is not installed or is not available through the Python Launcher.
        echo Install Python 3.12 x64. Python 3.13 cannot build this release.
        pause
        exit /b 1
    )
    set "PYCMD=py -3.12"
)

echo ============================================================
echo  WitAnime Downloader - Backup + GitHub Release
echo ============================================================
echo.
echo  Python command: %PYCMD%
echo.
echo   [1] ONE-CLICK RELEASE  (auto version, source backup, rebuild, publish)
echo   [2] Back up source to GitHub only
echo   [3] Publish existing files in dist\ (no rebuild or version change)
echo   [4] Rebuild, back up source, and publish using the current version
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
echo --- One-click release: version, source backup, build, and publish ---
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
