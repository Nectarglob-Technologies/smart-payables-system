# Checks code style and types.
#   scripts\lint.ps1        check only
#   scripts\lint.ps1 -Fix   fix what ruff can fix automatically

param([switch]$Fix)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Push-Location (Join-Path $Root "backend")
try {
    $failed = $false
    if ($Fix) {
        uv run ruff check --fix .
        uv run ruff format .
    } else {
        uv run ruff check .
        if ($LASTEXITCODE -ne 0) { $failed = $true }
        uv run ruff format --check .
        if ($LASTEXITCODE -ne 0) { $failed = $true }
    }
    uv run mypy app
    if ($LASTEXITCODE -ne 0) { $failed = $true }
    if ($failed) { exit 1 }
    Write-Host "Lint OK" -ForegroundColor Green
} finally {
    Pop-Location
}
