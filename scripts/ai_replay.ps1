# Reads the saved Azure answers of the latest invoices again with today's rules and shows
# what would read differently (B1). Free (no Azure call) and read-only.
#   scripts\ai_replay.ps1
#   scripts\ai_replay.ps1 -Limit 100

param([int]$Limit = 20)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Push-Location (Join-Path $Root "backend")
try {
    uv run python -m app.cli ai-replay --limit $Limit
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
