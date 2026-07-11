$root = Split-Path -Parent $PSScriptRoot
$pidFile = Join-Path $root "data\simulation\processes.json"
if (-not (Test-Path -LiteralPath $pidFile)) {
    Write-Output "No simulation PID file found."
    exit 0
}

$processes = @(Get-Content -Raw -LiteralPath $pidFile | ConvertFrom-Json)
foreach ($entry in $processes) {
    $process = Get-Process -Id $entry.pid -ErrorAction SilentlyContinue
    if ($process) {
        Stop-Process -Id $entry.pid -Force
        Write-Output "Stopped $($entry.name) (PID $($entry.pid))"
    }
}
Remove-Item -LiteralPath $pidFile -Force -ErrorAction SilentlyContinue
