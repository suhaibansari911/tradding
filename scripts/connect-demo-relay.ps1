param([switch]$ReloadRelay)

$ErrorActionPreference = 'Stop'
$goldRoot = Split-Path -Parent $PSScriptRoot
$goldTerminal = (Get-Item -LiteralPath 'C:/Program Files/MetaTrader 5 EXNESS/terminal64.exe').FullName
$goldMeta = Join-Path $env:APPDATA 'MetaQuotes/Terminal'
$goldData = Get-ChildItem -LiteralPath $goldMeta -Directory | Where-Object {
    $origin = Join-Path $_.FullName 'origin.txt'
    (Test-Path -LiteralPath $origin) -and
    ((Get-Content -LiteralPath $origin -Raw).Trim() -eq (Split-Path -Parent $goldTerminal))
} | Select-Object -First 1
if (-not $goldData) { throw 'Exness terminal data folder could not be identified.' }

$goldLine = Get-Content -LiteralPath (Join-Path $goldRoot '.env.local') | Where-Object {
    $_ -match '^GOLD_BRIDGE_KEY=[0-9a-f]{64}$'
} | Select-Object -First 1
if (-not $goldLine) { throw 'Local bridge key is missing.' }
$env:GOLD_BRIDGE_KEY = $goldLine.Substring('GOLD_BRIDGE_KEY='.Length)

$goldProcesses = @(Get-Process -Name terminal64 -ErrorAction SilentlyContinue | Where-Object Path -EQ $goldTerminal)
if ($goldProcesses.Count -ne 1 -or $goldProcesses[0].MainWindowHandle -eq 0) {
    throw 'Open the Exness MT5 desktop and sign in to the USD demo account.'
}
$goldLogs = @(Get-ChildItem -LiteralPath (Join-Path $goldData.FullName 'logs') -Filter '*.log' -File |
    Where-Object Name -Match '^[0-9]{8}[.]log$' | Sort-Object Name -Descending | Select-Object -First 2 |
    Sort-Object Name)
if (-not $goldLogs.Count) { throw 'MT5 session journal is unavailable.' }
$goldJournal = @($goldLogs | ForEach-Object { Get-Content -LiteralPath $_.FullName -Tail 500 })
$goldAuth = $goldJournal | Select-String "authorized on " | Select-Object -Last 1
if (-not $goldAuth -or $goldAuth.Line -notmatch 'authorized on Exness-MT5(Trial|Demo)') {
    throw 'The active Exness demo login could not be confirmed.'
}
$goldOtherExpert = $goldJournal[($goldAuth.LineNumber - 1)..($goldJournal.Count - 1)] |
    Select-String 'expert .*loaded successfully' | Where-Object { $_.Line -notmatch 'expert GoldAIBridge ' }
if ($goldOtherExpert) { throw 'An unrelated Expert Advisor appears in the current session.' }

