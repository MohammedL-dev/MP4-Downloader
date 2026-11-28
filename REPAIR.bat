@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title WitAnime Downloader - Repair
echo.
echo  This repairs the program. It needs internet and takes a few minutes.
echo  Your settings and downloaded files are NOT touched.
echo.
pause
set "PY="
if exist "%~dp0python\python.exe" set "PY=%~dp0python\python.exe"
if not defined PY if exist "%~dp0runtime\python.exe" set "PY=%~dp0runtime\python.exe"
if not defined PY ( py -3 -c "import sys" >nul 2>&1 && set "PY=py -3" )
if not defined PY ( python -c "import sys" >nul 2>&1 && set "PY=python" )
if not defined PY ( echo  Python was not found. Double-click "START HERE.bat" for help. & pause & exit /b 1 )
set "PLAYWRIGHT_BROWSERS_PATH=%~dp0browsers"
%PY% -m ensurepip --upgrade >nul 2>&1
%PY% -m pip install --disable-pip-version-check --upgrade --force-reinstall -r requirements.txt
%PY% -m playwright install chromium
if exist gui_error.log del gui_error.log
echo.
echo  Done. Now double-click "START HERE.bat".
pause
