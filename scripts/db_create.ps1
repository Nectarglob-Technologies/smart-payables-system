# Creates ANOTHER database on this PostgreSQL server for the same roles (B0), e.g. one for
# your real BC sandbox next to the fake-data one. The roles must exist (scripts\db_setup.ps1).
#   scripts\db_create.ps1                                  creates smart_payables_bc
#   scripts\db_create.ps1 -Name smart_payables_bc -AdminUser postgres
# Then: put DB_NAME=<name> in the .env that should use it, and run scripts\migrate.ps1.

param(
    [string]$Name = "smart_payables_bc",
    [string]$DbHost = "localhost",
    [int]$Port = 5432,
    [string]$AdminUser = "postgres"
)

$ErrorActionPreference = "Stop"
if ($Name -notmatch '^[a-z][a-z0-9_]{2,62}$') {
    Write-Host "Use lowercase letters, digits and _ only, e.g. smart_payables_bc" -ForegroundColor Red
    exit 1
}
if (-not (Get-Command psql -ErrorAction SilentlyContinue)) {
    Write-Host "psql not found. Add PostgreSQL's bin folder to PATH, e.g.:" -ForegroundColor Red
    Write-Host '  $env:Path += ";C:\Program Files\PostgreSQL\16\bin"'
    exit 1
}

$sql = @"
\set ON_ERROR_STOP on
CREATE DATABASE $Name OWNER pay_owner ENCODING 'UTF8' TEMPLATE template0;
REVOKE CONNECT ON DATABASE $Name FROM PUBLIC;
GRANT  CONNECT ON DATABASE $Name TO pay_owner, pay_app, pay_readonly;
ALTER ROLE pay_owner    IN DATABASE $Name SET search_path = pay, public;
ALTER ROLE pay_app      IN DATABASE $Name SET search_path = pay, public;
ALTER ROLE pay_readonly IN DATABASE $Name SET search_path = pay, public;
ALTER DATABASE $Name SET timezone = 'Asia/Kolkata';
"@
$file = New-TemporaryFile
try {
    Set-Content -Path $file -Value $sql -Encoding ascii
    Write-Host "Creating database $Name (psql asks for the $AdminUser password)" -ForegroundColor Cyan
    psql -h $DbHost -p $Port -U $AdminUser -d postgres -f $file
    if ($LASTEXITCODE -ne 0) { Write-Host "Failed (does $Name already exist?)" -ForegroundColor Red; exit $LASTEXITCODE }
} finally {
    Remove-Item $file -ErrorAction SilentlyContinue
}
Write-Host ""
Write-Host "Database $Name created (empty)." -ForegroundColor Green
Write-Host "Next: set DB_NAME=$Name in the .env that should use it, then scripts\migrate.ps1"
