# Switches between your settings files (B0): backend\.env is what every script and the app use.
#   scripts\switch_env.ps1            shows which one is active
#   scripts\switch_env.ps1 fake       backend\.env.fake  -> backend\.env  (fake BC, test data)
#   scripts\switch_env.ps1 bc         backend\.env.bc    -> backend\.env  (your real BC sandbox)
# The first time, your current backend\.env is saved as backend\.env.fake.
# Close the API/worker/web windows first and start scripts\dev.ps1 again afterwards.
# The .env.* files hold passwords and secrets: .gitignore keeps them out of Git.

param([ValidateSet("", "fake", "bc")][string]$Target = "")

$ErrorActionPreference = "Stop"
$Backend = Join-Path (Split-Path -Parent $PSScriptRoot) "backend"
$EnvFile = Join-Path $Backend ".env"
$Marker = Join-Path $Backend ".env.active"

if (-not (Test-Path (Join-Path $Backend ".env.fake")) -and (Test-Path $EnvFile)) {
    Copy-Item $EnvFile (Join-Path $Backend ".env.fake")
    Set-Content $Marker "fake"
    Write-Host "Saved your current backend\.env as backend\.env.fake" -ForegroundColor Cyan
}

if ($Target -eq "") {
    $active = if (Test-Path $Marker) { Get-Content $Marker } else { "unknown" }
    $mode = (Select-String -Path $EnvFile -Pattern '^\s*BC_MODE\s*=\s*(\S+)' -ErrorAction SilentlyContinue).Matches.Groups[1].Value
    $db = (Select-String -Path $EnvFile -Pattern '^\s*DB_NAME\s*=\s*(\S+)' -ErrorAction SilentlyContinue).Matches.Groups[1].Value
    if (-not $mode) { $mode = "fake (default)" }
    if (-not $db) { $db = "smart_payables (default)" }
    Write-Host "Active: $active   BC_MODE=$mode   DB_NAME=$db"
    exit 0
}

$source = Join-Path $Backend ".env.$Target"
if (-not (Test-Path $source)) {
    Write-Host "backend\.env.$Target doesn't exist yet." -ForegroundColor Red
    Write-Host "Create it from backend\.env.fake (copy it) and change the settings (docs\bc_realtime.md)."
    exit 1
}
Copy-Item $source $EnvFile -Force
Set-Content $Marker $Target
Write-Host "Now using backend\.env.$Target. Restart scripts\dev.ps1." -ForegroundColor Green
