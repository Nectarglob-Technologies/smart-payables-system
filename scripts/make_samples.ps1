# Writes the sample invoice PDFs (one per test scenario) to samples\invoices\.
# Upload them on the Invoices tab; the fake AI reads them. Same files every time.
#   scripts\make_samples.ps1

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Push-Location (Join-Path $Root "backend")
try {
    uv run python -m app.cli make-samples
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
