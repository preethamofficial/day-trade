# Safe first check on Windows PowerShell: no network, no broker, paper only.
Set-Location (Split-Path -Parent $PSScriptRoot)
$py = $null
foreach ($cand in @("python", "python3")) {
    if (Get-Command $cand -ErrorAction SilentlyContinue) {
        & $cand --version *> $null
        if ($LASTEXITCODE -eq 0) { $py = $cand; break }
    }
}
if (-not $py) { Write-Host "No working Python found on PATH"; exit 1 }
Write-Host "Python: $(& $py --version)"
& $py -m pytest tests -q
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $py trader-groww/groww_cli.py status
if ($LASTEXITCODE -ne 0) { Write-Host "Groww token not set (expected); read-only check only." }
& $py trader-simulator/sim.py run --candles tests/fixtures/trader-simulator/india-sample.json --market india --starting-cash 10000
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Write-Host "No live order was placed."
