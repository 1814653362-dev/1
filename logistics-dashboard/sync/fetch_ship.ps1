param([string]$OutDir, [int]$Days = 400, [switch]$UseDirect)
# 杉迪 · 领星「FBA 出库明细（货件状态）」抓取
#
# ★ 2026-11-24 审核第四期③：默认改为「服务器通道」，直连收进开关（默认关闭）
#   背景：办公网出口 IP 已不在领星白名单 → 直连必然失败 → 原来每轮都要先白跑一次
#         直连（token 请求超时）才回落服务器，纯属浪费。
#   现在：默认直接走服务器通道（服务器出口在白名单内），一次到位。
#   直连分支原样保留（没删），白名单恢复后加开关即可一键启用：
#         powershell -NoProfile -ExecutionPolicy Bypass -File fetch_ship.ps1 -UseDirect -OutDir <目录>
#   -UseDirect 打开时：先直连；直连失败仍自动回落服务器通道（保持原容错）。
#   关闭时（默认）：只走服务器通道；服务器通道失败 → 退出码 3。
#
# 退出码：0 成功且 shipments.json 已更新 / 3 抓取失败（两条通道都不行，或故障注入）
#   ——失败一律 3（与状态提醒脚本 ship_status_change_report.py 的 FETCH_FAILED 口径一致），
#     不再用 1；调用方按「非 0 = 抓取失败 = 整轮失败」处理，不得拿旧快照冒充新数。
# 故障注入（自测用，默认不触发）：设 SHANDI_FETCH_SHIP_FAIL=1 → 服务器通道模拟失败、退出码 3。
$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$BASE = 'https://openapi.lingxing.com'
# ==== ENV-CRED-BEGIN ====
# ★ 2026-11-25 凭据去明文（主管派单）：appId/appSecret 不再硬编码在脚本里。
#   取值优先级：① 进程环境变量 LX_APP_ID / LX_APP_SECRET
#              ② 本地 .env.local（LINGXING_APP_ID / LINGXING_APP_SECRET）：
#                 D:\丁志浩minimax\杉迪物流系统\.env.local
#                 D:\丁志浩minimax\供应链工厂送货仓库收货\.env.local
#   两个来源都取不到 → 明确报错退出（绝不用空值继续调业务接口）。
$script:LxCredEnvFiles = @(
    'D:\丁志浩minimax\杉迪物流系统\.env.local',
    'D:\丁志浩minimax\供应链工厂送货仓库收货\.env.local'
)
function Get-LxCredential {
    $id = $env:LX_APP_ID
    $sec = $env:LX_APP_SECRET
    if ($id -and $sec) { return @{ AppId = $id; AppSecret = $sec; Source = 'env:LX_APP_ID/LX_APP_SECRET' } }
    foreach ($f in $script:LxCredEnvFiles) {
        if (-not (Test-Path -LiteralPath $f)) { continue }
        $map = @{}
        foreach ($line in [System.IO.File]::ReadAllLines($f, [System.Text.Encoding]::UTF8)) {
            $s = $line.Trim()
            if (-not $s -or $s.StartsWith('#') -or (-not $s.Contains('='))) { continue }
            $kv = $s -split '=', 2
            $map[$kv[0].Trim()] = $kv[1].Trim().Trim('"').Trim("'")
        }
        $i = $map['LINGXING_APP_ID']
        $sc = $map['LINGXING_APP_SECRET']
        if ($i -and $sc -and -not $i.StartsWith('__') -and -not $sc.StartsWith('__')) {
            return @{ AppId = $i; AppSecret = $sc; Source = ('env-file:' + $f) }
        }
    }
    return $null
}
# ==== ENV-CRED-END ====

if (-not $OutDir) { $OutDir = Join-Path $PSScriptRoot 'wh_raw' }
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

