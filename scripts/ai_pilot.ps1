# Reading accuracy on real invoices, Layout vs the invoice model (B1). Needs AZURE_DI_ENDPOINT
# and AZURE_DI_KEY in backend\.env (AI_PROVIDER may stay "fake"). See docs\ai_extraction.md.
#   scripts\ai_pilot.ps1 -Folder D:\pilot -Template     writes D:\pilot\expected.csv to fill in
#   scripts\ai_pilot.ps1 -Folder D:\pilot               reads every invoice with both models
#   scripts\ai_pilot.ps1 -Folder D:\pilot -Fresh        calls Azure again (costs pages)
#   scripts\ai_pilot.ps1 -Folder D:\pilot -Models prebuilt-layout

param(
    [Parameter(Mandatory = $true)][string]$Folder,
    [switch]$Template,
    [switch]$Fresh,
    [string]$Models = "prebuilt-layout,prebuilt-invoice"
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Full = (Resolve-Path $Folder).Path
$cmd = @("run", "python", "-m", "app.cli", "ai-pilot", $Full, "--models", $Models)
if ($Template) { $cmd += "--template" }
if ($Fresh) { $cmd += "--fresh" }
Push-Location (Join-Path $Root "backend")
try {
    uv @cmd
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
