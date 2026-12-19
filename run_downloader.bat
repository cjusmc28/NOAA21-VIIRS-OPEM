@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo ERROR: Setup has not been completed. Run setup_windows.bat first.
    pause
    exit /b 1
)

set "ORDER_URL=%~1"
if not defined ORDER_URL (
    echo NOAA-21 CLASS Order Downloader
    echo.
    set /p "ORDER_URL=Paste the completed CLASS HTTPS order URL: "
)

if not defined ORDER_URL (
    echo ERROR: No CLASS order URL was provided.
    pause
    exit /b 1
)

echo.
echo Step 1 of 2: Inventorying the CLASS order...
".venv\Scripts\python.exe" -m noaa21_downloader --config config.toml class-inventory --order-url "%ORDER_URL%"
if errorlevel 1 (
    echo.
    echo ERROR: The CLASS order could not be inventoried.
    pause
    exit /b 1
)

echo.
echo Step 2 of 2: Downloading, resuming, and checksumming files...
".venv\Scripts\python.exe" -m noaa21_downloader --config config.toml download
set "RESULT=%errorlevel%"
echo.
if "%RESULT%"=="0" (
    echo Download workflow completed successfully.
) else (
    echo Download workflow stopped with an error. Run this file again to resume.
)
pause
exit /b %RESULT%