function Get-Md5Upper([string]$s) {
    $md5 = [System.Security.Cryptography.MD5]::Create()
    (($md5.ComputeHash([System.Text.Encoding]::UTF8.GetBytes($s)) | ForEach-Object { $_.ToString('x2') }) -join '').ToUpper()
}
function Get-AesEcbBase64([string]$plain, [string]$keyStr) {
    $aes = [System.Security.Cryptography.Aes]::Create()
    $aes.Mode = [System.Security.Cryptography.CipherMode]::ECB
    $aes.Padding = [System.Security.Cryptography.PaddingMode]::PKCS7
    $aes.Key = [System.Text.Encoding]::UTF8.GetBytes($keyStr)
    $enc = $aes.CreateEncryptor()
    $d = [System.Text.Encoding]::UTF8.GetBytes($plain)
    [Convert]::ToBase64String($enc.TransformFinalBlock($d, 0, $d.Length))
}
function Get-LxToken {
    $body = 'appId=' + [uri]::EscapeDataString($APP_ID) + '&appSecret=' + [uri]::EscapeDataString($APP_SECRET)
    (Invoke-RestMethod -Uri ($BASE + '/api/auth-server/oauth/access-token') -Method Post -Body $body -ContentType 'application/x-www-form-urlencoded' -TimeoutSec 30).data.access_token
}
function Invoke-Lx([string]$token, [string]$path, [hashtable]$params) {
    $ts = [string][int][double]::Parse(([DateTimeOffset]::UtcNow.ToUnixTimeSeconds()))
    $sp = @{}; foreach ($k in $params.Keys) { $sp[$k] = $params[$k] }
    $sp['access_token'] = $token; $sp['app_key'] = $APP_ID; $sp['timestamp'] = $ts
    $raw = (@($sp.Keys | Sort-Object) | ForEach-Object { $_ + '=' + $sp[$_] }) -join '&'
    $sign = Get-AesEcbBase64 (Get-Md5Upper $raw) $APP_ID
    $qs = 'access_token=' + [uri]::EscapeDataString($token) + '&app_key=' + [uri]::EscapeDataString($APP_ID) + '&timestamp=' + $ts + '&sign=' + [uri]::EscapeDataString($sign)
    $bp = @{}; foreach ($k in $params.Keys) { $bp[$k] = $params[$k] }
    $json = $bp | ConvertTo-Json -Depth 5 -Compress
    try {
        $resp = Invoke-RestMethod -Uri ($BASE + $path + '?' + $qs) -Method Post -Body $json -ContentType 'application/json' -TimeoutSec 90
    } catch {
        return @{ code = -1; message = $_.Exception.Message; data = $null }
    }
    Start-Sleep -Milliseconds 400
    return $resp
}

function Get-ShipFromServer([string]$OutDir, [string]$Tag) {
    # 服务器通道：服务器出口在领星白名单内，由服务器重抓 shipments.json 再拉回本地。
    $py = Join-Path $PSScriptRoot 'fetch_ship_from_server.py'
    if (-not (Test-Path $py)) { Write-Host ("[$Tag] 缺 " + $py); return $false }
    Write-Host ("[$Tag] 走服务器通道: " + $OutDir)
    # ★ 关键（2026-11-25 04:00 事故）：python 的 stdout 必须排空管道。
    #   不排空的话，它的输出会混进本函数的返回值 → 调用处 if (-not (Get-ShipFromServer ...))
    #   拿到的是「非空数组」而不是 False → 判定成成功 → 抓取失败却返回 0（假绿出报告）。
    # 判定只认子进程退出码。
    #   ① stdout 必须排空管道（| Out-Host）：不排空它会混进本函数返回值 → 调用处
    #      if (-not (Get-ShipFromServer ...)) 拿到非空数组 → 把「失败」判成「成功」
    #      → 抓取失败却退出 0、链路拿旧快照假绿出报告（11-25 04:00 真事故）。
    #   ② 执行期间把 $ErrorActionPreference 临时降成 Continue：PowerShell 5.1 里
    #      原生命令只要往 stderr 写一行就会抛 NativeCommandError，若不降级，
    #      python 正常退出 0、仅打告警也会被误判成抓取失败。
    #   ③ $LASTEXITCODE 先置 99：python 压根没跑起来时不会残留上一次的 0。
    $global:LASTEXITCODE = 99
    $code = 99
    $prevEap = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        & python $py --out $OutDir --refresh | Out-Host
        $code = $LASTEXITCODE
    } catch {
        Write-Host ("[$Tag] 服务器通道调用异常: " + $_.Exception.Message)
        $code = 3
    } finally {
        $ErrorActionPreference = $prevEap
    }
    if ($code -ne 0) { Write-Host ("[$Tag] 服务器通道失败 exit=" + $code); return $false }
    $f = Join-Path $OutDir 'shipments.json'
    if (-not (Test-Path $f)) { Write-Host ("[$Tag] 服务器通道未产出 " + $f); return $false }
    Write-Host ("[$Tag] 服务器通道成功: " + $f)
    return $true
}

