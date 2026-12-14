# Starts the background worker: runs queued jobs (BC sync, later invoice extraction...).
# Keep it running next to the API. Stop with Ctrl+C (the current job finishes first).
#   scripts\run_worker.ps1
# After changing backend code, stop and start it again (it doesn't reload by itself).

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Push-Location (Join-Path $Root "backend")
try {
    uv run python -m app.cli worker
} finally {
    Pop-Location
}
