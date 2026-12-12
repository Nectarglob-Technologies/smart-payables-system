# Creates the smart_payables database on a NEW PostgreSQL server (e.g. a new laptop).
# Runs sql\01 as the postgres admin, then sql\02-04 as pay_owner.
#   scripts\db_setup.ps1
#   scripts\db_setup.ps1 -DbHost localhost -Port 5432 -AdminUser postgres
# Already done on this machine? Don't run it again: script 01 stops with "role already exists".
# Tip: avoid double quotes (") in passwords; PowerShell 5.1 passes them to psql incorrectly.

param(
    [string]$DbHost = "localhost",
    [int]$Port = 5432,
    [string]$AdminUser = "postgres"
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Sql = Join-Path $Root "sql"

if (-not (Get-Command psql -ErrorAction SilentlyContinue)) {
    Write-Host "psql not found. Add PostgreSQL's bin folder to PATH, e.g.:" -ForegroundColor Red
    Write-Host '  $env:Path += ";C:\Program Files\PostgreSQL\16\bin"'
    exit 1
}

function Read-Password([string]$Prompt) {
    $secure = Read-Host -Prompt $Prompt -AsSecureString
    return [System.Net.NetworkCredential]::new("", $secure).Password
}

$ownerPwd = Read-Password "New password for pay_owner"
$appPwd = Read-Password "New password for pay_app"
$readonlyPwd = Read-Password "New password for pay_readonly"

Write-Host "== 01: database and roles (psql asks for the $AdminUser password)" -ForegroundColor Cyan
psql -h $DbHost -p $Port -U $AdminUser -d postgres `
    -v "owner_password=$ownerPwd" -v "app_password=$appPwd" -v "readonly_password=$readonlyPwd" `
    -f (Join-Path $Sql "01_create_database_and_roles.sql")
if ($LASTEXITCODE -ne 0) { Write-Host "Script 01 failed." -ForegroundColor Red; exit $LASTEXITCODE }

$env:PGPASSWORD = $ownerPwd
try {
    foreach ($name in "02_schema.sql", "03_grants.sql", "04_reference_data.sql") {
        Write-Host "== $name" -ForegroundColor Cyan
        psql -h $DbHost -p $Port -U pay_owner -d smart_payables -q -f (Join-Path $Sql $name)
        if ($LASTEXITCODE -ne 0) { Write-Host "$name failed." -ForegroundColor Red; exit $LASTEXITCODE }
    }
} finally {
    Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue
}

Write-Host ""
Write-Host "Database ready. Put the pay_app and pay_owner passwords in backend\.env." -ForegroundColor Green
