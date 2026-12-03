# nightly_refresh.ps1 —— 夜间数据刷新入口（定时任务专用，一条命令跑完整链路）
#
# 用法： powershell -NoProfile -ExecutionPolicy Bypass -File nightly_refresh.ps1
#        [-Segments b1,b2,...] [-SkipPublish] [-Force]
#   -Segments    只跑指定段（复核/补跑用；不给 = 按工作日/周末自动选段）
#   -SkipPublish 只构建不发布（复核用；b8 段变成「只做本地校验」）
#   -Force       忽略断点状态，全部重跑
#
# 逻辑（2026-11-06 主管派活「效率周报超时整改」：链路要可分段、可重入、中途落盘）：
#   1) 判断「昨天」是不是工作日：周末只拉库存快照（仓库库存 / 商品清单），发货记录类跳过。
#   2) 把整条链路交给分段编排器 nightly_segments.py：
#        f1..f5 = 领星各接口拉取（分类账 / 库存明细 / 商品清单 / 出库明细 / 销量）
#        b1..b6 = 构建与页面注入      b7 = 发布前断言      b8 = 发布上线 + 线上校验
#      每段 = 独立进程、独立落盘（data/nightly_segments_state.json），失败从断点续跑；
#      每段耗时写进 data/nightly_segment_times.json 与段日志 data/nightly_segment_logs/。
#   3) 失败写 nightly_last_failure.md（供 01:00 巡检任务读），成功则删除。
#
# 退出码：0 = 全部段成功；非 0 = 某段失败（已写失败报告，修好后原样重跑即可从断点续跑）。
param(
  [string]$Segments = "",
  [switch]$SkipPublish,
  [switch]$Force
)

$ErrorActionPreference = 'Stop'
$WS = $PSScriptRoot
$PY = 'python'
$FAIL_FILE = Join-Path $WS 'nightly_last_failure.md'
$LOG_DIR = Join-Path $WS 'data\nightly_segment_logs'

# 失败留痕文件（2026-11-06 主管加）：链路失败时写这里，成功时清空。
# 配合每晚 01:00 的 agent 巡检任务读取，失败不会再静默过夜。
function Write-FailReport {
  param([string]$Step, [int]$Code, [string]$Tail)
  $body = @(
    '# 夜间刷新失败报告',
    '',
    ('- 时间：' + (Get-Date -Format 'yyyy-MM-dd HH:mm:ss')),
    ('- 失败步骤：' + $Step),
    ('- 退出码：' + $Code),
    '',
    '## 日志尾部',
    '',
    '```',
    $Tail,
    '```'
  ) -join "`r`n"
  Set-Content -LiteralPath $FAIL_FILE -Value $body -Encoding UTF8
  Write-Host ("失败报告已写入：{0}" -f $FAIL_FILE)
}

if (-not (Test-Path $LOG_DIR)) { New-Item -ItemType Directory -Path $LOG_DIR -Force | Out-Null }

$y = (Get-Date).AddDays(-1)
$yStr = $y.ToString('yyyy-MM-dd')
$isWeekend = ($y.DayOfWeek -eq [DayOfWeek]::Saturday -or $y.DayOfWeek -eq [DayOfWeek]::Sunday)
Write-Host ("NIGHTLY start now={0} AsOf={1} ({2})" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $yStr, $y.DayOfWeek)
if ($isWeekend) {
  Write-Host ("WEEKEND 只拉库存快照 AsOf={0} ({1})，发货记录类跳过" -f $yStr, $y.DayOfWeek)
}

# 整条链路 = 分段编排器（段内失败自己重试；跨段失败从断点续跑）
$log = Join-Path $LOG_DIR ('run_{0}.log' -f (Get-Date -Format 'yyyyMMdd-HHmmss'))
$err = "$log.err"
$argList = @((Join-Path $WS 'nightly_segments.py'), '--asof', $yStr)
if ($Segments) { $argList += @('--segments', $Segments) }
if ($SkipPublish) { $argList += '--skip-publish' }
if ($Force) { $argList += '--force' }
$p = Start-Process -FilePath $PY `
  -ArgumentList $argList `
  -Wait -PassThru -NoNewWindow `
  -RedirectStandardOutput $log -RedirectStandardError $err

if (Test-Path $log) {
  $lines = @(Get-Content $log -Encoding UTF8 -ErrorAction SilentlyContinue)
  $tail = if ($lines.Count -gt 40) { $lines | Select-Object -Last 40 } else { $lines }
  foreach ($l in $tail) { Write-Host $l }
}
if ($p.ExitCode -ne 0) {
  if (Test-Path $err) {
    $e = @(Get-Content $err -Encoding UTF8 -ErrorAction SilentlyContinue)
    if ($e.Count -gt 0) { Write-Warning ("stderr: " + ($e | Select-Object -Last 8 | Out-String)) }
  }
  if (-not (Test-Path $FAIL_FILE)) {
    $tailText = ''
    if (Test-Path $log) { $tailText = (@(Get-Content $log -Encoding UTF8 -ErrorAction SilentlyContinue) | Select-Object -Last 40) -join "`r`n" }
    Write-FailReport -Step '分段链路' -Code $p.ExitCode -Tail $tailText
  }
  Write-Host ("NIGHTLY FAILED: exit=" + $p.ExitCode + "（段状态已落盘，修好后原样重跑本命令即从断点续跑）")
  exit 1
}

Write-Host ("`nNIGHTLY DONE ok at " + (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'))
if (Test-Path $FAIL_FILE) { Remove-Item -LiteralPath $FAIL_FILE -Force -ErrorAction SilentlyContinue }
exit 0
