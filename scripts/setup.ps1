# Sets up the project on this machine. Safe to run again (after every update).
#   scripts\setup.ps1
# 1. checks uv, 2. "uv sync --extra zen" in backend\ (creates backend\.venv and backend\uv.lock;
#    falls back to plain "uv sync" if the GoRules ZEN engine can't install: rules then use the
#    built-in evaluator, same answers),
# 3. creates backend\.env from .env.example if missing, 4. "npm install" in frontend\.

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Backend = Join-Path $Root "backend"
$Frontend = Join-Path $Root "frontend"

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host "uv is not installed. Run: winget install astral-sh.uv  then open a new PowerShell window." -ForegroundColor Red
    exit 1
}

Write-Host "== Backend: uv sync" -ForegroundColor Cyan
Push-Location $Backend
try {
    uv sync --extra zen
    if ($LASTEXITCODE -ne 0) {
        Write-Host "GoRules ZEN engine didn't install: continuing without it (built-in rule evaluator)." -ForegroundColor Yellow
        uv sync
        if ($LASTEXITCODE -ne 0) { Write-Host "uv sync failed." -ForegroundColor Red; exit $LASTEXITCODE }
    }
} finally {
    Pop-Location
}

$envFile = Join-Path $Backend ".env"
$needsEdit = $false
if (-not (Test-Path $envFile)) {
    Copy-Item (Join-Path $Backend ".env.example") $envFile
    $needsEdit = $true
    Write-Host "Created backend\.env from .env.example" -ForegroundColor Yellow
}

if (Get-Command npm -ErrorAction SilentlyContinue) {
    Write-Host "== Frontend: npm install" -ForegroundColor Cyan
    Push-Location $Frontend
    try {
        npm install
        if ($LASTEXITCODE -ne 0) { Write-Host "npm install failed." -ForegroundColor Red; exit $LASTEXITCODE }
    } finally {
        Pop-Location
    }
} else {
    Write-Host "Node.js not found: skipped the frontend. Install with: winget install OpenJS.NodeJS.LTS" -ForegroundColor Yellow
}

Write-Host ""
Write-Host "Setup complete." -ForegroundColor Green
if ($needsEdit) {
    Write-Host "Next: notepad backend\.env   (set DB_APP_PASSWORD and DB_OWNER_PASSWORD)" -ForegroundColor Yellow
} else {
    Write-Host "Next: scripts\migrate.ps1, then scripts\test.ps1"
}
