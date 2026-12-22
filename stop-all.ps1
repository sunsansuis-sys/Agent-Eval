<#
.SYNOPSIS
    一键停止评测平台全部服务:平台 Web 服务、后台调度器、本地控制台,
    以及调度器/控制台拉起的相关子进程(含测评工作进程)。
.DESCRIPTION
    通过 .run\ 下的 PID 文件定位进程,并以命令行特征校验,防止 PID 复用误杀;
    PID 文件丢失时按命令行特征兜底扫描。日志文件保留在 .run\ 目录。
#>
[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$runDir = Join-Path $root '.run'

function Get-MatchedProcess([string[]]$Patterns) {
    Get-CimInstance -ClassName Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $cl = $_.CommandLine; $cl -and (@($Patterns | Where-Object { $cl -like $_ }).Count -gt 0) }
}

$targets = @(
    @{ Key = 'platform';  Label = '平台 Web 服务';  Patterns = @('*eval_platform.manage*serve*') },
    @{ Key = 'scheduler'; Label = '后台调度器';      Patterns = @('*eval_platform.manage*scheduler*') },
    @{ Key = 'dashboard'; Label = '本地控制台';      Patterns = @('*dashboard*launch.py*') },
    @{ Key = 'worker';    Label = '测评工作进程';    Patterns = @('*eval_platform.worker*') }
)

Write-Host '== 评测平台 · 一键停止 ==' -ForegroundColor Cyan
$left = @()

# 汇总需要停止的进程:PID 文件(需命令行特征吻合)+ 特征扫描兜底
$toKill = @{}
foreach ($t in $targets) {
    $pidFile = Join-Path $runDir ($t.Key + '.pid')
    if (Test-Path -LiteralPath $pidFile) {
        $raw = (Get-Content -LiteralPath $pidFile -ErrorAction SilentlyContinue | Select-Object -First 1)
        if ($raw -and ($raw.Trim() -match '^\d+$')) {
            $procId = [int]$raw.Trim()
            $wmi = Get-CimInstance -ClassName Win32_Process -Filter "ProcessId=$procId" -ErrorAction SilentlyContinue
            if ($wmi -and $wmi.CommandLine) {
                foreach ($p in $t.Patterns) {
                    if ($wmi.CommandLine -like $p) { $toKill[[int]$procId] = $t.Label; break }
                }
            }
        }
    }
    foreach ($proc2 in @(Get-MatchedProcess $t.Patterns)) {
        # CIM 返回的 ProcessId 是 UInt32,统一转成 int,避免与 PID 文件里的 int 键重复
        if (-not $toKill.ContainsKey([int]$proc2.ProcessId)) { $toKill[[int]$proc2.ProcessId] = $t.Label }
    }
}

if ($toKill.Count -eq 0) {
    Write-Host '没有发现正在运行的评测平台服务。' -ForegroundColor Yellow
} else {
    Write-Host ("发现 {0} 个进程,正在停止(含子进程)..." -f $toKill.Count)
    foreach ($entry in $toKill.GetEnumerator()) {
        Write-Host ("  停止 [{0}] PID {1}" -f $entry.Value, $entry.Key)
        # /T 连同子进程树;taskkill 对已退出进程报错可忽略,以后续扫描结果为准
        Start-Process -FilePath taskkill.exe -ArgumentList @('/PID', [string]$entry.Key, '/T', '/F') -WindowStyle Hidden -Wait
    }

    # 等待并校验全部退出
    $left = @()
    $deadline = (Get-Date).AddSeconds(15)
    do {
        Start-Sleep -Milliseconds 500
        $left = @()
        foreach ($t in $targets) { $left += @(Get-MatchedProcess $t.Patterns) }
    } while ($left.Count -gt 0 -and (Get-Date) -lt $deadline)

    if ($left.Count -gt 0) {
        Write-Host '警告:以下进程未能确认退出:' -ForegroundColor Red
        $left | ForEach-Object { Write-Host ("  PID {0} : {1}" -f $_.ProcessId, $_.CommandLine) -ForegroundColor Red }
    } else {
        Write-Host '全部服务已停止。' -ForegroundColor Green
    }
}

# 清理 PID 文件(日志保留)
if (Test-Path -LiteralPath $runDir) {
    Get-ChildItem -LiteralPath $runDir -Filter '*.pid' -ErrorAction SilentlyContinue | Remove-Item -ErrorAction SilentlyContinue
}

if ($left.Count -gt 0) { exit 1 }
exit 0
