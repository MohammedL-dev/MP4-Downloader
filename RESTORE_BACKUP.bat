@echo off
setlocal enabledelayedexpansion
title WitAnime Downloader - Restore from Backup
cd /d "%~dp0"

echo =======================================================
echo         WitAnime Downloader - Backup History
echo =======================================================
echo.

git rev-parse --is-inside-work-tree >nul 2>&1
if %ERRORLEVEL% neq 0 (
    echo [ERROR] This folder is not a Git repository.
    pause
    exit /b 1
)

echo Recent Backups / Commits:
echo -------------------------------------------------------
git log --oneline -n 15
echo -------------------------------------------------------
echo.
echo Options:
echo   1. Discard all uncommitted changes (revert to last backup)
echo   2. Restore a specific backup commit
echo   3. Pull latest backup from GitHub
echo   4. Exit
echo.

set /p OPT="Select an option (1-4): "

if "%OPT%"=="1" (
    echo.
    echo WARNING: This will discard any edits made since the last backup.
    set /p CONFIRM="Are you sure? (Y/N): "
    if /i "!CONFIRM!"=="Y" (
        git restore .
        git clean -fd
        echo [OK] Restored to last backup commit.
    ) else (
        echo Cancelled.
    )
) else if "%OPT%"=="2" (
    echo.
    set /p COMMIT_ID="Enter commit hash (e.g. cec7574): "
    if not "!COMMIT_ID!"=="" (
        git checkout !COMMIT_ID! .
        echo [OK] Working files restored to commit !COMMIT_ID!.
    )
) else if "%OPT%"=="3" (
    echo.
    echo Pulling from GitHub...
    git pull origin main
) else (
    echo Exiting.
)

echo.
pause
