# -*- coding: utf-8 -*-
"""归档 FBA 库龄快照（每周一份实测值）

FIFO 反推的历史库龄有误差（老库龄约 +4%），而**实测快照 100% 准确**。
所以每次构建都把当天的 FBA 库龄按 SPU 存一份，攒够几周后，
趋势序列里的实测点会覆盖推算点 —— 历史越往后越准。

输出：wh_hist/fba/YYYYMMDD.json
  { "date": "...", "shops": { sid: { SPU: [可售,总双数,老库龄,0-90,91-180,181-270,271-365,365+] } } }

2026-11-02 口径统一（本脚本之前与 build_wh_snapshot.py / build_age_spu.py 不一致，
  导致同一批货算出两个数：趋势最新周与页面库龄条差 3~5 双/段）：
  ① 过滤 NZ_KEYS —— 只有「有库存动作」的行才算数（与库龄条同一把尺子）；
     之前不过滤，把「库龄有值但数量全为 0」的残留行也算进去了。
  ② SPU 键三级兜底 sku → msku → seller_sku —— 之前只用 sku/msku，
     把 sku 和 msku 都为空、只有 seller_sku 的 22 行整个丢掉（多为 Amazon.Found.* 占位货）。
  ③ Amazon.Found.* 占位货统一归「无款号」—— 与 build_age_spu.py 一致，
     否则它既不计入任何款号、也无处可归，段总数与库龄条对不上。
"""
import datetime
import io
import json
import os
import sys
from collections import defaultdict

try:
    sys.stdout.reconfigure(encoding="utf-8")   # 宿主 python3.6 没有这个 API，容器里才有
except AttributeError:
    pass
BASE = os.path.dirname(os.path.abspath(__file__))
INV = os.path.join(BASE, "wh_raw", "fba_inventory.json")
OUTDIR = os.path.join(BASE, "wh_hist", "fba")

AGE_FIELDS = ("inv_age_0_to_90_days", "inv_age_91_to_180_days",
              "inv_age_181_to_270_days", "inv_age_271_to_365_days",
              "inv_age_365_plus_days")
# 与 build_wh_snapshot.py / build_age_spu.py 同一把尺子：只有「有库存动作」的行算数
NZ_KEYS = ("total", "available_total", "afn_fulfillable_quantity", "afn_reserved_quantity",
           "afn_unsellable_quantity", "reserved_customerorders", "quantity", "stock_up_num",
           "afn_inbound_working_quantity", "afn_inbound_shipped_quantity",
           "afn_inbound_receiving_quantity", "afn_researching_quantity",
           "reserved_fc_transfers", "reserved_fc_processing")


def num(v):
    try:
        f = float(v)
        return f if f == f and f not in (float("inf"), float("-inf")) else 0.0
    except Exception:
        return 0.0


def main(date_str=None, outdir=None):
    rows = json.load(io.open(INV, encoding="utf-8"))["rows"]
    agg = defaultdict(lambda: defaultdict(lambda: [0.0] * 8))
    allkeys = set()          # 全量（店铺, 款号），含库存全为 0 的款号
    n_skip_nz = 0
    n_skip_spu = 0
    n_nosku = 0
    for r in rows:
        # ② SPU 键三级兜底：sku → msku → seller_sku（先解析款号，再判库存动作）
        sku = str(r.get("sku") or "").strip()
        if not sku:
            sku = str(r.get("msku") or "").strip()
        if not sku:
            sku = str(r.get("seller_sku") or "").strip()
        if not sku:
            n_nosku += 1
            continue
        spu = sku.split("-")[0]
        # ③ 亚马逊占位货归「无款号」（与 build_age_spu.py 一致）
        if not spu or spu.upper().startswith("AMAZON.FOUND"):
            spu = "无款号"
        # 2026-12-09 主管定：全量归档 —— 没有库存动作的款号也登记成 0，
        # 否则款号一卖空就从快照里消失，页面那条「实际库存」线从此断掉（391 个款号只剩 85 个）。
        allkeys.add((str(r.get("sid")), spu))
        # ① 与库龄条同一把尺子：有库存动作的行才算数（0 库存行只登记款号、不加任何数）
        if not any(num(r.get(k)) > 0 for k in NZ_KEYS):
            n_skip_nz += 1
            continue
        a = agg[str(r.get("sid"))][spu]
        a[0] += num(r.get("afn_fulfillable_quantity"))          # 可售
        a[1] += num(r.get("total"))                             # 总库存
        for i, f in enumerate(AGE_FIELDS):
            a[3 + i] += num(r.get(f))
        a[2] = a[6] + a[7]                                     # 老库龄 271+
    for sid, spu in allkeys:
        agg[sid].setdefault(spu, [0.0] * 8)
    shops = {}
    for sid, d in agg.items():
        shops[sid] = {spu: [round(x, 1) for x in v] for spu, v in d.items()}

    # 2026-12-09 数据维护：允许调用方指定数据日与输出目录（日终 23:59 快照用），
    # 不带参数时行为与原来完全一致（夜链 01:30 归档当天）。
    today = date_str or datetime.date.today().isoformat()
    out = outdir or OUTDIR
    if not os.path.isdir(out):
        os.makedirs(out)
    path = os.path.join(out, today + ".json")
    io.open(path, "w", encoding="utf-8").write(
        json.dumps({"date": today, "shops": shops}, ensure_ascii=False, separators=(",", ":")))
    n = sum(len(v) for v in shops.values())
    old = len([f for f in os.listdir(out) if f.endswith(".json")])
    print("归档 %s：%d 店 / %d 个 SPU（全量，含 0 库存款号）→ %s（已有 %d 份快照）"
          % (today, len(shops), n, os.path.basename(path), old))
    print("   零库存行只登记款号：%d 行 / 无任何 SKU 标识 %d 行" % (n_skip_nz, n_nosku))
    return 0


