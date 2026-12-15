# -*- coding: utf-8 -*-
"""FBA 库存 · 日终快照（23:59）

小丁 2026-12-09 定：实际库存按「日终」计算 —— 每天 23:59 抓一次，作为那一天的库存；
当天不到 23:59 不画当天的点。

与 01:30 夜链的分工（两份都保留，互不覆盖）：
  · 01:30 夜链 server_chain.py 抓 asof=昨天 的收口数据 → wh_hist/fba/<日期>.json
  · 本脚本 23:59 抓当天收盘的 FBA 明细 → wh_hist/fba/eod/<日期>.json
  · 消费侧（gen_ledger_daily / gen_p2_daily）优先读 eod/，没有才回落普通目录

用法：
  python3 snapshot_fba_eod.py                                   # 抓今天收盘 → eod/<今天>.json
  python3 snapshot_fba_eod.py --date 2026-12-08 --outdir /tmp/x  # 补跑/试跑，写指定目录
"""
import argparse
import datetime
import os
import shutil
import sys
import tempfile

try:
    sys.stdout.reconfigure(encoding='utf-8')   # 宿主 python3.6 没有，容器里有
except AttributeError:
    pass

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
sys.path.insert(0, '/opt/shandi-fba')
EOD_DIR = os.path.join(BASE, 'wh_hist', 'fba', 'eod')
SKU_EOD_DIR = os.path.join(BASE, 'wh_hist', 'fba', 'eod_sku')


def log(m):
    print('[%s] %s' % (datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'), m))
    sys.stdout.flush()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--date', default='', help='数据日（默认=运行当天）')
    ap.add_argument('--outdir', default='', help='输出目录（默认 wh_hist/fba/eod）')
    ap.add_argument('--sku-outdir', default='',
                    help='SKU 级明细目录（默认 wh_hist/fba/eod_sku；给了 --outdir 时默认 <outdir>/eod_sku，试跑不碰正式目录）')
    ap.add_argument('--only-if-missing', action='store_true',
                    help='目标文件已存在就秒退（给凌晨兜底任务用，避免重复抓接口）')
    a = ap.parse_args()
    if a.date == 'yesterday':   # 给 00:10 兜底任务用：目标日=昨天，cron 里就不用写 % 格式化
        data_day = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
    else:
        data_day = a.date or datetime.date.today().isoformat()
    outdir = a.outdir or EOD_DIR
    if a.sku_outdir:
        sku_outdir = a.sku_outdir
    elif a.outdir:
        sku_outdir = os.path.join(a.outdir, 'eod_sku')   # 试跑：跟着 --outdir 走，绝不碰正式目录
    else:
        sku_outdir = SKU_EOD_DIR
    dst0 = os.path.join(outdir, data_day + '.json')
    if a.only_if_missing and os.path.exists(dst0):
        log('已存在 %s，跳过（兜底任务无需抓取）' % dst0)
        return 0
    log('日终快照开始 data_day=%s outdir=%s%s' % (data_day, outdir, ' [backfill]' if a.only_if_missing else ''))
    import lx_fetch as L
    app_id, app_secret = L.load_creds()
    token = L.get_token(app_id, app_secret)
    tmp = tempfile.mkdtemp(prefix='fba_eod_')
    try:
        L.fetch_wh((token, app_id), tmp)      # 写 tmp/fba_inventory.json，不碰 wh_raw/
        inv = os.path.join(tmp, 'fba_inventory.json')
        if not os.path.exists(inv):
            log('ERR 没抓到 fba_inventory.json，放弃（不写任何文件）')
            return 3
        import archive_wh_snapshot as A
        A.INV = inv
        A.main(date_str=data_day, outdir=outdir)
        # 2026-12-15 小丁定：同一次抓取的同一份 fba_inventory，再派生一份 SKU 级明细
        try:
            A.main_sku(date_str=data_day, outdir=sku_outdir)
        except Exception as se:
            log('WARN SKU 级归档失败（SPU 级已落盘）：%s: %s' % (type(se).__name__, se))
        dst = os.path.join(outdir, data_day + '.json')
        if not os.path.exists(dst):
            log('ERR 归档后找不到 %s' % dst)
            return 3
        log('OK 日终快照 -> %s (%d B)' % (dst, os.path.getsize(dst)))
        return 0
    except Exception as e:
        log('ERR %s: %s' % (type(e).__name__, e))
        return 3
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    sys.exit(main())