# sync_sku_batch_lx.ps1 —— SKU 批次明细维护（每天一次）
#
# 用法： powershell -NoProfile -ExecutionPolicy Bypass -File sync_sku_batch_lx.ps1 [-Force]
#
# 频次（2026-11-17 小丁交办改的）：**每天跑**，不再只在周一/周三。
#       每天：抓领星在途 → 写回共享盘主表两列 → 重建主表 → 发布上线 → 线上校验。
#       钉钉「发货记录」表仍**只在周一/周三**填（2026-11-03 小丁定：每周填一次），
#       手动加 -Force 可强制把钉钉同步也带上。
#       末尾新增「写回核对」：写回后重算一次写回计划，剩余行数必须为 0；
#       不为 0 说明共享盘被占用 / 写回没生效 → 自动重试一次，仍不行就非 0 退出报小丁。
#
# 数据来源口径（小丁 2026-10-30 亲口纠正，以此为准）：
#   · SKU 批次明细 / 主表「货件状态」= 抓领星 API 的 shipment_status 维护的
#     （shipment_id = 主表「FBA货件号」本体）。
#   · 「预估到仓时间」才是系统推算的，页面每次打开实时重算 —— 本脚本不碰推算逻辑。
#   · 主表「货件状态」平时是从 WorkBuddy 旧记录继承的（那边一周才同步一次），
#     所以只重跑构建 ≠ 生效；必须在建表阶段按 FBA 货件号用领星状态直接覆盖。
#
# 边界：只做「SKU 批次明细 + 领星货件状态」这一件事，
#       不重跑 00:00 那条「杉迪FBA数据工作日更新」的整链路（不重复消耗接口和额度）。
#
# 退出码：0 = 成功或非执行日；非 0 = 某一步失败。
param(
  [switch]$Force
)

$ErrorActionPreference = 'Stop'
$WS = $PSScriptRoot