# ============ 默认路径：服务器通道（直连关闭） ============
if (-not $UseDirect) {
    Write-Host '[mode] 默认＝服务器通道（直连已关闭：办公网出口不在领星白名单，直连必失败）'
    Write-Host '[mode] 白名单恢复后改回直连：给本脚本加 -UseDirect 开关（见文件头说明）'
    # 故障注入开关（自测用，默认不触发）：SHANDI_FETCH_SHIP_FAIL=1 → 模拟服务器通道抓取失败
    if ($env:SHANDI_FETCH_SHIP_FAIL -eq '1') {
        Write-Host '[fault-inject] SHANDI_FETCH_SHIP_FAIL=1 → 模拟服务器通道抓取失败'
        Write-Host '[FETCH_FAILED] 领星抓取失败（故障注入）：shipments.json 未更新，本轮判失败'
        exit 3
    }
    if (-not (Get-ShipFromServer $OutDir 'server')) {
        Write-Host '[FETCH_FAILED] 服务器通道失败：shipments.json 未更新，本轮判失败（退出码 3）'
        exit 3
    }
    exit 0
}

# ============ 直连分支（-UseDirect 才走；失败仍回落服务器） ============
Write-Host '[mode] 直连分支（-UseDirect）：先直连领星，失败自动回落服务器通道'
# 凭据「用的时候才取」：默认服务器通道本机不需要凭据，
#   只有直连分支真要调领星时才取值，取不到就明确报错退出（绝不拿空值调接口）。
$cred = Get-LxCredential
if (-not $cred) {
    Write-Host '[MISSING_CREDENTIALS] 缺少领星凭据：请设置 LX_APP_ID / LX_APP_SECRET 或 .env.local'
    exit 3
}
$script:APP_ID = $cred.AppId
$script:APP_SECRET = $cred.AppSecret
Write-Host ('[credential] 领星凭据来源: ' + $cred.Source)
try {
    $token = Get-LxToken
    $sl = Invoke-Lx $token '/erp/sc/data/seller/lists' @{}
    $sids = (@($sl.data) | ForEach-Object { $_.sid }) -join ','
    Write-Host ('店铺 sid: ' + $sids)

    $end = (Get-Date).AddDays(1).ToString('yyyy-MM-dd')
    $start = (Get-Date).AddDays(-$Days).ToString('yyyy-MM-dd')
    Write-Host ("出库明细窗口 $start ~ $end")

    $all = New-Object System.Collections.ArrayList
    $offset = 0
    $total = $null
    while ($true) {
        $r = Invoke-Lx $token '/erp/sc/data/fba_report/shipmentList' @{ sid = $sids; start_date = $start; end_date = $end; offset = $offset; length = 200 }
        if ($r.code -ne 0 -and $r.code -ne '0') { throw ("shipmentList -> code=" + $r.code + ' ' + $r.message) }
        $list = @($r.data.list)
        if ($null -eq $total) { $total = $r.data.total; Write-Host ('total=' + $total) }
        if ($list.Count -eq 0) { break }
        foreach ($x in $list) { [void]$all.Add($x) }
        Write-Host ('fetched=' + $all.Count)
        if ($total -and $all.Count -ge $total) { break }
        if ($all.Count -ge 20000) { break }
        $offset = $all.Count
    }
    Write-Host ('shipments=' + $all.Count)
    [System.IO.File]::WriteAllText((Join-Path $OutDir 'shipments.json'), ($all | ConvertTo-Json -Depth 30), (New-Object System.Text.UTF8Encoding($false)))
    Write-Host ('saved ' + (Join-Path $OutDir 'shipments.json'))
}
catch {
    Write-Host ('[direct] 直连领星失败: ' + $_.Exception.Message)
    if (-not (Get-ShipFromServer $OutDir 'fallback')) {
        Write-Host ('[FETCH_FAILED] 领星直连与服务器通道均失败（本轮判失败，退出码 3）: ' + $_.Exception.Message)
        exit 3
    }
}
