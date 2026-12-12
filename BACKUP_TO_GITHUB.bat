@echo off
setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0"
title WitAnime Downloader - Safe Git Backup

echo ============================================================
echo  WitAnime Downloader - Review-first Git backup
echo ============================================================
echo.
echo This script stages only an explicit source-code allowlist.
echo It shows every staged path and asks before commit and push.
echo It never uploads automatically.
echo.

if exist "%~dp0python\python.exe" (
    "%~dp0python\python.exe" "%~dp0git_backup_safety.py"
    set "RESULT=!ERRORLEVEL!"
) else (
    where py >nul 2>&1
    if errorlevel 1 (
        echo ERROR: Python is required on the developer PC to run the safety review.
        echo Install Python 3.12 or restore the bundled python\python.exe runtime.
        set "RESULT=1"
    ) else (
        py -3 "%~dp0git_backup_safety.py"
        set "RESULT=!ERRORLEVEL!"
    )
)

echo.
if not "!RESULT!"=="0" echo Review stopped with exit code !RESULT!. No automatic upload was performed.
pause
exit /b !RESULT!
