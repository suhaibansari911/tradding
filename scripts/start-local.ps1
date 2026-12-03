param([switch]$BackendOnly, [switch]$FrontendOnly, [switch]$EnableDemoExecution, [switch]$ConnectDesktopMT5)

$ErrorActionPreference = 'Stop'
$goldRoot = Split-Path -Parent $PSScriptRoot
$goldEnv = Join-Path $goldRoot '.env.local'
$goldData = Join-Path $goldRoot 'data'
$goldPython = Join-Path $goldRoot '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $goldPython)) { throw "Create the project's .venv and install backend requirements first." }
if (-not (Test-Path -LiteralPath $goldEnv)) {
    $goldBridge = [Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(32)).ToLowerInvariant()
    $goldOperator = [Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(32)).ToLowerInvariant()
    @("GOLD_BRIDGE_KEY=$goldBridge", "GOLD_OPERATOR_TOKEN=$goldOperator") |
        Set-Content -LiteralPath $goldEnv -Encoding ascii
}
foreach ($goldLine in Get-Content -LiteralPath $goldEnv) {
    if ($goldLine -match '^(GOLD_BRIDGE_KEY|GOLD_OPERATOR_TOKEN)=([0-9a-f]{64})$') {
        [Environment]::SetEnvironmentVariable($Matches[1], $Matches[2], 'Process')
    }
}
if (-not $env:GOLD_BRIDGE_KEY -or -not $env:GOLD_OPERATOR_TOKEN) { throw 'The local credential file is invalid.' }
[void](New-Item -ItemType Directory -Path $goldData -Force)
$env:GOLD_ENABLE_DEMO_EXECUTION = if ($EnableDemoExecution) { 'true' } else { 'false' }
$env:GOLD_ENABLE_LOCAL_TEMP_AUTH = 'true'
$env:GOLD_SQLITE_PATH = Join-Path $goldData 'gold.sqlite3'
$env:GOLD_BACKEND_ORIGIN = 'http://127.0.0.1:8870'
if (-not $FrontendOnly) {
    $goldApiOptions = @{
        FilePath = $goldPython; WorkingDirectory = $goldRoot; WindowStyle = 'Hidden'; PassThru = $true
        ArgumentList = @('-B','-m','uvicorn','backend.app.main:app','--host','127.0.0.1','--port','8870','--no-access-log')
        RedirectStandardOutput = Join-Path $goldData 'backend.log'
        RedirectStandardError = Join-Path $goldData 'backend-error.log'
    }
    $goldBackend = Start-Process @goldApiOptions
    $goldOK = $false
    for ($goldTry = 0; $goldTry -lt 30; $goldTry++) {
        if ($goldBackend.HasExited) { throw "Backend exited. See $goldData/backend-error.log." }
        $goldStatus = curl.exe --noproxy '*' --max-time 2 -s -o NUL -w '%{http_code}' http://127.0.0.1:8870/health
        if ($goldStatus -eq '200') { $goldOK = $true; break }
        Start-Sleep -Milliseconds 300
    }
    if (-not $goldOK) { throw 'Backend startup timed out.' }
    "FastAPI listening on http://127.0.0.1:8870 (PID $($goldBackend.Id))."
}
if ($ConnectDesktopMT5) {
    & (Join-Path $PSScriptRoot 'connect-demo-relay.ps1')
    $goldWatch = Join-Path $PSScriptRoot 'supervise-mt5.ps1'
    $null = Start-Process -FilePath (Get-Command pwsh).Source -WindowStyle Hidden -ArgumentList (
        '-NoProfile -File "{0}"' -f $goldWatch
    )
}
if ($BackendOnly) { exit }
$goldFrontend = Join-Path $goldRoot 'frontend'
$goldNext = Join-Path $goldFrontend 'node_modules/next/dist/bin/next'
if (-not (Test-Path -LiteralPath $goldNext)) { throw 'Install frontend dependencies before starting the dashboard.' }
$goldCommand = if (Test-Path -LiteralPath (Join-Path $goldFrontend '.next/BUILD_ID')) { 'start' } else { 'dev' }
$goldWebOptions = @{
    FilePath = (Get-Command node -CommandType Application | Select-Object -First 1).Source
    WorkingDirectory = $goldFrontend; WindowStyle = 'Hidden'; PassThru = $true
    ArgumentList = ('"{0}" {1} --hostname 127.0.0.1 --port 3030' -f $goldNext, $goldCommand)
    RedirectStandardOutput = Join-Path $goldData 'frontend.log'
    RedirectStandardError = Join-Path $goldData 'frontend-error.log'
}
$goldWeb = Start-Process @goldWebOptions
"Dashboard starting at http://127.0.0.1:3030 (PID $($goldWeb.Id))."
"Read GOLD_OPERATOR_TOKEN directly from $goldEnv. Keep this value local."
