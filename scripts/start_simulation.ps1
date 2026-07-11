param(
    [string]$HostAddress = "127.0.0.1"
)

$root = Split-Path -Parent $PSScriptRoot
$workspaceRoot = Split-Path -Parent $root
$pythonCandidates = @(
    (Join-Path $root "venv\Scripts\python.exe"),
    (Join-Path $workspaceRoot "venv\Scripts\python.exe")
)
$python = $pythonCandidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
if (-not $python) {
    Write-Error "Python venv not found. Tried: $($pythonCandidates -join ', '). Please create venv first."
    exit 1
}

# Keep this script data-simulation only. Run PipelineBridge separately to analyze landing.db.
$env:VOC_BRIDGE_ENABLED = "false"

$runtime = Join-Path $root "data\simulation"
$logs = Join-Path $runtime "logs"
$pidFile = Join-Path $runtime "processes.json"
New-Item -ItemType Directory -Force -Path $logs | Out-Null

if (Test-Path -LiteralPath $pidFile) {
    $previous = Get-Content -Raw -LiteralPath $pidFile | ConvertFrom-Json
    $stillRunning = @($previous | Where-Object { Get-Process -Id $_.pid -ErrorAction SilentlyContinue })
    if ($stillRunning.Count -gt 0) {
        Write-Error "Simulation processes are already running. Use scripts\stop_simulation.ps1 first."
        exit 1
    }
    Remove-Item -LiteralPath $pidFile -Force -ErrorAction SilentlyContinue
}

$processes = @()
function Start-SimProcess {
    param([string]$Name, [string[]]$Arguments)
    $stdout = Join-Path $logs "$Name.out.log"
    $stderr = Join-Path $logs "$Name.err.log"
    $process = Start-Process -FilePath $python -ArgumentList $Arguments -WorkingDirectory $root -WindowStyle Hidden -RedirectStandardOutput $stdout -RedirectStandardError $stderr -PassThru
    $script:processes += [PSCustomObject]@{ name = $Name; pid = $process.Id; stdout = $stdout; stderr = $stderr }
    return $process
}

function Stop-StartedProcesses {
    foreach ($entry in $script:processes) {
        $process = Get-Process -Id $entry.pid -ErrorAction SilentlyContinue
        if ($process) {
            Stop-Process -Id $entry.pid -Force -ErrorAction SilentlyContinue
        }
    }
    Remove-Item -LiteralPath $pidFile -Force -ErrorAction SilentlyContinue
}

function Wait-HttpReady {
    param([int]$Port, [string]$Name)
    for ($attempt = 0; $attempt -lt 30; $attempt++) {
        try {
            Invoke-RestMethod -Uri "http://127.0.0.1:$Port/health" -TimeoutSec 1 | Out-Null
            return $true
        }
        catch { Start-Sleep -Milliseconds 250 }
    }
    Write-Warning "$Name did not become ready on port $Port."
    return $false
}

$sources = @(
    @{ name = "shopee"; port = 8101 },
    @{ name = "tiktokshop"; port = 8102 },
    @{ name = "guardian_ecom"; port = 8103 },
    @{ name = "chat"; port = 8104 },
    @{ name = "competitor"; port = 8105 },
    @{ name = "threads"; port = 8106 }
)

# Start platform servers one-by-one. They share simulation_state.db during init;
# serial startup avoids transient SQLite "database is locked" errors.
foreach ($source in $sources) {
    Start-SimProcess -Name "server-$($source.name)" -Arguments @("-m", "uvicorn", "simulation.servers.$($source.name):app", "--host", $HostAddress, "--port", "$($source.port)") | Out-Null
    if (-not (Wait-HttpReady -Port $source.port -Name $source.name)) {
        $processes | ConvertTo-Json | Set-Content -LiteralPath $pidFile -Encoding UTF8
        Stop-StartedProcesses
        Write-Error "Platform server '$($source.name)' failed. Inspect data\simulation\logs\server-$($source.name).err.log."
        exit 1
    }
}

Start-SimProcess -Name "crawler" -Arguments @("-m", "simulation.crawler.service") | Out-Null
foreach ($source in $sources) {
    Start-SimProcess -Name "producer-$($source.name)" -Arguments @("-m", "simulation.producers.$($source.name)") | Out-Null
}
Start-SimProcess -Name "monitor" -Arguments @("-m", "uvicorn", "simulation.monitor.app:app", "--host", $HostAddress, "--port", "8090") | Out-Null

$processes | ConvertTo-Json | Set-Content -LiteralPath $pidFile -Encoding UTF8

if (Wait-HttpReady -Port 8090 -Name "monitor") {
    Write-Output "Simulation Control Center: http://127.0.0.1:8090"
    Write-Output "Six platform APIs: ports 8101-8106"
    Write-Output "Runtime logs: $logs"
    Write-Output "Stop safely with: .\scripts\stop_simulation.ps1"
    exit 0
}

Stop-StartedProcesses
Write-Error "Monitor did not become ready. Inspect $logs\monitor.err.log"
exit 1