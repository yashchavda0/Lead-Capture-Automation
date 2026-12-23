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

Write-Host ""
Write-Host "Done. Next:"
Write-Host "  conda activate $envName"
Write-Host "  python main.py --recon     # log in once, save snapshots"
Write-Host "  python main.py --dry-run   # watch leads, never buy"
