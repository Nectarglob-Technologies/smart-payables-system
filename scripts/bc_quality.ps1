# What in the synced BC data needs fixing before invoices can match (B0). Read only.
#   scripts\bc_quality.ps1

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Push-Location (Join-Path $Root "backend")
try {
    uv run python -m app.cli bc-quality
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
