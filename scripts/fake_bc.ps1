# Changes the fake Business Central data (BC_MODE=fake only), to test what happens when
# things change in BC. Saved in backend\storage\fake_bc_changes.json (reset_local deletes it).
#   scripts\fake_bc.ps1 receive PO-1004 40              stores received 40 on PO-1004 line 10000
#   scripts\fake_bc.ps1 receive PO-1005 1 -Line 20000   another line of the PO
#   scripts\fake_bc.ps1 fail-next-posting               the next posting to BC fails
#   scripts\fake_bc.ps1 fail-next-posting 4             the next 4 fail (= all retries: posting-failed exception)
#   scripts\fake_bc.ps1 pay SPI/2291                     finance pays a posted invoice in full
#   scripts\fake_bc.ps1 pay SPI/2291 5000                part payment
# After "receive", run scripts\sync_bc.ps1: invoices waiting for those goods are matched again.
# After "pay", run scripts\sync_bc.ps1: the payment shows on the invoice and the MSME tab.

param(
    [Parameter(Mandatory = $true, Position = 0)][ValidateSet("receive", "fail-next-posting", "pay")][string]$Action,
    [Parameter(Position = 1)][string]$Order,
    [Parameter(Position = 2)][string]$Qty,
    [int]$Line = 10000
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Push-Location (Join-Path $Root "backend")
try {
    if ($Action -eq "fail-next-posting") {
        $Count = if ($Order) { $Order } else { "1" }
        uv run python -m app.cli fake-bc fail-next-posting $Count
    } elseif ($Action -eq "pay") {
        if (-not $Order) { Write-Host "Usage: scripts\fake_bc.ps1 pay SPI/2291 [amount]" -ForegroundColor Red; exit 1 }
        if ($Qty) { uv run python -m app.cli fake-bc pay $Order $Qty } else { uv run python -m app.cli fake-bc pay $Order }
    } else {
        if (-not $Order -or -not $Qty) { Write-Host "Usage: scripts\fake_bc.ps1 receive PO-1004 40" -ForegroundColor Red; exit 1 }
        uv run python -m app.cli fake-bc receive $Order $Qty --line $Line
    }
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
