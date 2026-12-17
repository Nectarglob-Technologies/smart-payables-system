# B6a: is BC ready for Smart Payables to create purchase invoices? Read only.
#   scripts\bc_posting_check.ps1

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Push-Location (Join-Path $Root "backend")
try {
    uv run python -m app.cli bc-posting-check
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
