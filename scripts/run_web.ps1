# Starts the web app at http://localhost:5173 (start scripts\run_api.ps1 in another window first).
#   scripts\run_web.ps1        Stop with Ctrl+C.

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Push-Location (Join-Path $Root "frontend")
try {
    npm run dev
} finally {
    Pop-Location
}
