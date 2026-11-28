@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title WitAnime Downloader - repair
echo This will redo the first-time setup (needs internet).
echo.
pause
if exist "%~dp0setup_done.flag" del /q "%~dp0setup_done.flag"
if exist "%~dp0browsers" rmdir /s /q "%~dp0browsers"
call "%~dp0Start WitAnime Downloader.bat"
