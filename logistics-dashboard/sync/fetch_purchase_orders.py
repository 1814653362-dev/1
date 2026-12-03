# -*- coding: utf-8 -*-
"""拉领星采购单列表（purchaseOrderList）并落盘。
用于「最近3批已到货采购单的采购单价」。

接口：POST /erp/sc/routing/data/local_inventory/purchaseOrderList
参数：start_date/end_date（必填，双闭区间）、search_field_time(create_time)、
      order_sn[]、custom_order_sn[]、purchase_type、offset、length(≤500)
返回：data[] 采购单，含 status_shipped(1未到货/2部分到货/3全部到货)、
      item_list[]（sku/msku/spu/spu_name/price 含税单价/quantity_real/
      quantity_entry 到货入库量/quantity_receive 待到货量/first_receive_time…）
"""
import base64, hashlib, io, json, os, sys, time, urllib.parse, urllib.request

sys.stdout.reconfigure(encoding="utf-8")
from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

BASE = os.path.dirname(os.path.abspath(__file__))
APP_ID = None
APP_SECRET = None
# ==== ENV-CRED-BEGIN ====
# ★ 2026-11-25 凭据去明文（主管派单）：appId/appSecret 不再硬编码在脚本里。
#   取值优先级：① 进程环境变量 LX_APP_ID / LX_APP_SECRET
#              ② 本地 .env.local（LINGXING_APP_ID / LINGXING_APP_SECRET）：
#                 D:\丁志浩minimax\杉迪物流系统\.env.local
#                 D:\丁志浩minimax\供应链工厂送货仓库收货\.env.local
#   两个来源都取不到 → 明确报错退出（exit 4），绝不用空值继续调业务接口。
OFFICE_ENV_FILES = [r'D:\丁志浩minimax\杉迪物流系统\.env.local',
                    r'D:\丁志浩minimax\供应链工厂送货仓库收货\.env.local']


def read_env(path):
    d = {}
    try:
        fh = io.open(path, encoding='utf-8', errors='ignore')
    except Exception:
        return d
    try:
        for line in fh:
            s = line.strip()
            if not s or s.startswith('#') or '=' not in s:
                continue
            k, v = s.split('=', 1)
            d[k.strip()] = v.strip().strip('"').strip(chr(39))
    finally:
        fh.close()
    return d


def load_creds():
    """读领星凭据：环境变量优先，其次本地 .env.local。成功返回 True。"""
    global APP_ID, APP_SECRET
    app_id = (os.environ.get('LX_APP_ID') or '').strip()
    app_secret = (os.environ.get('LX_APP_SECRET') or '').strip()
    if not (app_id and app_secret):
        merged = {}
        for p in OFFICE_ENV_FILES:
            merged.update(read_env(p))
        if not app_id:
            app_id = (merged.get('LINGXING_APP_ID') or merged.get('LX_APP_ID') or '').strip()
        if not app_secret:
            app_secret = (merged.get('LINGXING_APP_SECRET') or merged.get('LX_APP_SECRET') or '').strip()
    if app_id.startswith('__') or app_secret.startswith('__'):
        app_id = app_secret = ''
    if not (app_id and app_secret):
        print('[MISSING_CREDENTIALS] 缺少领星凭据：请设置 LX_APP_ID / LX_APP_SECRET 或 .env.local',
              file=sys.stderr)
        return False
    APP_ID, APP_SECRET = app_id, app_secret
    return True
# ==== ENV-CRED-END ====
API = "https://openapi.lingxing.com"
EP = "/erp/sc/routing/data/local_inventory/purchaseOrderList"
OUT = os.path.join(BASE, "wh_raw", "purchase_orders.json")

MONTHS_BACK = int(sys.argv[1]) if len(sys.argv) > 1 else 9


def _md5_upper(s):
    return hashlib.md5(s.encode("utf-8")).hexdigest().upper()


def _aes_ecb_b64(plain, key):
    pad = padding.PKCS7(128).padder()
    data = pad.update(plain.encode("utf-8")) + pad.finalize()
    c = Cipher(algorithms.AES(key.encode("utf-8")), modes.ECB()).encryptor()
    return base64.b64encode(c.update(data) + c.finalize()).decode("ascii")


def get_token():
    body = urllib.parse.urlencode({"appId": APP_ID, "appSecret": APP_SECRET})
    req = urllib.request.Request(API + "/api/auth-server/oauth/access-token", data=body.encode("utf-8"),
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))["data"]["access_token"]


def call(token, params, tries=4):
    ts = str(int(time.time()))
    sp = dict(params)
    sp["access_token"] = token
    sp["app_key"] = APP_ID
    sp["timestamp"] = ts
    raw = "&".join("%s=%s" % (k, sp[k]) for k in sorted(sp.keys()))
    sign = _aes_ecb_b64(_md5_upper(raw), APP_ID)
    qs = urllib.parse.urlencode({"access_token": token, "app_key": APP_ID, "timestamp": ts, "sign": sign})
    data = json.dumps(params, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(API + EP + "?" + qs, data=data, headers={"Content-Type": "application/json"})
    last = None
    for i in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                out = json.loads(r.read().decode("utf-8"))
            if str(out.get("code")) == "103":
                time.sleep(3 * (i + 1))
                last = "rate-limited"
                continue
            return out
        except Exception as e:
            last = "%s: %s" % (type(e).__name__, e)
            time.sleep(3 * (i + 1))
    raise RuntimeError("接口连续失败: %s" % last)


if not load_creds():
    raise SystemExit(4)

tok = get_token()
print("token OK")

import datetime
today = datetime.date.today()
start = (today.replace(day=1) - datetime.timedelta(days=1)).replace(day=1)
for _ in range(MONTHS_BACK - 1):
    start = (start - datetime.timedelta(days=1)).replace(day=1)
end = today
print("窗口: %s ~ %s (create_time)" % (start, end))

allrows = []
total = None
offset = 0
while True:
    r = call(tok, {"search_field_time": "create_time",
                   "start_date": start.isoformat(), "end_date": end.isoformat(),
                   "offset": offset, "length": 500})
    if str(r.get("code")) not in ("0", "0.0"):
        print("ERR", r.get("code"), r.get("message"))
        raise SystemExit(1)
    if total is None:
        total = r.get("total")
        print("total =", total)
    rows = r.get("data") or []
    if not rows:
        break
    allrows.extend(rows)
    print("  fetched", len(allrows))
    if total is not None and len(allrows) >= total:
        break
    offset = len(allrows)
    if len(allrows) > 40000:
        break
    time.sleep(0.3)

print("rows =", len(allrows))
if allrows:
    print("keys =", ",".join(sorted(allrows[0].keys())))
    it = (allrows[0].get("item_list") or [{}])[0]
    print("item keys =", ",".join(sorted(it.keys())))
    print("sample =", json.dumps(allrows[0], ensure_ascii=False)[:1200])

io.open(OUT, "w", encoding="utf-8", newline="").write(json.dumps(allrows, ensure_ascii=False))
print("saved ->", OUT, os.path.getsize(OUT), "bytes")
