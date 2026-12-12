# Runs the backend tests.
#   scripts\test.ps1               fast tests (no database needed)
#   scripts\test.ps1 -Integration  also the tests against your local database

param([switch]$Integration)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Push-Location (Join-Path $Root "backend")
try {
    if ($Integration) {
        uv run pytest
    } else {
        uv run pytest -m "not db"
    }
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
