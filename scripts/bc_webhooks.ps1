# BC change notifications (webhooks, B0). Needs BC_MODE=sandbox.
#   scripts\bc_webhooks.ps1            what BC has registered for this company
#   scripts\bc_webhooks.ps1 ensure     create / renew / move to the current BC_WEBHOOK_URL
#   scripts\bc_webhooks.ps1 remove     stop webhooks (the regular sync keeps running)
# The worker also runs "ensure" every 6 hours by itself.

param([ValidateSet("status", "ensure", "remove")][string]$Action = "status")

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Push-Location (Join-Path $Root "backend")
try {
    uv run python -m app.cli bc-webhooks $Action
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