function Get-GoldCompiledProgram([string]$Name) {
    $goldSource = Get-Item -LiteralPath (Join-Path $goldRoot "mt5-bridge/$Name.mq5")
    $goldBinary = [IO.Path]::ChangeExtension($goldSource.FullName, '.ex5')
    $goldOutput = Get-Item -LiteralPath $goldBinary -ErrorAction SilentlyContinue
    if (-not $goldOutput -or $goldOutput.LastWriteTimeUtc -lt $goldSource.LastWriteTimeUtc) {
        $goldEditor = Join-Path (Split-Path -Parent $goldTerminal) 'MetaEditor64.exe'
        $goldLogFolder = Join-Path $goldRoot 'data'
        [void](New-Item -ItemType Directory -Path $goldLogFolder -Force)
        $goldCompileLog = Join-Path $goldLogFolder "$Name-compile.log"
        $goldArgs = '/compile:"{0}" /log:"{1}"' -f $goldSource.FullName, $goldCompileLog
        $null = Start-Process -FilePath $goldEditor -ArgumentList $goldArgs -WindowStyle Hidden -Wait -PassThru
        $goldOutput = Get-Item -LiteralPath $goldBinary -ErrorAction SilentlyContinue
        if (-not $goldOutput -or $goldOutput.LastWriteTimeUtc -lt $goldSource.LastWriteTimeUtc) {
            throw "MetaEditor could not compile $Name. See $goldCompileLog."
        }
    }
    return $goldBinary
}
$goldBridge = Get-GoldCompiledProgram 'GoldAIBridge'
$goldNews = Get-GoldCompiledProgram 'GoldAINews'
$goldCommon = Join-Path $goldMeta 'Common/Files'
$goldPresets = Join-Path $goldData.FullName 'MQL5/Presets'
[void](New-Item -ItemType Directory -Path $goldCommon -Force)
[void](New-Item -ItemType Directory -Path $goldPresets -Force)
Set-Content -LiteralPath (Join-Path $goldCommon 'GoldAI-local.key') -Value $env:GOLD_BRIDGE_KEY -Encoding ascii
@'
EnableDemoCommands=true
LocalFileTransport=true
PollEverySeconds=2
'@ | Set-Content -LiteralPath (Join-Path $goldPresets 'GoldAILocal.set') -Encoding ascii
$goldStartup = Join-Path $PSScriptRoot 'mt5-demo-start.ini'
$goldLaunch = [Threading.Mutex]::new($false, 'Local\GoldAITrader.MT5.Launch')
try { $goldLocked = $goldLaunch.WaitOne(5000) }
catch [Threading.AbandonedMutexException] { $goldLocked = $true }
if (-not $goldLocked) { throw 'Another process is starting the terminal.' }
$goldRunning = $goldProcesses[0]
try {
    if (-not $goldRunning.CloseMainWindow() -or -not $goldRunning.WaitForExit(8000)) {
        throw 'Exness MT5 did not close normally.'
    }
    Copy-Item -LiteralPath $goldBridge -Destination (Join-Path $goldData.FullName 'MQL5/Experts/GoldAIBridge.ex5')
    Copy-Item -LiteralPath $goldNews -Destination (Join-Path $goldData.FullName 'MQL5/Scripts/GoldAINews.ex5')
    $goldProbe = Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
        Where-Object { $_.CommandLine -match 'backend[.]app[.]windows_probe.*--watch' } |
        Sort-Object ProcessId -Descending
    foreach ($goldItem in $goldProbe) {
        $goldOldProcess = Get-Process -Id ([int]$goldItem.ProcessId) -ErrorAction SilentlyContinue
        if ($goldOldProcess -and -not $goldOldProcess.HasExited) {
            try { $goldOldProcess.Kill() } catch { if (-not $goldOldProcess.HasExited) { throw } }
        }
    }
    $goldRelayOptions = @{
        FilePath = Join-Path $goldRoot '.venv/Scripts/python.exe'
        WorkingDirectory = $goldRoot; WindowStyle = 'Hidden'; PassThru = $true
        ArgumentList = @('-B','-m','backend.app.local_relay')
        RedirectStandardOutput = Join-Path $goldRoot 'data/relay.log'
        RedirectStandardError = Join-Path $goldRoot 'data/relay-error.log'
    }
    $goldRelays = @(Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
        Where-Object { $_.CommandLine -match 'backend[.]app[.]local_relay' })
    if ($ReloadRelay) {
        foreach ($goldExisting in $goldRelays) {
            Stop-Process -Id ([int]$goldExisting.ProcessId) -ErrorAction SilentlyContinue
        }
        $goldRelays = @()
    }
    if ($goldRelays.Count) {
        "Existing local MT5 relay PID $($goldRelays[0].ProcessId)."
    } else {
        $goldRelay = Start-Process @goldRelayOptions
        "Local MT5 relay PID $($goldRelay.Id)."
    }
} finally {
    try {
        if ($goldRunning.HasExited) {
            $goldStarted = Start-Process -FilePath $goldTerminal -ArgumentList ('/config:"{0}"' -f $goldStartup) -PassThru
            "Exness MT5 launched with the demo-only local bridge (PID $($goldStarted.Id))."
        }
    } finally {
        $goldLaunch.ReleaseMutex()
        $goldLaunch.Dispose()
    }
}
