param([ValidateSet('serve','scheduler','init','sync','admin')][string]$Action='serve', [int]$Port=8766)
$ErrorActionPreference = 'Stop'
$env:PYTHONUTF8='1'
$env:PYTHONIOENCODING='utf-8'
Push-Location $PSScriptRoot
try {
    & (Join-Path $PSScriptRoot '.venv/Scripts/python.exe') -m eval_platform.manage $Action --port $Port
    $code=$LASTEXITCODE
} finally { Pop-Location }
exit $code
