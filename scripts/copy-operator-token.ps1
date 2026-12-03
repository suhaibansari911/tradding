$ErrorActionPreference = 'Stop'
$goldRoot = Split-Path -Parent $PSScriptRoot
$goldEnv = Join-Path $goldRoot '.env.local'
$goldLines = @(Get-Content -LiteralPath $goldEnv |
    Where-Object { $_ -match '^GOLD_OPERATOR_TOKEN=([0-9a-f]{64})$' } |
    ForEach-Object { $Matches[1] })
if ($goldLines.Count -ne 1) { throw "Exactly one 64-hex GOLD_OPERATOR_TOKEN line is required in $goldEnv." }
$goldLines[0] | Set-Clipboard
"Operator token copied to the clipboard ($($goldLines[0].Length) characters). Paste it into Local operator token and select Sign in."
