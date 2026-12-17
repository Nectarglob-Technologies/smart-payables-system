# Switches between your settings files (B0): backend\.env is what every script and the app use.
#   scripts\switch_env.ps1            shows which one is active
#   scripts\switch_env.ps1 fake       backend\.env.fake  -> backend\.env  (fake BC, test data)
#   scripts\switch_env.ps1 bc         backend\.env.bc    -> backend\.env  (your real BC sandbox)
# The first time, your current backend\.env is saved as backend\.env.fake (or .env.bc if it
# points to a real BC).
# Safety checks (A9): .env.fake must say BC_MODE=fake, .env.bc must say BC_MODE=sandbox, and
# the two may not share a database (DB_NAME) or a file folder (STORAGE_LOCAL_ROOT).
# Close the API/worker/web windows first and start scripts\dev.ps1 again afterwards.
# The .env.* files hold passwords and secrets: .gitignore keeps them out of Git.

param([ValidateSet("", "fake", "bc")][string]$Target = "")

$ErrorActionPreference = "Stop"
$Backend = Join-Path (Split-Path -Parent $PSScriptRoot) "backend"
$EnvFile = Join-Path $Backend ".env"
$Marker = Join-Path $Backend ".env.active"
$Defaults = @{ "BC_MODE" = "fake"; "DB_NAME" = "smart_payables"; "STORAGE_LOCAL_ROOT" = "storage" }

function Get-Setting([string]$File, [string]$Name) {
    if (-not (Test-Path $File)) { return $null }
    $found = Select-String -Path $File -Pattern "^\s*$Name\s*=\s*(\S+)" -ErrorAction SilentlyContinue
    if ($found) { return $found.Matches[0].Groups[1].Value }
    return $Defaults[$Name]
}

function Show-Problem([string]$Message) {
    Write-Host $Message -ForegroundColor Red
    Write-Host "Nothing was switched. Fix it with: notepad <file>, then run this again."
    exit 1
}

# First run: keep the current settings under the right name
$fake = Join-Path $Backend ".env.fake"
$bc = Join-Path $Backend ".env.bc"
if (-not (Test-Path $fake) -and (Test-Path $EnvFile)) {
    if ((Get-Setting $EnvFile "BC_MODE") -eq "sandbox") {
        if (-not (Test-Path $bc)) {
            Copy-Item $EnvFile $bc
            Set-Content $Marker "bc"
            Write-Host "Your backend\.env points to a real BC: saved it as backend\.env.bc" -ForegroundColor Cyan
        }
        Write-Host "There is no backend\.env.fake yet: copy backend\.env.example to it and fill it in" -ForegroundColor Yellow
        Write-Host "(BC_MODE=fake, DB_NAME=smart_payables, STORAGE_LOCAL_ROOT=storage)."
    } else {
        Copy-Item $EnvFile $fake
        Set-Content $Marker "fake"
        Write-Host "Saved your current backend\.env as backend\.env.fake" -ForegroundColor Cyan
    }
}

if ($Target -eq "") {
    $active = if (Test-Path $Marker) { Get-Content $Marker } else { "unknown" }
    $mode = Get-Setting $EnvFile "BC_MODE"
    $db = Get-Setting $EnvFile "DB_NAME"
    Write-Host "Active: $active   BC_MODE=$mode   DB_NAME=$db"
    exit 0
}

$source = Join-Path $Backend ".env.$Target"
if (-not (Test-Path $source)) {
    Write-Host "backend\.env.$Target doesn't exist yet." -ForegroundColor Red
    Write-Host "Create it from backend\.env.example and change the settings (docs\bc_realtime.md)."
    exit 1
}

# Safety checks: the mix-up where both files pointed to one database can't happen again
$expected = if ($Target -eq "fake") { "fake" } else { "sandbox" }
$mode = Get-Setting $source "BC_MODE"
if ($mode -ne $expected) {
    Show-Problem "backend\.env.$Target says BC_MODE=$mode, but it must say BC_MODE=$expected."
}
$other = if ($Target -eq "fake") { $bc } else { $fake }
if (Test-Path $other) {
    foreach ($name in "DB_NAME", "STORAGE_LOCAL_ROOT") {
        $mine = Get-Setting $source $name
        if ($mine -eq (Get-Setting $other $name)) {
            Show-Problem "backend\.env.fake and backend\.env.bc both say $name=$mine. They need their own (e.g. smart_payables / smart_payables_bc, storage / storage_bc)."
        }
    }
}

Copy-Item $source $EnvFile -Force
Set-Content $Marker $Target
$db = Get-Setting $EnvFile "DB_NAME"
Write-Host "Now using backend\.env.$Target (BC_MODE=$mode, DB_NAME=$db). Restart scripts\dev.ps1." -ForegroundColor Green
