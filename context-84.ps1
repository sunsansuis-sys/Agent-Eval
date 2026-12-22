[CmdletBinding()]
param(
    [ValidateSet('plan','check','status','stop','start','resume')]
    [string]$Action = 'plan',
    [switch]$AllowPaid,
    [switch]$Background,
    [switch]$RetryErrors,
    [switch]$AcceptHeld
)
$ErrorActionPreference = 'Stop'
$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw 'Missing .venv Python.' }
$Action = $Action.ToLowerInvariant()
$paid = $Action -in @('start','resume')
if ($paid -and -not $AllowPaid) { throw 'Paid run not enabled. No job started.' }
if (($RetryErrors -or $AcceptHeld) -and $Action -ne 'resume') { throw 'Recovery switches require resume.' }
if (-not $paid -and ($AllowPaid -or $Background)) { throw 'Use these switches only with start or resume.' }
$module = if ($Action -eq 'resume') { 'scripts.context_runtime' } else { 'eval_platform.context_campaign' }
$arguments = @('-X','utf8','-u','-m',$module,$Action)
if ($paid) { $arguments += @('--confirm','CONTEXT84-2016-20CNY') }
if ($RetryErrors) { $arguments += '--retry-errors' }
if ($AcceptHeld) { $arguments += '--accept-held' }
if ($Background) {
    $logDir = Join-Path $PSScriptRoot '.run'
    New-Item -ItemType Directory -Force -Path $logDir | Out-Null
    $log = Join-Path $logDir ('context84-' + (Get-Date -Format 'yyyyMMdd-HHmmss-fff'))
    $process = Start-Process -FilePath $python -ArgumentList $arguments -WorkingDirectory $PSScriptRoot -WindowStyle Hidden -PassThru -RedirectStandardOutput "$log.out.log" -RedirectStandardError "$log.err.log"
    Write-Output "Process $($process.Id) | $log.out.log | $log.err.log"
    if ($process.WaitForExit(2500)) {
        if ($process.ExitCode -ne 0) { throw "Process exited. See $log.err.log" }
    }
} else {
    Push-Location -LiteralPath $PSScriptRoot
    try {
        & $python @arguments
        if ($LASTEXITCODE -ne 0) { throw "Campaign command failed ($LASTEXITCODE)." }
    } finally {
        Pop-Location
    }
}
