@echo off
setlocal
cd /d "%~dp0"

echo NOAA-21 VIIRS Downloader and OPEM Windows Setup
echo.

for /f %%L in ('powershell -NoProfile -Command "$pwd.Path.Length"') do set "PROJECT_PATH_LENGTH=%%L"
if %PROJECT_PATH_LENGTH% GTR 120 (
    echo ERROR: This project folder path is too long for reliable Python operation.
    echo Current path length: %PROJECT_PATH_LENGTH% characters
    echo Move the extracted folder to a short location, such as C:\NOAA21_OPEM,
    echo delete the old .venv folder, and run setup_windows.bat again.
    exit /b 1
)

where py >nul 2>nul
if errorlevel 1 (
    echo ERROR: The Windows Python launcher, py.exe, was not found.
    echo Install Python 3.11 or newer and enable the Python launcher.
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo Creating the Python virtual environment...
    py -3 -m venv .venv
    if errorlevel 1 exit /b 1
)

echo Verifying pip...
".venv\Scripts\python.exe" -m ensurepip --upgrade
if errorlevel 1 (
    echo ERROR: Python could not install or repair pip.
    exit /b 1
)

echo Installing the downloader, OPEM, and test dependencies...
".venv\Scripts\python.exe" -m pip install --upgrade pip
if errorlevel 1 exit /b 1
".venv\Scripts\python.exe" -m pip install -e ".[dev]"
if errorlevel 1 exit /b 1

echo Running verification tests...
".venv\Scripts\python.exe" -m pytest -q
if errorlevel 1 exit /b 1

echo.
echo Setup completed successfully.
echo Use run_downloader.bat for a completed CLASS order.
echo Use run_noaa21.bat for advanced downloader commands and run_opem.bat for OPEM.
endlocal
