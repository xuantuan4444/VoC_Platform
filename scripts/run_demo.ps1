param(
    [switch]$SkipDemoLoad
)

$root = Split-Path -Parent $PSScriptRoot
$dashboard = Join-Path $root "dashboard"

$api = Start-Process -FilePath "python" -ArgumentList @("-m", "uvicorn", "api.ingest:app", "--host", "0.0.0.0", "--port", "8000") -WorkingDirectory $root -WindowStyle Hidden -PassThru
$nodeCommand = (Get-Command "node.exe" -ErrorAction Stop).Source
$viteEntry = Join-Path $dashboard "node_modules\vite\bin\vite.js"
if (-not (Test-Path -LiteralPath $viteEntry)) {
    Write-Error "Dashboard dependencies are missing. Run 'npm install' in dashboard/ first."
    Stop-Process -Id $api.Id -Force -ErrorAction SilentlyContinue
    exit 1
}
$ui = Start-Process -FilePath $nodeCommand -ArgumentList @($viteEntry, "--host", "0.0.0.0") -WorkingDirectory $dashboard -WindowStyle Hidden -PassThru

$ready = $false
for ($attempt = 0; $attempt -lt 20; $attempt++) {
    try {
        Invoke-RestMethod -Uri "http://127.0.0.1:8000/health" | Out-Null
        $ready = $true
        break
    }
    catch {
        Start-Sleep -Milliseconds 500
    }
}

if (-not $ready) {
    Write-Error "API did not become ready. Stop process IDs $($api.Id) and $($ui.Id), then inspect the server manually."
    exit 1
}

if (-not $SkipDemoLoad) {
    Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/v1/demo/load" | Out-Null
}

Write-Output "VoC demo is ready: http://127.0.0.1:5173"
Write-Output "API docs: http://127.0.0.1:8000/docs"
Write-Output "API PID: $($api.Id); Dashboard PID: $($ui.Id)"
