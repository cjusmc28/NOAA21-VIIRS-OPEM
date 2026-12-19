param([Parameter(ValueFromRemainingArguments = $true)][string[]]$Arguments)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$Python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) { throw "Setup has not been completed. Run .\Setup-Windows.ps1 first." }
& $Python -m noaa21_downloader @Arguments
exit $LASTEXITCODE
