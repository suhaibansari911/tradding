$ErrorActionPreference = 'Stop'
$goldRoot = Split-Path -Parent $PSScriptRoot
$goldData = Join-Path $goldRoot 'data'
$goldStatus = Join-Path $goldData 'mt5-recovery.json'
$goldPause = Join-Path $goldData 'mt5-recovery.paused'
$goldProgram = (Get-Item -LiteralPath 'C:/Program Files/MetaTrader 5 EXNESS/terminal64.exe').FullName
$goldConfig = Join-Path $PSScriptRoot 'mt5-demo-start.ini'
$goldInstance = [Threading.Mutex]::new($false, 'Local\GoldAITrader.MT5.Supervisor')
$goldLaunch = [Threading.Mutex]::new($false, 'Local\GoldAITrader.MT5.Launch')
[void](New-Item -ItemType Directory -Path $goldData -Force)

function Lock-GoldMutex([Threading.Mutex]$Lock, [int]$Timeout) {
    try { return $Lock.WaitOne($Timeout) }
    catch [Threading.AbandonedMutexException] { return $true }
}

function Publish-GoldStatus([string]$State, [int]$Restarts) {
    $goldJson = [ordered]@{
        state = $State
        updated = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
        restart_count = $Restarts
    } | ConvertTo-Json -Compress
    $goldTemp = $goldStatus + '.next'
    [IO.File]::WriteAllText($goldTemp, $goldJson)
    [IO.File]::Move($goldTemp, $goldStatus, $true)
}

if (-not (Lock-GoldMutex $goldInstance 0)) { exit }
try {
    $goldStarts = 0
    $goldNextAttempt = [DateTime]::MinValue
    while ($true) {
        $goldState = 'watching'
        try {
            if (Test-Path -LiteralPath $goldPause) {
                $goldState = 'paused'
            } elseif (Lock-GoldMutex $goldLaunch 0) {
                try {
                    $goldPresent = Get-Process -Name terminal64 -ErrorAction SilentlyContinue |
                        Where-Object Path -EQ $goldProgram | Select-Object -First 1
                    if (-not $goldPresent) {
                        $goldState = 'starting'
                        if ([DateTime]::UtcNow -ge $goldNextAttempt) {
                            $goldNextAttempt = [DateTime]::UtcNow.AddSeconds(12)
                            $goldOptions = @{
                                FilePath = $goldProgram
                                WorkingDirectory = Split-Path -Parent $goldProgram
                                ArgumentList = ('/config:"{0}"' -f $goldConfig)
                                WindowStyle = 'Hidden'; PassThru = $true
                            }
                            $goldNew = Start-Process @goldOptions
                            $goldStarts++
                            "[$([DateTimeOffset]::Now)] Broker terminal relaunched, PID $($goldNew.Id)."
                        }
                    }
                } finally { $goldLaunch.ReleaseMutex() }
            } else {
                $goldState = 'maintenance'
            }
            Publish-GoldStatus $goldState $goldStarts
        } catch {
            "[$([DateTimeOffset]::Now)] MT5 reconnect retry: $($_.Exception.GetType().Name)"
        }
        Start-Sleep -Seconds 2
    }
} finally {
    $goldInstance.ReleaseMutex()
    $goldInstance.Dispose()
    $goldLaunch.Dispose()
}
