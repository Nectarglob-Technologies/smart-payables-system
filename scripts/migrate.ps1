# Applies database migrations (Alembic, as pay_owner from backend\.env).
#   scripts\migrate.ps1              upgrade to the latest
#   scripts\migrate.ps1 -Show        show the current version only

param([switch]$Show)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Push-Location (Join-Path $Root "backend")
try {
    if ($Show) {
        uv run alembic current
    } else {
        uv run alembic upgrade head
    }
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
