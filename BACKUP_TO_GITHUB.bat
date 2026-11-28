@echo off
setlocal enabledelayedexpansion
title WitAnime Downloader - Backup to GitHub
cd /d "%~dp0"

echo =======================================================
echo          WitAnime Downloader - GitHub Backup
echo =======================================================
echo.

git rev-parse --is-inside-work-tree >nul 2>&1
if %ERRORLEVEL% neq 0 (
    echo [ERROR] This folder is not a Git repository.
    pause
    exit /b 1
)

:: Check if remote origin is configured
git remote get-url origin >nul 2>&1
if %ERRORLEVEL% neq 0 (
    echo [NOTICE] No GitHub remote repository linked yet.
    echo.
    echo Please create a new repository on GitHub (https://github.com/new)
    echo Then paste your GitHub repository URL below:
    echo (Example: https://github.com/your-username/WitAnime-Downloader.git)
    echo.
    set /p REPO_URL="Enter GitHub repository URL: "
    if "!REPO_URL!"=="" (
        echo [ERROR] No URL entered. Backup aborted.
        pause
        exit /b 1
    )
    git remote add origin !REPO_URL!
    echo [OK] Remote 'origin' linked to !REPO_URL!
    echo.
)

echo Checking for changes...
git status --short
echo.

set /p MSG="Enter backup commit description (Press Enter for auto-date): "
if "!MSG!"=="" (
    for /f "tokens=1-4 delims=/ " %%a in ("%DATE%") do (
        set TDATE=%%a-%%b-%%c
    )
    set MSG=Backup on !DATE! !TIME!
)

echo.
echo [1/3] Staging changes...
git add .

echo [2/3] Creating commit...
git commit -m "!MSG!"
if %ERRORLEVEL% neq 0 (
    echo [INFO] No new changes to commit, or commit already up to date.
)

echo [3/3] Pushing to GitHub (main branch)...
git push -u origin main
if %ERRORLEVEL% neq 0 (
    echo.
    echo [!] Push failed. Possible reasons:
    echo     1. GitHub requires you to sign in (check browser or credential prompt).
    echo     2. Remote repository has commits that need pulling first.
    echo     3. URL or permissions need checking.
) else (
    echo.
    echo =======================================================
    echo   [SUCCESS] Your backup has been pushed to GitHub!
    echo =======================================================
)

echo.
pause
