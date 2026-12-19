param([string]$OrderUrl)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$Python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) { throw "Setup has not been completed. Run .\Setup-Windows.ps1 first." }
if (-not $OrderUrl) { $OrderUrl = Read-Host "Paste the completed CLASS HTTPS order URL" }
if (-not $OrderUrl) { throw "No CLASS order URL was provided." }
Write-Host "Step 1 of 2: Inventorying the CLASS order..."
& $Python -m noaa21_downloader --config config.toml class-inventory --order-url $OrderUrl
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Write-Host "Step 2 of 2: Downloading, resuming, and checksumming files..."
& $Python -m noaa21_downloader --config config.toml download
exit $LASTEXITCODE
