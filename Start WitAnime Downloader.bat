@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title WitAnime Downloader

set "PY=%~dp0python\python.exe"
set "PYW=%~dp0python\pythonw.exe"

if not exist "%PY%" goto nopython

if exist "%~dp0setup_done.flag" goto run

echo ============================================================
echo   FIRST-TIME SETUP - only happens once
echo   Needs internet. Takes about 3 to 10 minutes.
echo   Please do NOT close this window.
echo ============================================================
echo.
set "PLAYWRIGHT_BROWSERS_PATH=%~dp0browsers"

echo [1/2] Installing components...
"%PY%" -m pip install --disable-pip-version-check --no-warn-script-location playwright requests
if errorlevel 1 goto fail

echo.
echo [2/2] Downloading the browser, about 150 MB...
"%PY%" -m playwright install chromium
if errorlevel 1 goto fail

echo done> "%~dp0setup_done.flag"
echo.
echo Setup finished. Opening the program...
timeout /t 2 >nul

:run
start "" "%PYW%" "%~dp0witanime_gui.py"
exit /b 0

:nopython
echo.
echo   The "python" folder was not found next to this file.
echo.
echo   You probably started this from INSIDE the zip file.
echo   Close this window, right-click the ZIP file,
echo   choose "Extract All...", then open the extracted folder
echo   and double-click this file again.
echo.
pause
exit /b 1

:fail
echo.
echo ============================================================
echo   SETUP FAILED
echo   - Check that the internet is working, then double-click
echo     "Start WitAnime Downloader.bat" again.
echo   - If it keeps failing, try "Repair setup.bat".
echo   - If it still fails, send a photo/screenshot of this window
echo     to the person who gave you this program.
echo ============================================================
echo.
pause
exit /b 1
