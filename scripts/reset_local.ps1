# Deletes ALL local data (companies, users, BC copies, jobs, audit log) and keeps the tables
# and reference data. Then sets everything up again with the fake BC data.
#   scripts\reset_local.ps1          asks before deleting
#   scripts\reset_local.ps1 -Yes     no question (for scripts)
# Only works when APP_ENV=local. Stop the worker first.

param([switch]$Yes)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Push-Location (Join-Path $Root "backend")
try {
    if ($Yes) { uv run python -m app.cli reset-local --yes } else { uv run python -m app.cli reset-local }
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    uv run python -m app.cli seed-local
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    uv run python -m app.cli sync --full
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
