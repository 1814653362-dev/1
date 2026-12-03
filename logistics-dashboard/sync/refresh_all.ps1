# refresh_all.ps1 —— 一条命令刷新「杉迪供应链货流」站点全部领星数据
# 用法： powershell -NoProfile -ExecutionPolicy Bypass -File refresh_all.ps1 [-SkipFetch] [-SkipPublish]
# 流程：领星抓取 → 快照/索引构建 → 主页注入 → 资料库记录刷新 → 发布 → 校验
# 注意：输出改为「先整体捕获再取末尾 N 行」。旧写法用 | Select-Object -First N 会在截断时
#       掐断上游 python 进程，导致 $LASTEXITCODE=-1 被误判为步骤失败（2026-10-28 踩过）。
param([switch]$SkipPublish, [switch]$SkipFetch, [string]$Segments = "", [string]$TimingFile = "", [switch]$FullChain, [switch]$DryRun, [switch]$AllowOfficeBuild)

$ErrorActionPreference = 'Stop'
$WS = $PSScriptRoot
$PY = 'python'
# ---------------------------------------------------------------- 分段（2026-11-06 主管：链路要可分段、可重入、中途落盘）
# 步骤 → 段的映射；段内顺序 = 步骤顺序，段与段之间的先后不能改。
# nightly_segments.py 用 -Segments <段号> 只跑某一段；未选中段的步骤直接跳过。
# b7 = 发布前断言（JS 语法 + 关键锚点）；b8 = 发布上线 + 线上校验（依赖 b7 先跑）。
$SEG_ORDER = @('b1','b2','b3','b4','b5','b6','b7','b8')
$SEG_STEPS = [ordered]@{
  b1 = @('国内仓快照','注入批处理-b1','FBA SPU','国内仓 SPU','国内仓SKU索引','FBA SKU索引','库容计算')
  b2 = @('注入批处理-b2a','FBA库龄×款号数据','注入批处理-b2b')
  b3 = @('资料库发货记录','同步共享盘发货记录','生成发货记录主表','在途店铺映射')
  b4 = @('归档FBA库龄快照','FBA周趋势计算','注入批处理-b4a','店级库龄趋势数据','注入批处理-b4b')
  b5 = @('库龄库存报告数据','旺季备货数据','国内仓库龄SPU','注入批处理-b5a')
  b6 = @('注入批处理-b6a','海外仓快照','注入批处理-b6b')
  b7 = @('JS语法自检','发布前锚点断言')
  b8 = @('发布上线','发布到supply主站','服务器12小时刷新并同步镜像','线上校验','本地校验')
}
$STEP_SEG = @{}
foreach ($k in $SEG_STEPS.Keys) { foreach ($n in $SEG_STEPS[$k]) { $STEP_SEG[$n] = $k } }

# ---------------------------------------------------------------- 模式（2026-11-25 小丁拍板·主管派单）
# 办公室那条链默认**只跑 f5（销量，服务器没有这个数据集）**，b1~b8 一律不跑。
#   唯一建表方＝服务器 47.110.230.201 的 /etc/cron.d/shandi-daily-chain（每天 01:30 跑 server_chain.py）；
#   11-25 04:13 办公室手动补跑 b1~b8，在本地又建了一份主表并发布，与服务器那份建表口径打架 → 要避免的正是这种情况。
#   确实要跑 b 段时显式加 -FullChain（或用 -Segments 指定某几段），会打一行冲突提示。
$F5_ORDER = @('f5')
$F5_STEPS = [ordered]@{ f5 = @('领星-销量统计') }
foreach ($k in $F5_STEPS.Keys) { foreach ($n in $F5_STEPS[$k]) { $STEP_SEG[$n] = $k } }
$ALL_SEGS = @($F5_ORDER + $SEG_ORDER)

