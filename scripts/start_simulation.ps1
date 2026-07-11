param(
    [string]$HostAddress = "127.0.0.1"
)

$root = Split-Path -Parent $PSScriptRoot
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
}

$processes = @()
function Start-SimProcess {
    param([string]$Name, [string[]]$Arguments)
    $stdout = Join-Path $logs "$Name.out.log"
    $stderr = Join-Path $logs "$Name.err.log"
    $process = Start-Process -FilePath "python" -ArgumentList $Arguments -WorkingDirectory $root -WindowStyle Hidden -RedirectStandardOutput $stdout -RedirectStandardError $stderr -PassThru
    $script:processes += [PSCustomObject]@{ name = $Name; pid = $process.Id; stdout = $stdout; stderr = $stderr }
}

$sources = @(
    @{ name = "shopee"; port = 8101 },
    @{ name = "tiktokshop"; port = 8102 },
    @{ name = "guardian_ecom"; port = 8103 },
    @{ name = "chat"; port = 8104 },
    @{ name = "competitor"; port = 8105 },
    @{ name = "threads"; port = 8106 }
)

foreach ($source in $sources) {
    Start-SimProcess -Name "server-$($source.name)" -Arguments @("-m", "uvicorn", "simulation.servers.$($source.name):app", "--host", $HostAddress, "--port", "$($source.port)")
}

$ready = $true
foreach ($source in $sources) {
    $sourceReady = $false
    for ($attempt = 0; $attempt -lt 30; $attempt++) {
        try {
            Invoke-RestMethod -Uri "http://127.0.0.1:$($source.port)/health" -TimeoutSec 1 | Out-Null
            $sourceReady = $true
            break
        }
        catch { Start-Sleep -Milliseconds 250 }
    }
    if (-not $sourceReady) {
        Write-Warning "$($source.name) did not become ready on port $($source.port)."
        $ready = $false
    }
}

if (-not $ready) {
    $processes | ConvertTo-Json | Set-Content -LiteralPath $pidFile -Encoding UTF8
    Write-Error "One or more platform servers failed. Inspect data\simulation\logs and run stop_simulation.ps1."
    exit 1
}

Start-SimProcess -Name "crawler" -Arguments @("-m", "simulation.crawler.service")
foreach ($source in $sources) {
    Start-SimProcess -Name "producer-$($source.name)" -Arguments @("-m", "simulation.producers.$($source.name)")
}
Start-SimProcess -Name "monitor" -Arguments @("-m", "uvicorn", "simulation.monitor.app:app", "--host", $HostAddress, "--port", "8090")

$processes | ConvertTo-Json | Set-Content -LiteralPath $pidFile -Encoding UTF8

for ($attempt = 0; $attempt -lt 30; $attempt++) {
    try {
        Invoke-RestMethod -Uri "http://127.0.0.1:8090/health" -TimeoutSec 1 | Out-Null
        Write-Output "Simulation Control Center: http://127.0.0.1:8090"
        Write-Output "Six platform APIs: ports 8101-8106"
        Write-Output "Runtime logs: $logs"
        Write-Output "Stop safely with: .\scripts\stop_simulation.ps1"
        exit 0
    }
    catch { Start-Sleep -Milliseconds 250 }
}

Write-Error "Monitor did not become ready. Inspect $logs\monitor.err.log"
exit 1
