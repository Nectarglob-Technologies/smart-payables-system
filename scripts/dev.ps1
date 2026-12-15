# Starts everything for local development, each in its own PowerShell window:
# the API (http://localhost:8000), the worker, and the web app (http://localhost:5173).
#   scripts\dev.ps1
# Close a window (or Ctrl+C in it) to stop that part.

$ErrorActionPreference = "Stop"
$Here = $PSScriptRoot

foreach ($script in @("run_api.ps1", "run_worker.ps1", "run_web.ps1")) {
    $path = Join-Path $Here $script
    Start-Process powershell -ArgumentList @("-NoExit", "-ExecutionPolicy", "Bypass", "-File", "`"$path`"")
    Start-Sleep -Seconds 1
}

Write-Host "Started API, worker and web app in three windows." -ForegroundColor Green

# B0: with a webhook address in backend\.env, also start the listener (port 8001).
$EnvFile = Join-Path (Split-Path -Parent $Here) "backend\.env"
$hook = ""
$found = Select-String -Path $EnvFile -Pattern '^\s*BC_WEBHOOK_URL\s*=\s*(\S+)' -ErrorAction SilentlyContinue
if ($found) { $hook = $found.Matches[0].Groups[1].Value }
if ($hook) {
    $path = Join-Path $Here "run_webhook.ps1"
    Start-Process powershell -ArgumentList @("-NoExit", "-ExecutionPolicy", "Bypass", "-File", "`"$path`"")
    Write-Host "Started the BC webhook listener (port 8001) for $hook" -ForegroundColor Green
    Write-Host "Make sure the tunnel runs: cloudflared tunnel --url http://localhost:8001 (or your named tunnel)"
}
Write-Host "Open http://localhost:5173  (API docs: http://localhost:8000/docs)"
