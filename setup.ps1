# One-time setup on a new PC.
# Usage (PowerShell, in this folder):  .\setup.ps1
# Uses conda env "mybot_nlu"; creates it if missing.

$ErrorActionPreference = "Stop"
$envName = "mybot_nlu"
Set-Location $PSScriptRoot

$envs = conda env list | Out-String
if ($envs -notmatch "(?m)^$envName\s") {
    Write-Host "Creating conda env $envName (Python 3.11)..."
    conda create -y -n $envName python=3.11
}

Write-Host "Installing Python packages..."
conda run -n $envName python -m pip install -r requirements.txt

Write-Host "Installing Playwright Chromium (used only if Google Chrome is missing)..."
conda run -n $envName python -m playwright install chromium

New-Item -ItemType Directory -Force data, logs, recon | Out-Null

Write-Host "Running tests..."
conda run -n $envName python -m pytest -q -p no:anyio tests

Write-Host "Creating the desktop shortcut 'Start IndiaMART bot'..."
$desktop = [Environment]::GetFolderPath("Desktop")
$lnk = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $desktop "Start IndiaMART bot.lnk"))
$lnk.TargetPath = Join-Path $PSScriptRoot "Start IndiaMART bot.bat"
$lnk.WorkingDirectory = $PSScriptRoot
$lnk.IconLocation = "$env:SystemRoot\System32\shell32.dll,137"
$lnk.Description = "Start the IndiaMART bot and its settings page"
$lnk.Save()

Write-Host ""
Write-Host "Done. Daily use: double-click 'Start IndiaMART bot' on the desktop."
Write-Host ""
Write-Host "First time only: log in to IndiaMART once for each bot in config\workers.txt."
Write-Host "In this PowerShell window:"
Write-Host "  conda activate $envName"
foreach ($w in Get-Content "config\workers.txt" | Where-Object { $_.Trim() -and -not $_.Trim().StartsWith("#") }) {
    $w = $w.Trim()
    if ($w -eq "main") { Write-Host "  python main.py --recon" }
    else { Write-Host "  python main.py --account $w --recon" }
}
Write-Host "Each opens Chrome: log in with mobile number and OTP, wait for the BuyLead list,"
Write-Host "press Enter in this window, then type q and Enter."
