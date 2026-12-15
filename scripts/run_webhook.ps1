# Starts the BC webhook listener at http://localhost:8001 (B0). Only this port goes through
# the Cloudflare tunnel; the main API (8000) stays private.
#   scripts\run_webhook.ps1
# In another window:  cloudflared tunnel --url http://localhost:8001

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Push-Location (Join-Path $Root "backend")
try {
    uv run uvicorn app.webhook_app:app --port 8001
} finally {
    Pop-Location
}
