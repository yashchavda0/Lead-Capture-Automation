# Makes a zip of this folder to copy to another PC.
# Leaves out Chrome logins (they do not work on another PC; log in again there),
# logs, snapshots, the lead database and test caches.
# Usage (PowerShell, in this folder):  .\tools\make_package.ps1
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
$stamp = Get-Date -Format "yyyyMMdd_HHmm"
$zip = Join-Path ([Environment]::GetFolderPath("Desktop")) "IndiaMART_bot_$stamp.zip"
$stage = Join-Path $env:TEMP "IndiaMART_bot_$stamp"
$skipDirs = @("chrome_profile", "logs", "recon", "data", "__pycache__", ".pytest_cache", ".git")

if (Test-Path $stage) { Remove-Item -Recurse -Force $stage }
$target = Join-Path $stage "IndiaMark Automation"
Get-ChildItem -Path $root -Recurse -File | Where-Object {
    $rel = $_.FullName.Substring($root.Length + 1)
    ($rel -ne "config\python_path.txt") -and
    -not ($rel.Split("\") | Where-Object { $skipDirs -contains $_ })
} | ForEach-Object {
    $dest = Join-Path $target $_.FullName.Substring($root.Length + 1)
    New-Item -ItemType Directory -Force (Split-Path $dest) | Out-Null
    Copy-Item $_.FullName $dest
}
# The new PC starts in test mode (never buys) until switched to live in the settings page.
$cfg = Join-Path $target "config\settings.yaml"
$text = [IO.File]::ReadAllText($cfg) -replace '(?m)^dry_run:\s*false', 'dry_run: true'
[IO.File]::WriteAllText($cfg, $text, (New-Object Text.UTF8Encoding $false))
Compress-Archive -Path $target -DestinationPath $zip -Force
Remove-Item -Recurse -Force $stage
Write-Host "Package ready: $zip"