# 每个步骤的输出单独落临时文件再回显末尾若干行（不用管道捕获：
# publish_update.py 会输出上万字符的单行 JSON，走管道被掐断会让上游收到断管信号、
# $LASTEXITCODE 变 -1，被误判成失败）。Start-Process 还能保证子进程异常退出不连带杀宿主。
function RunStep {
  param(
    [string]$Name,
    [string[]]$Arguments,
    [int]$Tail = 12,
    [int]$MaxTry = 1,
    [switch]$NonFatal,
    [string]$FailHint = ''
  )
  # 解释器分流：.py 走 python，其余走 powershell -File
  $isPy = ($Arguments[0] -like '*.py')
  if ($isPy) {
    $exe = 'python'
    $argList = @($Arguments)
  } else {
    $exe = 'powershell'
    $argList = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File') + $Arguments
  }
  for ($i = 1; $i -le $MaxTry; $i++) {
    $log = Join-Path $env:TEMP ("lxbatch_{0}_{1}_{2}.log" -f (Get-Date -Format 'HHmmss'), $i, [guid]::NewGuid().ToString('N').Substring(0, 6))
    $err = "$log.err"
    Write-Host ("`n=== [{0}] SKUBATCH {1}{2} ===" -f (Get-Date -Format 'HH:mm:ss'), $Name, $(if ($MaxTry -gt 1) { " (第{0}/{1}次)" -f $i, $MaxTry } else { '' }))
    $p = Start-Process -FilePath $exe `
      -ArgumentList $argList `
      -Wait -PassThru -NoNewWindow `
      -RedirectStandardOutput $log -RedirectStandardError $err
    if (Test-Path $log) {
      $lines = @(Get-Content $log -Encoding UTF8 -ErrorAction SilentlyContinue)
      if ($Tail -gt 0 -and $lines.Count -gt $Tail) { $lines = $lines | Select-Object -Last $Tail }
      foreach ($l in $lines) { Write-Host $l }
    }
    if ($p.ExitCode -ne 0) {
      if (Test-Path $err) {
        $e = @(Get-Content $err -Encoding UTF8 -ErrorAction SilentlyContinue)
        if ($e.Count -gt 0) { Write-Warning ("stderr: " + ($e | Select-Object -Last 5 | Out-String)) }
      }
      if ($i -lt $MaxTry) {
        Write-Warning ("$Name 第 $i/$MaxTry 次失败（exit=$($p.ExitCode)），$($i * 10) 秒后重试")
        Start-Sleep -Seconds (10 * $i)
        continue
      }
      if ($NonFatal) {
        Write-Warning ("⚠ $Name 失败（exit=$($p.ExitCode)）——本步不中断整条流水线，后续步骤照常跑")
        return
      }
      if ($FailHint) {
        # 失败原因明确落到链路输出里：哪一步、退出码、后果（2026-11-25 主管交办）
        Write-Host ("[FETCH_FAILED] 步骤={0} 退出码={1} :: {2}" -f $Name, $p.ExitCode, $FailHint)
      }
      throw ("步骤失败：$Name (exit=$($p.ExitCode))")
    }
    return
  }
}

$now = Get-Date
$wdName = @('周一','周二','周三','周四','周五','周六','周日')[[int]$now.DayOfWeek - 1]
Write-Host ("SKUBATCH start now={0} weekday={1}" -f $now.ToString('yyyy-MM-dd HH:mm:ss'), $wdName)

# ---- 1) 星期判定：现在只用于「钉钉同步要不要做」（2026-11-17 改成每天跑）----
#   主链路（抓在途 / 写回主表 / 重建 / 发布）每天都跑；
#   只有「钉钉发货记录」按 2026-11-03 既定口径留在周一/周三。
$isMon = ($now.DayOfWeek -eq [DayOfWeek]::Monday)
$isWed = ($now.DayOfWeek -eq [DayOfWeek]::Wednesday)
$doDingTalk = ($isMon -or $isWed -or [bool]$Force)
if ($Force) { Write-Host "FORCE=1 手动触发（强制包含钉钉同步）" }
Write-Host ("RUN_DAILY weekday={0} 钉钉同步={1}" -f $wdName, $(if ($doDingTalk) { '是' } else { '否' }))

# ---- 2) 同步共享盘发货记录（本地文件拷贝，不耗接口额度）----
RunStep -Name '同步共享盘发货记录' -Arguments @("$WS\sync_share_xlsx.ps1") -Tail 2

# ---- 3) 抓领星货件状态（shipmentList）----
#   窗口 400 天（2026-11-02 主管定）：领星 receiving_time 要覆盖到 9 月之前，
#   写回共享盘才能把历史月份也换成领星口径的送达日期。
#   ★ 2026-11-25 主管交办：领星抓取失败＝整轮失败（11-25 04:00 那轮服务器通道瞬时失败
#     被放过 → 链路继续拿旧快照假绿出报告，凌晨 2 票真实推进被漏掉）。
#     现在：fetch_ship.ps1 退出码非 0 → 判 FETCH_FAILED → 整轮以退出码 3 结束，
#     不产出「正常」报告、不拿旧快照冒充新数，后续步骤（写回/重建/发布）一律不跑。
try {
    RunStep -Name '领星-FBA出库明细(货件状态)' -Arguments @("$WS\fetch_ship.ps1", '-OutDir', "$WS\lx_raw", '-Days', '400') -Tail 3 -FailHint '领星抓取失败 → 整轮判失败：不产出报告、不用旧快照冒充新数、不写回不重建不发布'
} catch {
    Write-Host '[FETCH_FAILED] 领星-FBA出库明细(货件状态) 抓取失败 → 本轮以退出码 3 结束（不写回、不重建、不发布）'
    exit 3
}

# ---- 3b) 落盘「货件号 → receiving_time」映射（2026-11-02 小丁提、主管定）----
#   领星 receiving_time = 仓库开始接收时刻 = 真正的到仓时间，回填主表「送达日期」用。
#   每次拉完领星就顺手落盘，保证写回用最新值而不是一次性快照。
RunStep -Name '落盘领星接收时间映射' -Arguments @("$WS\lx_recv_time.py", '--lx', "$WS\lx_raw\shipments.json", '--out', "$WS\data\lx_recv_time.json") -Tail 3

# ---- 3c) 生成写回计划（本地副本 + 领星快照 → data\lx_writeback_plan.json）----
RunStep -Name '生成共享盘写回计划' -Arguments @("$WS\build_lx_writeback_plan.py", '--lx', "$WS\lx_raw\shipments.json", '--share', "$WS\data\shipments_share.xlsx", '--out', "$WS\data\lx_writeback_plan.json") -Tail 4

# ---- 3d) 写回共享盘（Excel COM；Delivery window / 送达时间 两列）----
#   主管定：共享盘是唯一事实源，records.json 从它构建。
#   共享盘正被 Excel 打开时脚本会报错停下 → 这里用 -NonFatal，只告警不中断，
#   本轮时效数据就按共享盘里已有的值构建（不会写坏）。
RunStep -Name '写回共享盘(领星送达时间)' -Arguments @("$WS\write_share_lx.ps1", '-SkipBackup') -Tail 8 -NonFatal

# ---- 3e) 写回后重新同步共享盘 → 本地副本（构建脚本读的是本地副本）----
RunStep -Name '同步共享盘(写回后)' -Arguments @("$WS\sync_share_xlsx.ps1") -Tail 2

# ---- 3f) 写回核对：重算写回计划，剩余必须为 0（2026-11-17 加）----
#   为什么加：3d 步写回用 -NonFatal，共享盘被 Excel/WPS 打开时会**静默跳过**，
#   结果主表根本没更新却照样往下跑、发布出去的还是旧数据（11-16 就出过一次）。
#   现在写完立刻重算一次计划：剩余行数 > 0 ＝ 写回没生效。
$verifyPlan = Join-Path $WS 'data\lx_writeback_verify.json'
RunStep -Name '写回核对(重算计划)' -Arguments @("$WS\build_lx_writeback_plan.py", '--lx', "$WS\lx_raw\shipments.json", '--share', "$WS\data\shipments_share.xlsx", '--out', $verifyPlan) -Tail 3
$residual = 0
if (Test-Path -LiteralPath $verifyPlan) {
  try {
    $vp = Get-Content -Raw -Encoding UTF8 -LiteralPath $verifyPlan | ConvertFrom-Json
    $residual = [int]$vp._meta.plannedRows
  } catch { $residual = 1 }
} else { $residual = 1 }
if ($residual -eq 0) {
  Write-Host '[核对] 写回已生效：重算计划剩余 0 行'
} else {
  Write-Warning ("[核对] 写回未生效：重算计划仍有 {0} 行待写（共享盘多半正被 Excel/WPS 打开）→ 自动重试一次" -f $residual)
  RunStep -Name '写回重试(共享盘)' -Arguments @("$WS\write_share_lx.ps1", '-SkipBackup') -Tail 8 -NonFatal
  RunStep -Name '同步共享盘(重试后)' -Arguments @("$WS\sync_share_xlsx.ps1") -Tail 2
  RunStep -Name '写回核对(重试后)' -Arguments @("$WS\build_lx_writeback_plan.py", '--lx', "$WS\lx_raw\shipments.json", '--share', "$WS\data\shipments_share.xlsx", '--out', $verifyPlan) -Tail 3
  $residual = 0
  if (Test-Path -LiteralPath $verifyPlan) {
    try { $vp2 = Get-Content -Raw -Encoding UTF8 -LiteralPath $verifyPlan | ConvertFrom-Json; $residual = [int]$vp2._meta.plannedRows } catch { $residual = 1 }
  } else { $residual = 1 }
  if ($residual -eq 0) { Write-Host '[核对] 重试后已写回：剩余 0 行' }
  else { Write-Warning ("[核对] 重试后仍未写回：剩余 {0} 行" -f $residual) }
}

# ---- 4) 建表 + 发布：交给服务器（2026-11-23 小丁：办公室每日链停掉，用服务器的替代）----
#    为什么改：办公室连不上领星 API（直连超时），领星通道只能借服务器；
#    再让办公室自己建一份主表，会和服务器链各建各的、口径漂移。
#    现在唯一建表方 = 服务器（build_records_from_share.py 用服务器那份共享盘副本重建，
#    按 FBA 货件号用领星状态直接覆盖「货件状态」；--no-lx-recv：送达日期只用共享盘
#    「送达时间」列 + 旧记录继承值，不做系统侧二次回填）。
#    server_rebuild_publish.py 做四件事：
#      ① 把办公室最新的共享盘副本推给服务器（服务器够不到内网 NAS，只能办公室推）
#      ② 触发服务器跑 server_chain.py --skip-fetch 重建（抓数已在服务器 01:30 定时里做过）
#      ③ 把服务器发布后的 11 个产物拉回本地 shandi-v5/（旧件自动备份）
#      ④ 发布 drive 镜像 → drive 与 supply 主站字节一致
#    失败时用 -NonFatal：保留上一版好数据（服务器已发布的不受影响），不中断整条流水线。
RunStep -Name '服务器重建+拉回+发布drive' -Arguments @("$WS\server_rebuild_publish.py") -Tail 16 -NonFatal

# ---- 5) 线上校验 ----
RunStep -Name '线上校验' -Arguments @("$WS\verify_page.py", 'https://bok46b7dgj8iz.space.mcode.cn/index.html') -Tail 12

# ---- 6) 同步钉钉 AI 表格「发货记录」（仍只在周一/周三）----
#   小丁 2026-11-03 定：钉钉这张表每周填一次。2026-11-17 本任务改成每天跑之后，
#   钉钉同步必须单独留在周一/周三，不能跟着每天跑（否则推翻 11-03 既定口径）。
#   源 = 公盘发货记录 Excel（本地副本 data\shipments_share.xlsx）→ 新增 + 按字段更新钉钉记录。
#   凭据在 <activeDataDir>\tools\dingtalk-mcp\.env，node 运行时由 dt_mcp.py 自动发现。
#   用 -NonFatal：钉钉同步失败不中断本流水线（站点已发布，数据不受影响）。
if ($doDingTalk) {
  RunStep -Name '同步钉钉AI表格' -Arguments @("$WS\dt_apply.py", '--apply') -Tail 12 -NonFatal
} else {
  Write-Host '[钉钉] 今天不是周一/周三 → 按 2026-11-03 既定口径跳过钉钉同步'
}

# ---- 收口：写回状态留痕（后续巡检/报表可读），写回没生效就非 0 退出 ----
$statusPath = Join-Path $WS 'data\lx_writeback_status.json'
$stJson = [ordered]@{
  ts        = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss')
  weekday   = $wdName
  dingtalk  = $doDingTalk
  residual  = $residual
  writeback = $(if ($residual -eq 0) { 'ok' } else { 'failed' })
} | ConvertTo-Json -Depth 3
[System.IO.File]::WriteAllText($statusPath, $stJson, (New-Object System.Text.UTF8Encoding($false)))

if ($residual -ne 0) {
  Write-Warning ("✗ 写回未生效（剩余 {0} 行）→ 主表未更新，本轮以失败退出" -f $residual)
  Write-Host ("`nSKUBATCH DONE but writeback FAILED at {0}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'))
  exit 3
}
Write-Host ("`nSKUBATCH DONE ok at {0}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'))
exit 0
