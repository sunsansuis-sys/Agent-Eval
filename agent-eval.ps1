$ErrorActionPreference = 'Stop'
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
# Load literal KEY=value entries; never execute .env contents.
$envPath = Join-Path $PSScriptRoot '.env'
if (Test-Path -LiteralPath $envPath) {
    foreach ($line in Get-Content -LiteralPath $envPath -Encoding UTF8) {
        $entry = $line.Trim()
        if (-not $entry -or $entry.StartsWith('#')) { continue }
        if ($entry -notmatch '^([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$') {
            throw 'Invalid .env entry; use KEY=value.'
        }
        $key = $Matches[1]
        $value = $Matches[2].Trim()
        if ($value.Length -ge 2 -and (($value.StartsWith('"') -and $value.EndsWith('"')) -or ($value.StartsWith("'") -and $value.EndsWith("'")))) {
            $value = $value.Substring(1, $value.Length - 2)
        }
        if (-not [Environment]::GetEnvironmentVariable($key, 'Process')) {
            [Environment]::SetEnvironmentVariable($key, $value, 'Process')
        }
    }
}
$cliArgs = @($args)
# Keep this project's services away from common 91xx development ports.
# An explicit CLI offset always takes precedence.
if ($cliArgs.Count -gt 0 -and $cliArgs[0] -in @('run', 'batch')) {
    $offsetFlag = if ($cliArgs[0] -eq 'batch') { '--port-base-offset' } else { '--port-offset' }
    if (-not ($cliArgs | Where-Object { $_ -eq $offsetFlag -or $_ -like "$offsetFlag=*" })) {
        $serviceOffset = 20000
        if ($env:AGENT_EVAL_PORT_OFFSET) {
            if (-not [int]::TryParse($env:AGENT_EVAL_PORT_OFFSET, [ref]$serviceOffset) -or $serviceOffset -lt 0 -or $serviceOffset -gt 50000) {
                throw 'AGENT_EVAL_PORT_OFFSET must be an integer between 0 and 50000.'
            }
        }
        $cliArgs += @($offsetFlag, "$serviceOffset")
    }
}
if ($cliArgs.Count -gt 0 -and $cliArgs[0] -in @('run', 'batch', 'grade') -and -not ($cliArgs | Where-Object { $_ -eq '--config' -or $_ -like '--config=*' })) {
    $cliArgs += @('--config', 'config_official.yaml')
}
$pythonPath = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $pythonPath)) {
    throw 'Virtual environment missing: .venv'
}
Push-Location (Join-Path $PSScriptRoot 'agent_eval')
try {
    & $pythonPath -m agent_eval.cli @cliArgs
    $resultCode = $LASTEXITCODE
} finally {
    Pop-Location
}
exit $resultCode
