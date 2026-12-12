# Starts the backend API at http://localhost:8000 (reloads when you change code).
#   scripts\run_api.ps1        Stop with Ctrl+C.

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Push-Location (Join-Path $Root "backend")
try {
    uv run uvicorn app.main:app --reload --reload-dir app --port 8000
} finally {
    Pop-Location
}