$SEL = @()
if ($Segments) {
  $SEL = @($Segments.Split(',') | ForEach-Object { $_.Trim() } | Where-Object { $_ })
  foreach ($s in $SEL) { if ($ALL_SEGS -notcontains $s) { throw ("未知段号：{0}（可选 {1}）" -f $s, ($ALL_SEGS -join ',')) } }
  $MODE = '指定段'
} elseif ($FullChain) {
  $SEL = @($F5_ORDER + $SEG_ORDER)
  $MODE = 'FullChain（显式开 b1~b8）'
} else {
  $SEL = @($F5_ORDER)
  $MODE = '默认（只跑 f5）'
}
# b 段＝本地另建一份主表 + 可能发布 → 办公室手动触发必须显式确认
$RUN_B_SEG = (@($SEL | Where-Object { $SEG_ORDER -contains $_ }).Count -gt 0)
# ★ 2026-11-25 主管派单（小丁拍板）：唯一建表方＝服务器 47.110.230.201
#   （/etc/cron.d/shandi-daily-chain，每天 01:30 跑 server_chain.py）。
#   办公室那条链以后只跑 f5（领星销量，服务器没有这个数据集），b 段不要再手动补跑 ——
#   11-25 04:13 手动补跑 b1~b8，在办公室本地又建了一份主表并发布，与服务器那份建表口径打架。
#   放行方式（三选一，缺一即拒绝）：
#     · -FullChain            显式声明「我要跑完整链」
#     · -AllowOfficeBuild     显式声明「我要在办公室本地重建 b 段」
#     · 环境变量 SHANDI_OFFICE_BUILD=1   服务器口径调用方（server_rebuild_publish.py 那条）用
if ($RUN_B_SEG) {
  $ALLOW = $FullChain -or $AllowOfficeBuild -or ($env:SHANDI_OFFICE_BUILD -eq '1')
  if (-not $ALLOW) {
    Write-Host "!! 拒绝执行：本次请求包含 b 段（$($SEL -join ',')），办公室手动跑 b 段会与服务器建表口径冲突。"
    Write-Host "!! 唯一建表方＝服务器 47.110.230.201（/etc/cron.d/shandi-daily-chain，每天 01:30 跑 server_chain.py）。"
    Write-Host "!! 办公室这条链以后只跑 f5（领星销量，服务器没有这个数据集），b 段请到服务器跑。"
    Write-Host "!! 确需在办公室本地重建/复核，请加 -AllowOfficeBuild（或 -FullChain）显式确认后重跑。"
    exit 3
  }
  Write-Host "!! 冲突提示：本次会在本地另建一份发货记录主表并可能发布，与服务器 01:30（/etc/cron.d/shandi-daily-chain）那份建表口径冲突；唯一建表方＝服务器 47.110.230.201，b 段只在人工复核时用。" -ForegroundColor Yellow
  Write-Host "!! 已显式确认放行（FullChain=$FullChain AllowOfficeBuild=$AllowOfficeBuild SHANDI_OFFICE_BUILD=$($env:SHANDI_OFFICE_BUILD)）" -ForegroundColor Yellow
}

