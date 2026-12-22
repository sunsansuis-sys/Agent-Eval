<#
.SYNOPSIS
    一键启动评测平台全部服务:平台 Web 服务、后台调度器、本地控制台。
.DESCRIPTION
    三个服务以后台进程方式启动(无窗口),PID 与日志写入 .run\ 目录。
    重复运行会自动跳过已在运行的服务;停止请运行 stop-all.ps1(或双击 stop-all.cmd)。
.PARAMETER PlatformPort
    平台 Web 服务端口,默认 8766。
.PARAMETER UiPort
    本地控制台端口,默认读取 AGENT_EVAL_UI_PORT,否则 8765。
.EXAMPLE
    .\start-all.ps1
    .\start-all.ps1 -SkipScheduler          # 不启动调度器
#>
[CmdletBinding()]
param(
    [int]$PlatformPort = 8766,
    [int]$UiPort = 0,
    [switch]$SkipPlatform,
    [switch]$SkipScheduler,
    [switch]$SkipDashboard,
    [switch]$OpenBrowser
)

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    throw '缺少虚拟环境 .venv,请先按 DEPLOYMENT.md 安装依赖。'
}

# ---- 载入 .env(仅字面 KEY=value;已有环境变量优先) ----
$envPath = Join-Path $root '.env'
if (Test-Path -LiteralPath $envPath) {
    foreach ($line in Get-Content -LiteralPath $envPath -Encoding UTF8) {
        $entry = $line.Trim()
        if (-not $entry -or $entry.StartsWith('#')) { continue }
        if ($entry -notmatch '^([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$') {
            throw ".env 存在无法解析的行，请使用 KEY=value 格式。"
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

if (-not $UiPort) {
    $parsed = 0
    if ($env:AGENT_EVAL_UI_PORT -and [int]::TryParse($env:AGENT_EVAL_UI_PORT, [ref]$parsed) -and $parsed -ge 1 -and $parsed -le 65535) {
        $UiPort = $parsed
    } else {
        $UiPort = 8765
    }
}
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
$env:AGENT_EVAL_UI_PORT = [string]$UiPort

$runDir = Join-Path $root '.run'
New-Item -ItemType Directory -Force -Path $runDir | Out-Null

function Test-Port([int]$Port) {
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $task = $client.ConnectAsync('127.0.0.1', $Port)
        return ($task.Wait(500) -and -not $task.IsFaulted -and $client.Connected)
    } catch {
        return $false
    } finally {
        $client.Close()
    }
}

function Wait-ServicePage($Service, [int]$TimeoutSec, $Process = $null) {
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    while ((Get-Date) -lt $deadline) {
        if ($Process -and $Process.HasExited) { return $false }
        if (Test-Port $Service.Port) {
            try {
                $page = Invoke-WebRequest -Uri ($Service.Url + '/') -UseBasicParsing -TimeoutSec 4
                if ($page.StatusCode -eq 200 -and ($Service.Key -ne 'platform' -or
                    $page.Content -match 'id="root"')) { return $true }
            } catch { }
        }
        Start-Sleep -Milliseconds 400
    }
    return $false
}

function Get-MatchedProcess([string[]]$Patterns) {
    Get-CimInstance -ClassName Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $cl = $_.CommandLine; $cl -and (@($Patterns | Where-Object { $cl -like $_ }).Count -gt 0) }
}

function Show-LogTail([string]$Path, [int]$Lines) {
    if (Test-Path -LiteralPath $Path) {
        Get-Content -LiteralPath $Path -Tail $Lines -Encoding UTF8 | ForEach-Object { Write-Host "      $_" -ForegroundColor DarkGray }
    }
}

$services = @()
if (-not $SkipPlatform) {
    $services += @{
        Key = 'platform'; Label = '评测中台（Harness 实验室、上下文工程评测）'; Port = $PlatformPort
        Patterns = @('*eval_platform.manage*serve*')
        CmdArgs = @('-X', 'utf8', '-u', '-m', 'eval_platform.manage', 'serve', '--host', '127.0.0.1', '--port', [string]$PlatformPort)
        Url = "http://127.0.0.1:$PlatformPort"
    }
}
if (-not $SkipScheduler) {
    $services += @{
        Key = 'scheduler'; Label = '后台调度器'; Port = $null
        Patterns = @('*eval_platform.manage*scheduler*')
        CmdArgs = @('-X', 'utf8', '-u', '-m', 'eval_platform.manage', 'scheduler')
        Url = $null
    }
}
if (-not $SkipDashboard) {
    $services += @{
        Key = 'dashboard'; Label = '单任务控制台（旧版）'; Port = $UiPort
        Patterns = @('*dashboard*launch.py*')
        # PS 5.1 的 Start-Process 不会给含空格的路径自动加引号,这里手动包一层
        CmdArgs = @('-X', 'utf8', '-u', ('"{0}"' -f (Join-Path $root 'dashboard\launch.py')))
        Url = "http://127.0.0.1:$UiPort"
    }
}

Write-Host '== 评测平台 · 一键启动 ==' -ForegroundColor Cyan
$failed = @()
$ready = @{}
if (-not $SkipPlatform -or -not $SkipScheduler) {
    & $python -X utf8 -u (Join-Path $root 'scripts\check_platform_db.py')
    if ($LASTEXITCODE -ne 0) {
        Write-Host "数据库不可用，中台 $PlatformPort 和调度器未启动。旧版控制台 $UiPort 不包含实验室。" -ForegroundColor Red
        $failed += '平台数据库'
        $services = @($services | Where-Object { $_.Key -eq 'dashboard' })
    }
}
foreach ($svc in $services) {
    $pidFile = Join-Path $runDir ($svc.Key + '.pid')
    $outFile = Join-Path $runDir ($svc.Key + '.out.log')
    $errFile = Join-Path $runDir ($svc.Key + '.err.log')

    if ($svc.Key -eq 'platform' -and -not (Test-Path -LiteralPath (Join-Path $root 'platform\frontend\dist\index.html'))) {
        Write-Host '前端资源缺失，请运行 npm --prefix platform/frontend run build。' -ForegroundColor Red
        $failed += $svc.Label
        continue
    }
    $running = @(Get-MatchedProcess $svc.Patterns)
    if ($svc.Key -eq 'platform') {
        $running = @($running | Where-Object {
            $_.CommandLine -match "(?:^|\s)--port(?:\s+|=)$PlatformPort(?:\s|$)"
        })
    }
    if ($running.Count -gt 0) {
        if ($svc.Port -and -not (Wait-ServicePage $svc 12)) {
            Write-Host ("[{0}] 进程存在但首页无法访问，请检查 {1}" -f $svc.Label, $errFile) -ForegroundColor Red
            $failed += $svc.Label
            continue
        }
        $ready[$svc.Key] = $true
        Write-Host ("[{0}] 已在运行(PID {1}),跳过。" -f $svc.Label, (($running | ForEach-Object { $_.ProcessId }) -join ', ')) -ForegroundColor Yellow
        $running[0].ProcessId | Set-Content -LiteralPath $pidFile -Encoding ASCII
        continue
    }
    if ($svc.Port -and (Test-Port $svc.Port)) {
        Write-Host ("[{0}] 端口 {1} 被其他进程占用,未能启动。" -f $svc.Label, $svc.Port) -ForegroundColor Red
        $failed += $svc.Label
        continue
    }

    Write-Host ("[{0}] 启动中 ..." -f $svc.Label)
    $proc = Start-Process -FilePath $python -ArgumentList $svc.CmdArgs -WorkingDirectory $root `
        -WindowStyle Hidden -RedirectStandardOutput $outFile -RedirectStandardError $errFile -PassThru
    $proc.Id | Set-Content -LiteralPath $pidFile -Encoding ASCII

    $ok = $false
    if ($svc.Port) {
        $ok = Wait-ServicePage $svc 45 $proc
    } else {
        Start-Sleep -Seconds 3
        $ok = -not $proc.HasExited
    }
    if ($ok) {
        $ready[$svc.Key] = $true
        Write-Host ("    → 成功(PID {0})" -f $proc.Id) -ForegroundColor Green
    } else {
        Write-Host '    → 失败,日志末尾如下:' -ForegroundColor Red
        Show-LogTail $errFile 12
        $failed += $svc.Label
    }
}

Write-Host ''
Write-Host '== 地址与日志 ==' -ForegroundColor Cyan
foreach ($svc in $services) {
    if (-not $ready[$svc.Key]) { continue }
    if ($svc.Url) { Write-Host ("  {0} : {1}" -f $svc.Label, $svc.Url) }
    else { Write-Host ("  {0} : 后台运行,无界面" -f $svc.Label) }
}
Write-Host ("  日志目录 : {0}" -f $runDir)
Write-Host '  停止服务 : .\stop-all.ps1(或双击 stop-all.cmd)'

if ($ready['platform']) {
    Write-Host "  上下文工程评测 : http://127.0.0.1:$PlatformPort/#context"
}
if ($OpenBrowser -and $ready['platform']) {
    try { Start-Process "http://127.0.0.1:$PlatformPort/#lab" }
    catch { Write-Host '无法自动打开浏览器，请点击上方平台地址。' -ForegroundColor Yellow }
}
if ($failed.Count -gt 0) {
    Write-Host ''
    Write-Host ("以下服务未能启动:{0}" -f ($failed -join '、')) -ForegroundColor Red
    exit 1
}
exit 0