SKU_OUTDIR = os.path.join(BASE, "wh_hist", "fba", "eod_sku")


def main_sku(date_str=None, outdir=None):
    """2026-12-15 小丁定：同一次抓取、同一个 fba_inventory.json 里派生 SKU 级明细，
    另存 wh_hist/fba/eod_sku/<日期>.json —— 不碰 eod/ 里已有的 SPU 级文件、不再打第二遍领星接口。

    输出：{"date":"...","shops":{sid:{SPU:{SKU:[可售,总双数,老库龄,0-90,91-180,181-270,271-365,365+]}}}}
      · 8 个指标的顺序与口径与 SPU 级完全一致（同一把尺子：NZ_KEYS 过滤 + AGE_FIELDS 累加）
      · SKU 键＝完整 sku（三级兜底 sku → msku → seller_sku），与页面 __P2FCSKU 的键同格式
      · 全量登记：零库存 SKU 也写 [0]*8，否则 SKU 一卖空就从历史里消失、页面那条线断掉
    """
    rows = json.load(io.open(INV, encoding="utf-8"))["rows"]
    agg = defaultdict(lambda: defaultdict(lambda: defaultdict(lambda: [0.0] * 8)))
    allkeys = set()
    n_skip_nz = 0
    n_nosku = 0
    for r in rows:
        sku = str(r.get("sku") or "").strip()
        if not sku:
            sku = str(r.get("msku") or "").strip()
        if not sku:
            sku = str(r.get("seller_sku") or "").strip()
        if not sku:
            n_nosku += 1
            continue
        spu = sku.split("-")[0]
        if not spu or spu.upper().startswith("AMAZON.FOUND"):
            spu = "无款号"
        sid = str(r.get("sid"))
        allkeys.add((sid, spu, sku))
        if not any(num(r.get(k)) > 0 for k in NZ_KEYS):
            n_skip_nz += 1
            continue
        a = agg[sid][spu][sku]
        a[0] += num(r.get("afn_fulfillable_quantity"))          # 可售（页面实际库存线取 [0]）
        a[1] += num(r.get("total"))                             # 总库存
        for i, f in enumerate(AGE_FIELDS):
            a[3 + i] += num(r.get(f))
        a[2] = a[6] + a[7]                                     # 老库龄 271+
    for sid, spu, sku in sorted(allkeys):
        agg[sid][spu].setdefault(sku, [0.0] * 8)
    shops = {}
    for sid, spu_map in agg.items():
        shops[sid] = {spu: {sku: [round(x, 1) for x in v] for sku, v in sku_map.items()}
                      for spu, sku_map in spu_map.items()}

    today = date_str or datetime.date.today().isoformat()
    out = outdir or SKU_OUTDIR
    if not os.path.isdir(out):
        os.makedirs(out)
    path = os.path.join(out, today + ".json")
    io.open(path, "w", encoding="utf-8").write(
        json.dumps({"date": today, "shops": shops}, ensure_ascii=False, separators=(",", ":")))
    n_sku = sum(len(s) for m in shops.values() for s in m.values())
    n_spu = sum(len(m) for m in shops.values())
    old = len([f for f in os.listdir(out) if f.endswith(".json")])
    print("SKU 归档 %s：%d 店 / %d 个 SPU / %d 个 SKU（全量）→ %s（已有 %d 份）"
          % (today, len(shops), n_spu, n_sku, os.path.basename(path), old))
    print("   零库存行只登记 SKU：%d 行 / 无任何 SKU 标识 %d 行" % (n_skip_nz, n_nosku))
    return 0


if __name__ == "__main__":
    sys.exit(main())
