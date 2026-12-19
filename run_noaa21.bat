@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo ERROR: Setup has not been completed. Run setup_windows.bat first.
    exit /b 1
)
".venv\Scripts\python.exe" -m noaa21_downloader %*
exit /b %errorlevel%
