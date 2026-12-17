# Writes the sample invoice PDFs (one per test scenario) to samples\invoices\.
# Upload them on the Invoices tab; the fake AI reads them. Same files every time.
#   scripts\make_samples.ps1
# B4b: fresh copies of samples already used, with new invoice numbers (samples\invoices\copies):
#   scripts\make_samples.ps1 -Copy BC,F,G,X-RATE

param(
    [string[]]$Copy = @()
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Push-Location (Join-Path $Root "backend")
try {
    if ($Copy.Count -gt 0) {
        uv run python -m app.cli make-samples --copy @Copy
    } else {
        uv run python -m app.cli make-samples
    }
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