$script:Timings = @()
$script:Plan = @()
function Save-Timing {
  if (-not $TimingFile) { return }
  $obj = [pscustomobject]@{ generatedAt = (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'); steps = $script:Timings }
  $json = $obj | ConvertTo-Json -Depth 5
  $tmp = "$TimingFile.tmp"
  Set-Content -LiteralPath $tmp -Value $json -Encoding UTF8
  Move-Item -LiteralPath $tmp -Destination $TimingFile -Force
}
function Step($name, $cmd, [int]$tail = 0) {
  $seg = $STEP_SEG[$name]
  if ($seg -and ($SEL -notcontains $seg)) {
    Write-Host ("`n=== [跳过 {0}] {1} ===" -f (Get-Date -Format 'HH:mm:ss'), $name)
    return
  }
  if ($DryRun) {
    $script:Plan += [pscustomobject]@{ seg = $seg; name = $name }
    Write-Host ("`n=== [dry-run] 将执行：{0}（段 {1}） ===" -f $name, ($(if ($seg) { $seg } else { '-' })))
    return
  }
  $t0 = Get-Date
  Write-Host ("`n=== [{0}] {1} ===" -f (Get-Date -Format 'HH:mm:ss'), $name)
  $out = Invoke-Expression $cmd
  $code = $LASTEXITCODE
  $lines = @($out)
  if ($tail -gt 0 -and $lines.Count -gt $tail) { $lines = $lines | Select-Object -Last $tail }
  foreach ($l in $lines) { Write-Host $l }
  $t1 = Get-Date
  $script:Timings += [pscustomobject]@{ seg = $seg; name = $name; code = $code;
    elapsedSec = [math]::Round(($t1 - $t0).TotalSeconds, 2);
    startedAt = $t0.ToString('yyyy-MM-dd HH:mm:ss'); endedAt = $t1.ToString('yyyy-MM-dd HH:mm:ss') }
  Save-Timing
  if ($code -ne 0) { throw ("步骤失败：{0} (exit={1})" -f $name, $code) }
}

if (-not $SkipFetch -and $RUN_B_SEG) {
  # 2026-11-20 主管交办：办公网直连领星不通（DNS 解析到的节点整台不可达，白名单 IP 125.118.194.4），
  # 服务器 47.110.230.201 出口 IP 在领星白名单内 → 抓数全部搬到服务器执行，本机只负责拉回 + 构建 + 发布。
  # fetch_ds_from_server.py：让服务器逐个数据集重抓（仓库/店铺/库存明细、海外仓、商品清单、采购单、出库明细、分类账+历史源），
  # 本机只负责 SFTP 拉回 + 逐文件 JSON 校验 + 原子替换 wh_raw（与 00:00 夜间链 f1~f4 同一套实现）。
  # 校验不过的文件保留本地旧数据且退出码非 0 → 流水线停在这里，绝不拿半份数据去发布。
  Step '领星-服务器抓数' "& `"$PY`" `"$WS\fetch_ds_from_server.py`" --dataset wh,oversea,products,po,ship,ledger --asof (Get-Date -Format 'yyyy-MM-dd') --with-history" 18
}

# f5 领星销量（服务器没有这个数据集，办公室这条链默认只跑它；2026-11-25 小丁定）
# -SkipFetch 时连 f5 一起跳过（f5 本身就是一次领星拉取）
if (-not $SkipFetch) {
  Step '领星-销量统计' "powershell -NoProfile -ExecutionPolicy Bypass -File `"$WS\fetch_sales.ps1`"" 8
}

# 前置校验：链路引用的注入组必须都存在（2026-11-16 加，防止组名写错被静默跳过 → 页面悄悄退化）
if ($RUN_B_SEG) {
  Step '校验注入组'  "& `"$PY`" `"$WS\inject_batch.py`" --check-groups b1a,b2a,b2b,b4a,b4b,b5a,b6a,b6b" 4
}

Step '国内仓快照'  "& `"$PY`" `"$WS\build_wh_snapshot.py`" `"$WS\wh_raw`" `"$WS\wh_raw\wh_snapshot.json`"" 8
# 2026-11-16 主管交办：注入类 Step 合并成「读一次 → 依次应用 N 个 patch 块 → 写一次」
# （index.html 整轮读写各 1 次，原来每段每个注入脚本各整读整写 1.7MB）
# 组内脚本与顺序由 inject_batch.py 的 GROUPS 定义，与旧链路逐个执行完全同序
Step '注入批处理-b1' "& `"$PY`" `"$WS\inject_batch.py`" --group b1a" 8
Step 'FBA SPU'      "& `"$PY`" `"$WS\build_spu2.py`"" 8
Step '国内仓 SPU'   "& `"$PY`" `"$WS\build_spu_local.py`"" 3
Step '国内仓SKU索引' "& `"$PY`" `"$WS\build_sku_index.py`"" 3
Step 'FBA SKU索引'  "& `"$PY`" `"$WS\build_fba_sku_index2.py`"" 9
Step '库容计算'     "& `"$PY`" `"$WS\build_vol_v5.py`"" 2
# patch_vol_v5 会整段替换「国内仓库容占用 → FBA 合并卡」之间的 CSS，必须排在 FBA库龄×款号数据 之前
Step '注入批处理-b2a' "& `"$PY`" `"$WS\inject_batch.py`" --group b2a" 8
Step 'FBA库龄×款号数据' "& `"$PY`" `"$WS\build_age_spu.py`"" 3
Step '注入批处理-b2b' "& `"$PY`" `"$WS\inject_batch.py`" --group b2b" 10
Step '资料库发货记录' "& powershell -NoProfile -ExecutionPolicy Bypass -File `"$WS\refresh_data.ps1`" -PageUrl "$env:WB_PAGE_URL" -OutDir `"$WS\shandi-v5`"" 4
Step '同步共享盘发货记录' "& powershell -NoProfile -ExecutionPolicy Bypass -File `"$WS\sync_share_xlsx.ps1`"" 2
Step '生成发货记录主表' "& `"$PY`" `"$WS\build_records_from_share.py`"" 6
# 在途货件的店铺归属：领星 FBA 货件接口的 sid/seller → FBA货件号→店铺（主表「店铺」列仅作兜底，2026-11-05 小丁定）
Step '在途店铺映射'   "& `"$PY`" `"$WS\build_ship_shop.py`"" 4

Step '归档FBA库龄快照' "& `"$PY`" `"$WS\archive_wh_snapshot.py`"" 2
Step 'FBA周趋势计算' "& `"$PY`" `"$WS\build_trend.py`"" 6
Step '注入批处理-b4a' "& `"$PY`" `"$WS\inject_batch.py`" --group b4a" 8
Step '店级库龄趋势数据' "& `"$PY`" `"$WS\build_age_trend.py`"" 6
Step '注入批处理-b4b' "& `"$PY`" `"$WS\inject_batch.py`" --group b4b" 8
# 库龄库存报告（1店-MUSSHOE-US）：数据 → 页面模块注入；必须排在店级趋势注入之后（位置锚在趋势模块下方）
Step '库龄库存报告数据' "& `"$PY`" `"$WS\build_age_report.py`"" 10
# 旺季备货（季度粒度 + 明年春夏 + 采购单在途过滤 + 年销量门槛）：必须排在库龄报告数据之后、报告注入之前
Step '旺季备货数据' "& `"$PY`" `"$WS\build_seasonal_spu.py`"" 6
# 国内仓库龄 SPU 数据（供国内仓大卡片）
Step '国内仓库龄SPU' "& `"$PY`" `"$WS\build_local_age_spu.py`"" 3
# 国内仓大卡片 + 库龄条 hover 放大：与报告注入同组（组内顺序：报告注入 → 国内仓大卡片），整段排在在途注入之前
Step '注入批处理-b5a' "& `"$PY`" `"$WS\inject_batch.py`" --group b5a" 10
# b6 段的 11 个注入脚本合并成一次读写（2026-11-16 主管交办）。组内顺序与旧链路完全一致：
#   在途按店铺注入 → 到仓进度修复 → ②发货日期列 → 空运单列 → 导出货件编号分块 → 库存构成区重排
#   → 国内仓hero小卡 → 表头排序通用 → 画布空指针保护 → 清理空样式壳 → 饼图提示浅色玻璃
# 顺序约束（不可调换）：到仓进度修复要兜底前面整段替换 ⑥ SKU 批次面板 JS 的情况；库存构成区重排要排在
# patch_fba_kpi_style.py 之后；表头排序、清理空样式壳、饼图提示必须排在所有注入之后。
Step '注入批处理-b6a' "& `"$PY`" `"$WS\inject_batch.py`" --group b6a" 16
# 海外仓库存卡：快照 + 注入主页（2026-11-12 小丁：按 FBA 库存卡的格式与逻辑重做）
# 必须排在所有注入之后：patch_fm_pie_tip.py 也会往 </body> 前写样式块，两个块互不覆盖
Step '海外仓快照' "& `"$PY`" `"$WS\build_oversea_card.py`"" 8
Step '注入批处理-b6b' "& `"$PY`" `"$WS\inject_batch.py`" --group b6b" 8

if (-not $SkipPublish) {
  # 发布前硬校验：所有 script 块括号必须平衡（防 SyntaxError 白屏）
  Step 'JS语法自检' "& `"$PY`" `"$WS\_js_check.py`"" 4
  # 发布前硬校验 ②：关键锚点断言（正向「必须存在」/ 负向「必须为 0」），不通过就不发布。
  # 防的是「本地和线上同时缺东西 → 双方比对照样判通过」那类漏洞
  #（2026-11-05 事故：验证链路漏 patch_trend_ui.py → 线上趋势明细表 data-trend/data-sid 属性退化）。
  Step '发布前锚点断言' "& `"$PY`" `"$WS\verify_lineset.py`" --assert" 12
  Step '发布上线' "& `"$PY`" `"$WS\publish_update.py`"" 6
  # 2026-11-23 小丁定「以后以这个站为主，所有的更新都做到这个站」：
  # 把我们最新版（index.html + records.json）同源发布到 supply.sandiex.com 物流中心，
  # 物流中心打开就是我们的站；页面运行时同源拉 records.json，不再依赖 drive 站。
  # 失败不阻断本链（办公网出口 IP 变动会连不上 22），只报警 + 留 supply_publish_failed.md。
  Step '发布到supply主站' "& `"$PY`" `"$WS\deploy_to_supply.py`"" 8
  # 2026-11-23 小丁定：物流中心改 12 小时更新一次（服务器直连领星）。
  # 这一步在服务器上跑刷新脚本并把结果拉回，再重发 drive 镜像 → 两个站数据完全一致，
  # 且主站（supply）的数据年龄不超过 12 小时。失败不阻断主链。
  Step '服务器12小时刷新并同步镜像' "& `"$PY`" `"$WS\sync_lc12_from_server.py`"" 20
  # 同步到 supply.sandiex.com 物流中心：只上传我们那套到 public/logistics/flow/，物流中心原页面只补一次 iframe，其余字节不动
  # 2026-11-20 小丁反馈「物流中心页面搞了两个、状态条叠字」→ 下线物流中心嵌入。
  # 物流中心本身是同一套页面的钉钉实例，再塞一份我们这套入口页＝纯重复（两套三张卡 + 两条状态条叠字）。
  # 我们那套领星实时版只保留在 bok46b7dgj8iz 站点（每天服务器抓数→构建→发布）。
  Step '线上校验' "& `"$PY`" `"$WS\verify_page.py`" 'https://bok46b7dgj8iz.space.mcode.cn/index.html'" 20
  # 发布后核对：本地与线上的「行集合」是否一致（忽略 <style>/<script> 块顺序差异）。
  # 补的是「漏跑某个补丁 → 线上模块悄悄退化」这类事故（2026-11-06 主管查出验证链路漏 patch_trend_ui.py）。
  # 注意：不阻断发布 —— 数据本来就会变，比对只用于每晚留痕与告警，差异行数写进日志。
  if (-not $DryRun -and ($SEL -contains 'b8')) {
    Write-Host "`n=== [$(Get-Date -Format 'HH:mm:ss')] 发布后行集合核对（只留痕，不阻断） ==="
    $lsOut = & $PY "$WS\verify_lineset.py" 2>&1
    $lsOut | ForEach-Object { Write-Host $_ }
    if ($LASTEXITCODE -ne 0) { Write-Host "行集合核对：存在差异（见上），请人工确认是数据变化还是模块丢失" }
  }
} else {
  if ($RUN_B_SEG) { Step '本地校验' "& `"$PY`" `"$WS\verify_page.py`"" 20 }
}
if ($DryRun) {
  Write-Host ("`nDRY-RUN 模式={0} | 选中段={1} | 将执行步骤数={2}" -f $MODE, ($SEL -join ','), $script:Plan.Count)
  foreach ($pl in $script:Plan) { Write-Host ("  - [{0}] {1}" -f ($(if ($pl.seg) { $pl.seg } else { '-' })), $pl.name) }
  Write-Host "DRY-RUN DONE（未执行任何步骤：未抓数、未发布、未碰共享盘）"
  exit 0
}

Write-Host "`nDONE"
