# Asks each Business Central API for its data and compares it with the contract
# (docs\bc_api_contract.md). Needs no database: the first test of a new BC connection.
#   scripts\bc_check.ps1

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Push-Location (Join-Path $Root "backend")
try {
    uv run python -m app.cli bc-check
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
