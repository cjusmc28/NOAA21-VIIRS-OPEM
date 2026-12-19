$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

Write-Host "NOAA-21 VIIRS Downloader and OPEM Windows Setup"

if ($PSScriptRoot.Length -gt 120) {
    throw "The project path is $($PSScriptRoot.Length) characters long. Move the extracted folder to a short path, such as C:\NOAA21_OPEM, delete the old .venv folder, and run setup again."
}

if (-not (Get-Command py -ErrorAction SilentlyContinue)) {
    throw "The Windows Python launcher, py.exe, was not found. Install Python 3.11 or newer with the launcher enabled."
}

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Host "Creating the Python virtual environment..."
    & py -3 -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw "Virtual environment creation failed." }
}

$Python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
Write-Host "Verifying pip..."
& $Python -m ensurepip --upgrade
if ($LASTEXITCODE -ne 0) { throw "Python could not install or repair pip." }
Write-Host "Installing the downloader, OPEM, and test dependencies..."
& $Python -m pip install --upgrade pip
if ($LASTEXITCODE -ne 0) { throw "pip upgrade failed." }
& $Python -m pip install -e ".[dev]"
if ($LASTEXITCODE -ne 0) { throw "Package installation failed." }

Write-Host "Running verification tests..."
& $Python -m pytest -q
if ($LASTEXITCODE -ne 0) { throw "Verification tests failed." }

Write-Host "Setup completed successfully."
Write-Host "Use .\Run-Downloader.ps1 for a completed CLASS order."
Write-Host "Use .\Invoke-NOAA21.ps1 for advanced commands and .\Run-OPEM.ps1 for OPEM."
