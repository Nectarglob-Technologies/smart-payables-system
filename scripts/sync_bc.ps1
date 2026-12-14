# Copies Business Central data (vendors, items, POs, receipts) into the database.
# BC_MODE in backend\.env decides the source: "fake" (built-in test data) or "sandbox".
#   scripts\sync_bc.ps1          only what changed since the last sync
#   scripts\sync_bc.ps1 -Full    everything (also closes orders that BC no longer lists)

param([switch]$Full)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Push-Location (Join-Path $Root "backend")
try {
    if ($Full) {
        uv run python -m app.cli sync --full
    } else {
        uv run python -m app.cli sync
    }
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
