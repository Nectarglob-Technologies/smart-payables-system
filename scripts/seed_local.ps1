# Creates (or updates) our test company, its Business Central connection, the demo users,
# the default rules and the repeating jobs in the database,
# from the SP_* and BC_* settings in backend\.env. Safe to run again, e.g. after changing BC_MODE.
#   scripts\seed_local.ps1

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Push-Location (Join-Path $Root "backend")
try {
    uv run python -m app.cli seed-local
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
