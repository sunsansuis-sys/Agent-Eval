$ErrorActionPreference = 'Stop'
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
$pythonPath = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $pythonPath)) { throw 'Missing .venv; see DEPLOYMENT.md.' }
& $pythonPath -X utf8 -u (Join-Path $PSScriptRoot 'dashboard\launch.py')
exit $LASTEXITCODE
