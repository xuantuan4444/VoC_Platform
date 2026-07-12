$root = Split-Path -Parent $PSScriptRoot
$runtime = Join-Path $root "data\simulation"

Write-Output "Stopping simulation processes if any..."
& (Join-Path $PSScriptRoot "stop_simulation.ps1") | Out-Null

$paths = @(
    (Join-Path $root "data\voc_demo.db"),
    (Join-Path $root "data\voc_demo.db-wal"),
    (Join-Path $root "data\voc_demo.db-shm"),
    (Join-Path $runtime "landing.db"),
    (Join-Path $runtime "landing.db-wal"),
    (Join-Path $runtime "landing.db-shm"),
    (Join-Path $runtime "simulation_state.db"),
    (Join-Path $runtime "simulation_state.db-wal"),
    (Join-Path $runtime "simulation_state.db-shm"),
    (Join-Path $runtime "process_scheduler.json"),
    (Join-Path $runtime "process_progress.json"),
    (Join-Path $runtime "process_control.json"),
    (Join-Path $runtime "crawler_pause.json")
)

foreach ($path in $paths) {
    Remove-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue
}

$platformDir = Join-Path $runtime "platforms"
Remove-Item -LiteralPath $platformDir -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force -Path $platformDir | Out-Null

Write-Output "Simulation runtime reset complete, including platform API stores."
