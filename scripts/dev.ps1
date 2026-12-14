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
Write-Host "Open http://localhost:5173  (API docs: http://localhost:8000/docs)"
