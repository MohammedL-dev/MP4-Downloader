@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title WitAnime Downloader

rem ---- 1. find Python (own copy in "python" or "runtime" folder first, then the one installed on this PC) ----
set "PY="
set "PYW="
if exist "%~dp0python\python.exe"  set "PY=%~dp0python\python.exe"  & set "PYW=%~dp0python\pythonw.exe"
if not defined PY if exist "%~dp0runtime\python.exe" set "PY=%~dp0runtime\python.exe" & set "PYW=%~dp0runtime\pythonw.exe"
if not defined PY ( py -3 -c "import sys" >nul 2>&1 && set "PY=py -3" & set "PYW=pyw -3" )
if not defined PY ( python -c "import sys" >nul 2>&1 && set "PY=python" & set "PYW=pythonw" )
if not defined PY goto :nopython

rem ---- 2. first-time setup (only runs when something is missing) ----
set "PLAYWRIGHT_BROWSERS_PATH=%~dp0browsers"
%PY% -c "import webview, playwright, requests" >nul 2>&1
if errorlevel 1 (
  echo.
  echo  First-time setup - this takes about a minute and needs internet.
  echo  Please wait, this window closes by itself when it is done.
  echo.
  %PY% -m ensurepip --upgrade >nul 2>&1
  %PY% -m pip install --disable-pip-version-check -r requirements.txt
  if errorlevel 1 goto :setupfailed
)
if not exist "%~dp0browsers" (
  echo  Downloading the built-in browser ^(one time, about 150 MB^)...
  %PY% -m playwright install chromium
  if errorlevel 1 goto :setupfailed
)

rem ---- 3. open the program ----
if defined PYW ( start "" %PYW% witanime_gui.py ) else ( start "" %PY% witanime_gui.py )
exit /b 0

:nopython
echo.
echo  Python is not installed on this PC, and this program needs it.
echo.
echo  A web page will open now. Download Python, run the installer and
echo  TICK THE BOX "Add python.exe to PATH" on its first screen.
echo  Then double-click this file again.
echo.
start "" "https://www.python.org/downloads/"
pause
exit /b 1

:setupfailed
echo.
echo  Setup did not finish. Please check that you are connected to the internet,
echo  then double-click this file again. If it keeps failing, send a photo of
echo  this window to the person who gave you the program.
echo.
pause
exit /b 1
