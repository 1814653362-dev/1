# -*- coding: utf-8 -*-
"""build_p2skuhist.py -- 生成 window.__P2SKUHIST 数据块并注入 shandi-v5/index.html

2026-12-15 小丁定：SPU 细分到 SKU 后库存预测图只剩安全线和标记，实际库存线/预测线都没了。
根因两条：① 日终快照只归档到款号（SKU 级从未落盘）；② 页面 r53 加了 __P2SKUHIST 读取，
但线上从没有过数据赋值。本脚本负责②的数据块。

数据源：wh_hist/fba/eod_sku/<日期>.json（snapshot_fba_eod.py 23:59 派生，同一次抓取）
格式：  { "d": ["2026-12-15", ...], "s": { 店: { 款号: { SKU: [逐日可售, 与 d 等长] } } } }
取值：  arr[0] = 可售（与 __LEDGERDAILY 实际库存线同一口径，gen_ledger_daily.py 用的也是 arr[0]）
缺天：  写 null —— 页面 skuHistPts 跳过 null，缺天断段、不补 0、不插值

幂等：
  · 数据块用 /*r58-p2skuhist:START*/ ... /*r58-p2skuhist:END*/ 包裹；重跑先删旧块再插,
    产物字节只由 eod_sku 数据决定（键按字典序遍历、日期升序），同输入同字节。
  · 锚点 window.__SHIPSHOPS 缺失 → [MISS] 退出 0，一个字节都不写。

用法：
  python3 build_p2skuhist.py                                   # 正式：读 wh_hist/fba/eod_sku 写 shandi-v5/index.html
  python3 build_p2skuhist.py --dir /tmp/eod_sku --dry-run      # 试跑：只打印统计，不写盘
  python3 build_p2skuhist.py --date 2026-12-14                 # 限定只读到某天（含）
"""
import argparse
import glob
import io
import json
import os
import re
import sys

try:
    sys.stdout.reconfigure(encoding='utf-8')
except AttributeError:
    pass

BASE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_INDEX = os.path.join(BASE, 'shandi-v5', 'index.html')
DEFAULT_DIR = os.path.join(BASE, 'wh_hist', 'fba', 'eod_sku')
MARK_S = '/*r58-p2skuhist:START*/'
MARK_E = '/*r58-p2skuhist:END*/'
ANCHOR = 'window.__SHIPSHOPS'
DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')


def log(m):
    print(m)
    sys.stdout.flush()


def build(dirpath, days=30, until=''):
    files = sorted(glob.glob(os.path.join(dirpath, '*.json')))
    if not files:
        return None, 0, 0, []
    per = {}
    for fp in files:
        try:
            obj = json.load(io.open(fp, encoding='utf-8'))
        except Exception as e:
            log('  跳过损坏文件 %s: %s' % (os.path.basename(fp), e))
            continue
        d = str(obj.get('date') or os.path.basename(fp)[:-5])
        if not DATE_RE.match(d):
            continue
        if until and d > until:
            continue
        per[d] = obj.get('shops') or {}
    dates = sorted(per)
    if not dates:
        return None, 0, 0, []
    if days and len(dates) > days:
        dates = dates[-days:]
    # 收集全部键（缺天的 SKU 也要占位，否则历史 SKU 会整条消失）
    s = {}
    for d in dates:
        for sid, spu_map in (per.get(d) or {}).items():
            for spu, sku_map in spu_map.items():
                for sku in sku_map:
                    s.setdefault(sid, {}).setdefault(spu, {}).setdefault(sku, None)
    n_all = 0
    for sid, spu_map in s.items():
        for spu, sku_map in spu_map.items():
            for sku in list(sku_map):
                col = []
                for d in dates:
                    arr = (((per.get(d) or {}).get(sid) or {}).get(spu) or {}).get(sku)
                    v = None
                    if isinstance(arr, list) and arr:
                        try:
                            v = int(round(float(arr[0] or 0)))
                        except Exception:
                            v = None
                    col.append(v)
                n_all += 1
                sku_map[sku] = col
    # 去掉整段全 null 的 SKU（从未真正归档过的），压缩体积
    n_drop = 0
    for sid, spu_map in list(s.items()):
        for spu, sku_map in list(spu_map.items()):
            for sku, col in list(sku_map.items()):
                if all(v is None for v in col):
                    del sku_map[sku]
                    n_drop += 1
            if not sku_map:
                del spu_map[spu]
        if not spu_map:
            del s[sid]
    n_sku = sum(len(m) for a in s.values() for m in a.values())
    first = dates[0]
    first_rows = 0
    for sid, spu_map in (per.get(first) or {}).items():
        for spu, sku_map in spu_map.items():
            first_rows += len(sku_map)
    return {'d': dates, 's': s}, n_sku, first_rows, dates


def inject(idx, block_js):
    raw = io.open(idx, encoding='utf-8', newline='').read()   # newline='' 必须保留原始 CRLF，否则会把全文件转成 LF、连带让 r57 等用 \r\n 做锚点的补丁在夜链重建时 MISS
    nl = '\r\n' if '\r\n' in raw[:4000] else '\n'
    lines = raw.split(nl)
    out = []
    inside = False
    for ln in lines:
        if MARK_S in ln:
            inside = True
            continue
        if MARK_E in ln:
            inside = False
            continue
        if not inside:
            out.append(ln)
    ai = None
    for i, ln in enumerate(out):
        if ln.lstrip().startswith(ANCHOR):
            ai = i
    if ai is None:
        return None
    out[ai + 1:ai + 1] = [MARK_S, '  ' + block_js, MARK_E]
    return nl.join(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--index', default=DEFAULT_INDEX)
    ap.add_argument('--dir', default=DEFAULT_DIR)
    ap.add_argument('--days', type=int, default=30, help='只保留最近 N 天（默认 30，与页面实际库存回看一致）')
    ap.add_argument('--until', default='', help='只读到某天（含），格式 YYYY-MM-DD')
    ap.add_argument('--dry-run', action='store_true', help='只打印统计，不写盘')
    a = ap.parse_args()
    block, n_sku, first_rows, dates = build(a.dir, a.days, a.until)
    if block is None:
        log('[MISS] %s 下没有可用的 eod_sku 文件，一个字节都不写' % a.dir)
        return 0
    js = 'window.__P2SKUHIST = ' + json.dumps(block, ensure_ascii=False, separators=(',', ':')) + ';'
    log('数据块：%d 天（%s .. %s）/ %d 个 SKU / 首日(%s) %d 行 / 正文 %d B'
        % (len(dates), dates[0], dates[-1], n_sku, dates[0], first_rows, len(js)))
    if a.dry_run:
        log('[dry-run] 不写盘')
        return 0
    if not os.path.exists(a.index):
        log('[MISS] 找不到 %s，一个字节都不写' % a.index)
        return 0
    new = inject(a.index, js)
    if new is None:
        log('[MISS] 锚点 %s 缺失，一个字节都不写' % ANCHOR)
        return 0
    old = io.open(a.index, encoding='utf-8', newline='').read()
    if new == old:
        log('[skip] 数据块已是最新，字节不变')
        return 0
    io.open(a.index, 'w', encoding='utf-8', newline='').write(new)
    log('[OK] 注入完成：%d B -> %d B' % (len(old.encode('utf-8')), len(new.encode('utf-8'))))
    return 0


if __name__ == '__main__':
    sys.exit(main())
