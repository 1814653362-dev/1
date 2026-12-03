# -*- coding: utf-8 -*-
"""build_age_report.py —— 单店「库龄库存报告」（1店-MUSSHOE-US / sid=13120）

输出：
  shandi-v5/age_report_1shop.html   一页自包含 HTML（纯 SVG，无外部依赖）
  data/age_report_1shop.json         底层数据（便于复核）

口径（与页面同尺子，报告里只出数字）：
  · 当前库存 / 五段库龄 / 可售：wh_raw/fba_inventory.json，nzF 过滤 + SPU 键
    sku→msku→seller_sku 三级兜底 + Amazon.Found.* 归「无款号」
    —— 与 build_wh_snapshot.py / build_age_spu.py 同一把尺子，
    店级五段之和必须等于页面库龄条 __WH.fba.shops[].summary.age
  · 动销：wh_raw/ledger_events.json，逐日 cShip 出库双数（FBA 库位 location=US），
    窗口以分类账最后一天为终点（近 30 天 / 近 90 天）；不减退货
    （退货退回来会自动进下周可售库存，再减退货等于重复扣）
  · 库龄变化：shandi-v5/trend.json 的店级 13 周 SPU 序列（本周 / −1 周 / −2 周）
  · 在途：shandi-v5/records.json 主表（FBA 货件号形态合规 + 未入仓 + 无送达日期），
    件数按 records.sku 的「已发货」落到 SPU
  · 到货日：送达日期（实际）→ 到港日期 + 地区落地天数（估算）→
    发货日期 + 地区落地天数 + 15 天（估算，主表无船期/到港时）
"""
import io
import json
import os
import re
import datetime
import collections

import fba_spu_map as fsm
from decimal import Decimal, ROUND_HALF_UP

BASE = os.path.dirname(os.path.abspath(__file__))
SID = "13120"          # 当前构建的店（多店循环时被覆盖）
SHOP = "1店-MUSSHOE-US"
# 5 个 FBA 店：sid / 店名 / 产物文件后缀
# （2026-11-05 小丁要求：把「库龄库存报告」同步到其他店铺）
REPORT_SHOPS = [
    ("13120", "1店-MUSSHOE-US", "1shop"),
    ("6574",  "3店-SANDIEX-US", "3shop"),
    ("13306", "4店-彬郁-US",  "4shop"),
    ("18538", "新店-家具-US", "newshop"),
    ("16907", "jdetc_碗具-US", "jdetc"),
]

NZ_KEYS = ["total", "available_total", "afn_fulfillable_quantity", "afn_reserved_quantity",
            "afn_unsellable_quantity", "reserved_customerorders", "quantity", "stock_up_num",
            "afn_inbound_working_quantity", "afn_inbound_shipped_quantity",
            "afn_inbound_receiving_quantity", "afn_researching_quantity",
            "reserved_fc_transfers", "reserved_fc_processing"]
AGE_FIELDS = ["inv_age_0_to_90_days", "inv_age_91_to_180_days", "inv_age_181_to_270_days",
              "inv_age_271_to_365_days", "inv_age_365_plus_days"]
BAND_LABELS = ["0-90天", "91-180天", "181-270天", "271-365天", "365天以上"]
BAND_COLORS = ["#cfd8e0", "#7cb6e6", "#f0b429", "#ef8080", "#c8102e"]
FBA_ID_RE = r"^FBA[A-Z0-9]{9}$"
ARRIVED = {"RECEIVING", "CLOSED", "DELIVERED"}
# 在途口径（小丁 2026-09-30 定的 ④ 卡片口径，报告 2026-11-04 统一到同一套）：
#   在途 = 货件状态仍是「在途」且发货日期 ≥ 2026-07-01。
#   「送达日期」在未关闭货件上只是计划到仓日，不能当已到仓依据（原先按它排除，会少算真在途货）。
IN_TRANSIT_STATES = {"SHIPPED", "IN_TRANSIT", "INTRANSIT", "WORKING", "READY_TO_SHIP",
                      "UNCONFIRMED", "待预约", "派送预约"}
TRANSIT_CUTOFF = "2026-07-01"
LAND_DAYS = {"us_west": 28, "us_central": 33, "us_east": 40, "unknown": 40}
DEPARTURE_DELAY = 15          # 开船等待 5 + 清关 3 + FBA 仓预约派送 7
FBA_LOCATION = "US"           # 分类账里 FBA 库位；CN = 国内仓（不属本店 FBA 动销）


# ---------------------------------------------------------------- 基础工具
def rd(rel):
    p = os.path.join(BASE, rel)
    if not os.path.exists(p):
        return None
    return json.load(io.open(p, encoding="utf-8"))


def rdt(rel):
    """读文本文件（共享 CSS / JS 等非 JSON 资源）。"""
    p = os.path.join(BASE, rel)
    if not os.path.exists(p):
        return None
    return io.open(p, encoding="utf-8").read()


def num(v):
    try:
        f = float(v)
    except Exception:
        return 0.0
    if f != f or f in (float("inf"), float("-inf")):
        return 0.0
    return f


def dparse(s):
    s = str(s or "").strip()
    if not s:
        return None
    s = s.replace("/", "-")
    try:
        return datetime.date.fromisoformat(s[:10])
    except Exception:
        return None


def dstr(d):
    return d.isoformat() if d else ""


def region_of(label):
    s = str(label or "").strip()
    if s.startswith("美西"):
        return "us_west"
    if s.startswith("美东"):
        return "us_east"
    if s.startswith("美中"):
        return "us_central"
    return "unknown"


def spu_of(sku):
    s = str(sku or "").strip()
    if not s:
        return ""
    spu = s.split("-")[0]
    if not spu or spu.upper().startswith("AMAZON.FOUND"):
        return "无款号"
    return spu


def r0(v):
    """四舍五入到整数（half-up，与前端 Math.round 一致）。
    银行家舍入会把 10,694.5 变成 10,694，页面上会跟前端对不上，这里统一 half-up。"""
    if v is None:
        return None
    try:
        return int(Decimal(repr(float(v))).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    except Exception:
        return int(round(v))


def fmt_n(v, dec=0):
    if v is None:
        return "—"
    if dec:
        return format(v, ",.%df" % dec)
    return "{:,.0f}".format(r0(v))


def fmt_days(v):
    if v is None:
        return "—"
    if v >= 999:
        return "999+"
    return "{:.0f}".format(v)


# ---------------------------------------------------------------- 1. 当前库存（页面口径）
def load_inventory():
    fba = rd("wh_raw/fba_inventory.json") or {}
    spus = {}
    sku2 = {}
    asin2spu = fsm.build_asin_map([r for r in (fba.get("rows") or [])
                                    if str(r.get("sid")) == SID])
    for r in (fba.get("rows") or []):
        if str(r.get("sid")) != SID:
            continue
        if not any(num(r.get(k)) > 0 for k in NZ_KEYS):
            continue
            # 款号：真实货号取不到（领星占位商品 Amazon.Found.*）时，按 (店, ASIN)
        # 归到同 ASIN 正常行的款号；实在归不上才叫「无款号」（2026-11-05 小丁提的口径）
        spu = fsm.row_spu(r, asin2spu) or "无款号"
        if not spu:
            continue
        e = spus.setdefault(spu, {"spu": spu, "bands": [0.0] * 5, "avail": 0.0, "total": 0.0,
                                  "skuRows": 0, "skuIds": set()})
        e["avail"] += num(r.get("afn_fulfillable_quantity"))
        e["total"] += num(r.get("total"))
        ages = [num(r.get(f)) for f in AGE_FIELDS]
        if sum(ages) > 0:
            for i, v in enumerate(ages):
                if v > 0:
                    e["bands"][i] += v
        e["skuRows"] += 1
        for k in ("msku", "sku", "seller_sku"):
            v = str(r.get(k) or "").strip().upper()
            if v:
                sku2.setdefault(v, spu)
                e["skuIds"].add(v)
    for e in spus.values():
        e["skuIds"] = sorted(e["skuIds"])
    return spus, sku2


# ---------------------------------------------------------------- 2. 动销（分类账）
def load_movement(sku2spu):
    led = rd("wh_raw/ledger_events.json") or {}
    days = led.get("days") or {}
    if not days:
        return {}, None, 0
    dlist = sorted(days.keys())
    last = dlist[-1]
    last_d = datetime.date.fromisoformat(last)
    win30 = (last_d - datetime.timedelta(days=29)).isoformat()
    win90 = (last_d - datetime.timedelta(days=89)).isoformat()

    per_spu = collections.defaultdict(lambda: {"d30_ship": 0.0, "d30_ret": 0.0,
                                               "d90_ship": 0.0, "d90_ret": 0.0})
    unmatched = 0
    cn_excluded = 0
    for d, m in days.items():
        for key, arr in m.items():
            parts = key.split("|")
            if len(parts) < 3:
                continue
            msku, _spec, loc = parts[0].strip(), parts[1], parts[2].strip()
            if loc != FBA_LOCATION:
                cn_excluded += 1
                continue
            spu = sku2spu.get(msku.upper())
            if not spu:
                unmatched += 1
                continue
            ship = -num(arr[3]) if len(arr) > 3 else 0.0     # cShip：出库记为负数，取绝对值
            ret = num(arr[4]) if len(arr) > 4 else 0.0       # cRet：退货为正
            if ship <= 0:
                ship = 0.0
            if ret <= 0:
                ret = 0.0
            if ship == 0 and ret == 0:
                continue
            e = per_spu[spu]
            if d >= win30:
                e["d30_ship"] += ship
                e["d30_ret"] += ret
            if d >= win90:
                e["d90_ship"] += ship
                e["d90_ret"] += ret
    return per_spu, {"asOf": last, "win30": [win30, last], "win90": [win90, last],
                     "unmatched": unmatched, "cnExcluded": cn_excluded}, last


# ---------------------------------------------------------------- 3. 库龄周序列
def load_trend():
    tr = rd("shandi-v5/trend.json") or {}
    sh = tr.get(SID) or {}
    weeks = sorted(sh.get("weeks") or [])
    spu = sh.get("spu") or {}

    def row_at(spu_name, w):
        rows = spu.get(spu_name)
        if not rows:
            return None
        if isinstance(rows, list):
            if w not in weeks:
                return None
            return rows[weeks.index(w)]
        return rows.get(w)

    return weeks, row_at


# ---------------------------------------------------------------- 4. 在途与到货日
def load_transit():
    rec = rd("shandi-v5/records.json") or {}
    main = rec.get("main") or []
    skus = rec.get("sku") or []
    today = datetime.date.today()

    ships = {}
    for r in main:
        fba = str(r.get("FBA货件号") or "").strip().upper()
        if not fba or not __import__("re").match(FBA_ID_RE, fba):
            continue
        st = str(r.get("货件状态") or "").strip().upper()
        deliver = str(r.get("送达日期") or "").strip()
        # ★ 2026-11-04 统一到小丁 9/30 定的 ④ 卡片口径：只有货件状态仍是「在途」才计入；
        #   送达日期在未关闭货件上只是计划到仓日，不能当已到仓依据（原先按它排除会少算真在途货）。
        if st not in IN_TRANSIT_STATES:
            continue                                   # 已入仓 / 已关闭 / 状态未知 → 不算在途
        if str(r.get("入仓日期") or "").strip() or str(r.get("仓库接收时间") or "").strip():
            continue                                   # 已实际入仓
        region = region_of(r.get("地区"))
        ship_d = dparse(r.get("发货日期"))
        eta_d = dparse(r.get("到港日期"))
        etd_d = dparse(r.get("船开日期"))
        if not ship_d or dstr(ship_d) < TRANSIT_CUTOFF:
            continue                                   # 更早月份的老订单不计入在途
        if deliver:
            arrive, how = dparse(deliver), "预计"
        elif eta_d:
            arrive, how = eta_d + datetime.timedelta(days=LAND_DAYS[region]), "估算"
        elif ship_d:
            arrive, how = ship_d + datetime.timedelta(days=LAND_DAYS[region] + DEPARTURE_DELAY), "估算"
        else:
            arrive, how = None, "无数据"
        ships[fba] = {"fba": fba, "qty": num(r.get("件数")), "region": region,
                      "ship": dstr(ship_d), "eta": dstr(eta_d), "etd": dstr(etd_d),
                      "arrive": dstr(arrive), "how": how, "status": st,
                      "month": str(r.get("月份") or "")}

    # 件数落到 SPU（records.sku 有货件级 SKU 明细与已发货件数）
    # ★ 2026-11-04 小丁纠正：在途必须按「货件发往哪个店」归属，不能按 SKU 在几个店有库存均分。
    #   事实源＝共享盘发货记录每行的「店铺」列（一票货只属一个店，1218 票零冲突）→ data/shipment_shop.json
    #   查不到店铺的货件才退回旧的「SKU 所属店均分」估算口径。
    idx = rd("shandi-v5/fba_sku_index.json") or {}
    sku_shops = idx.get("skuShops") or {}
    ship_shop = (rd("data/shipment_shop.json") or {}).get("ship") or {}
    per_spu = collections.defaultdict(lambda: {"qty": 0.0, "arrivals": [], "fbas": set(),
                                               "qtyRaw": 0.0, "qtySplit": 0.0})
    overdue_fbas = set()
    for s in skus:
        fba = str(s.get("货件单号") or "").strip().upper()
        sh = ships.get(fba)
        if not sh:
            continue
        sku = str(s.get("SKU") or "").strip() or str(s.get("_msku") or "").strip()
        spu = spu_of(sku)
        if not spu:
            continue
        q = num(s.get("已发货"))
        if q <= 0:
            continue
        sid_of = ship_shop.get(fba)
        if sid_of:
            if str(sid_of) != str(SID):
                continue                  # 这票货不是发往本店的，不进本店在途
            share = 1.0
        else:
            shops = sku_shops.get(sku.upper()) or sku_shops.get(sku) or []
            if SID not in shops:
                continue                  # 不是本店的货，不进本店在途
            share = 1.0 / len(shops) if len(shops) > 1 else 1.0
        e = per_spu[spu]
        e["qty"] += q * share
        e["qtyRaw"] += q
        if share < 1.0:
            e["qtySplit"] += q * share
        e["fbas"].add(fba)
        if sh["arrive"]:
            e["arrivals"].append((sh["arrive"], sh["how"], fba))
            if sh["arrive"] < dstr(today):
                overdue_fbas.add(fba)
    for e in per_spu.values():
        e["arrivals"] = sorted(e["arrivals"])
        e["fbas"] = sorted(e["fbas"])
    overdue = len(overdue_fbas)          # 只算本店在途的逾期货件（报告是单店口径，禁跨店合计）
    return ships, per_spu, today, overdue


# ---------------------------------------------------------------- 5. 判定与建议
# 合格判定线（2026-11-03 主管-小天转达小丁拍板，**既定标准，非建议**）：
#   合格 = 周转天数 ≤ 90 天 且 271天以上占比 < 5%（分母 = 库龄五段合计）
#   不满足按主因拆：周转偏慢（周转 > 90 天）/ 271天以上占比超线（占比 ≥ 5%）/ 两项都超
# 尾货（可售 < 20 双）与库龄库存 = 0 的款不参与合格判定，单列。
# 断货风险是另一维度（可售撑不到在途到货日），单列成标记，不混进合格判定。
TURN_LIMIT_DAYS = 90.0
OLD_LIMIT_PCT = 5.0
# 尾货线（2026-11-03 小丁拍板）：可售 < 20 双的款单列一档「尾货」，不进合格判定
# （2026-11-03 15:0x 小丁又定：默认不用「总库存」指标，改用 FBA 可售；
#   实测这两种口径在本店 53 个款上判定结果完全一致，差集 0，尾货档仍是 34 个）
TAIL_STOCK_LIMIT = 20.0


# 库龄占比目标（2026-11-05 小丁给的库存结构目标表）
#   0-90天 ≥ 80% ｜ 91-180天 ≤ 15% ｜ 181-365天 ≤ 5% ｜ 365天以上 = 0%
AGE_TARGET = {"r0": 80.0, "r1": 15.0, "r2": 5.0, "r3": 0.0}
# 一个款只落一档：按最老的一档超标归类（365天以上 → 181-365天 → 91-180天 → 0-90天）
JUDGE_PRIORITY = ["365天以上有货", "181-365天占比超线", "91-180天占比超线", "0-90天占比不足"]


def age_ratios(bands, stock):
    """该款四段库龄占比（分母＝该款在仓库龄库存＝五段合计）。"""
    if not stock or stock <= 0 or not bands:
        return None
    return {"r0": bands[0] / stock * 100.0,
            "r1": bands[1] / stock * 100.0,
            "r2": (bands[2] + bands[3]) / stock * 100.0,
            "r3": bands[4] / stock * 100.0}


def judge_ratio(rt):
    """按四个库龄占比目标判档，返回 (档位, 超标项列表)。"""
    if not rt:
        return "", []
    bad = []
    if rt["r0"] < AGE_TARGET["r0"]:
        bad.append("0-90天占比不足")
    if rt["r1"] > AGE_TARGET["r1"]:
        bad.append("91-180天占比超线")
    if rt["r2"] > AGE_TARGET["r2"]:
        bad.append("181-365天占比超线")
    if rt["r3"] > AGE_TARGET["r3"]:
        bad.append("365天以上有货")
    if not bad:
        return "合格", []
    for k in JUDGE_PRIORITY:
        if k in bad:
            return k, bad
    return "合格", bad


def is_risk(spu):
    """断货风险：已断货（可售 0 且近 30 天仍在卖），或可售撑不到在途预计到货日"""
    if spu["avail"] <= 0 and spu["move30"] > 0:
        return True
    if spu["coverDays"] is not None and spu["transitArriveDays"] is not None \
            and spu["coverDays"] < spu["transitArriveDays"]:
        return True
    return False


def advice(spu, jd, rt=None):
    """建议按四个库龄占比目标给：达标就维持，没达标就点名超标的那几段 + 该做什么。"""
    c = spu
    over = "（到货日估算已过期，货件状态未更新）" if c.get("transitOverdue") else ""
    tail = ""
    if c["transitQty"] > 0:
        tail = "；在途 %s 双将于 %s 到货" % (fmt_n(c["transitQty"]), c["transitArrive"] or "—")
    r = rt or {}

    def pct(k):
        v = r.get(k)
        return fmt_n(v, 1) if v is not None else "—"

    if not jd:
        if c.get("tail"):
            return "尾货：可售库存 %s 双、0-90天 %s%%（目标≥80%%），建议清货/降权重%s" % (
                fmt_n(c["avail"]), pct("r0"), tail)
        return "不参与判定；可售库存 %s 双，近30天出库 %s 双" % (
            fmt_n(c["avail"]), fmt_n(c["move30"]))
    if c["risk"]:
        return "断货风险：可售库存 %s 双只够 %s 天，%s 到货 %s 双，建议补单/催船%s" % (
            fmt_n(c["avail"]), fmt_days(c["coverDays"]), c["transitArrive"] or "—",
            fmt_n(c["transitQty"]), over)
    if jd == "合格":
        return "库龄达标：0-90天 %s%%、91-180天 %s%%、181-365天 %s%%、365天以上 %s%%，维持现有补货节奏%s" % (
            pct("r0"), pct("r1"), pct("r2"), pct("r3"), tail)
    items = []
    if r.get("r0") is not None and r["r0"] < AGE_TARGET["r0"]:
        items.append("0-90天 %s%%（目标≥80%%）" % pct("r0"))
    if r.get("r1") is not None and r["r1"] > AGE_TARGET["r1"]:
        items.append("91-180天 %s%%（目标≤15%%）" % pct("r1"))
    if r.get("r2") is not None and r["r2"] > AGE_TARGET["r2"]:
        items.append("181-365天 %s%%（目标≤5%%）" % pct("r2"))
    if r.get("r3") is not None and r["r3"] > AGE_TARGET["r3"]:
        items.append("365天以上 %s%%（目标0%%）" % pct("r3"))
    act = {"365天以上有货": "清掉365天以上老库存、降权重",
           "181-365天占比超线": "停补、促销降库存",
           "91-180天占比超线": "加快周转、降库存",
           "0-90天占比不足": "补新货、降库存"}.get(jd, "降库存")
    return "库龄未达标：%s，建议%s%s" % ("、".join(items), act, tail)


def load_owner_map():
    """款号 → 运营：唯一事实源与站点款号矩阵完全一致。

      · spu_owner.json 的 direct + spu_owner_manual.json 人工补录（人工覆盖 direct）
      · 查找规则照抄站内 spuOwner()：键 = 款号去掉非字母数字并转大写；
        先精确命中 → 再「键长 ≥4 且互为子串」模糊命中 → 都没有算 JASON
      · 这里只出映射表，判定交给渲染器 age_report_view.js（同一份逻辑只写一次，
        避免 Python / JS 两份实现漂移）
    """
    direct = (rd("spu_owner.json") or {}).get("direct") or {}
    m = dict(direct)
    manual = rd("spu_owner_manual.json") or {}
    for k, v in manual.items():
        m[k] = v
    return m


# ---------------------------------------------------------------- 主流程
def build(sid, shop):
    global SID, SHOP
    SID, SHOP = sid, shop
    inv, sku2spu = load_inventory()
    move, mwin, ledger_last = load_movement(sku2spu)
    owner_map = load_owner_map()           # 款号 → 运营（与站点款号矩阵同一份映射）
    weeks, trend_row = load_trend()
    ships, transit, today, transit_overdue = load_transit()
    prod = rd("wh_raw/local_products.json") or {}
    snap = rd("wh_raw/wh_snapshot.json") or {}
    shop_snap = None
    for s in ((snap.get("fba") or {}).get("shops") or []):
        if str(s.get("sid")) == SID:
            shop_snap = s.get("summary") or {}
    snap_updated = snap.get("updatedAt")

    # SKU → 品名（取该 SPU 第一个 SKU 的品名）
    sku2name = {}
    for r in (prod.get("rows") or prod.get("data") or []):
        k = str(r.get("sku") or "").strip()
        n = r.get("product_name") or ""
        if k and n:
            sku2name.setdefault(k.upper(), n)

    # 对比周点：较7天 = 上一个周点；较30天 = 最接近 latest-30d 的周点；
    # 较90天 = 最接近 latest-90d 的周点，没有更早的点就取最早的周点（实际跨度会小于 90 天，如实写进结果）
    prev_week = {}
    age_change_weeks = {}
    if weeks:
        latest = datetime.date.fromisoformat(weeks[-1])
        target30 = latest - datetime.timedelta(days=30)
        target90 = latest - datetime.timedelta(days=90)
        w30 = min(weeks, key=lambda w: abs((datetime.date.fromisoformat(w) - target30).days))
        cands90 = [w for w in weeks if datetime.date.fromisoformat(w) <= target90]
        w90 = max(cands90) if cands90 else weeks[0]
        prev_week = {"w30": w30,
                     "w7": weeks[-2] if len(weeks) > 1 else None,
                     "w90": w90}
        days90 = (latest - datetime.date.fromisoformat(w90)).days
        age_change_weeks = {
            "latest": weeks[-1], "w7": prev_week["w7"], "w30": w30, "w90": w90,
            "w7Days": (latest - datetime.date.fromisoformat(prev_week["w7"])).days if prev_week["w7"] else None,
            "w30Days": (latest - datetime.date.fromisoformat(w30)).days,
            "w90Days": days90,
            "w90Note": ("较90天实际用的周点是 %s，距最新周点 %s 共 %d 天"
                        "（周序列最早只到 %s，没有更早的点可比）" % (w90, weeks[-1], days90, weeks[0])),
        }

    rows = []
    for spu in sorted(inv.keys()):
        e = inv[spu]
        stock = sum(e["bands"])                       # 库龄五段合计 = 可计库龄库存
        mv = move.get(spu, {})
        ship30 = mv.get("d30_ship", 0.0)
        ret30 = mv.get("d30_ret", 0.0)
        ship90 = mv.get("d90_ship", 0.0)
        ret90 = mv.get("d90_ret", 0.0)
        # 动销口径（2026-11-04 小丁拍板）：只算出库，不减退货
        move30 = ship30
        move90 = ship90
        daily30 = move30 / 30.0
        daily90 = move90 / 90.0
        # 撑货天数 / 周转天数 / 断货风险 一律以近 30 天日均为准（更贴近当下）；
        # 近 90 天日均只作趋势对比（升 / 降 / 平）
        # 只算出库，日均不会为负；无出库时日均为 0（周转天数记无穷大）
        daily = max(daily30, 0.0)
        d30c, d90c = max(daily30, 0.0), max(daily90, 0.0)
        trend = "平"
        if d30c > 0 and d90c > 0:
            if d30c > d90c * 1.05:
                trend = "升"
            elif d30c < d90c * 0.95:
                trend = "降"
        # 库存可售天数：当前可售 ÷ 日均出库（断货视角）
        cover = (e["avail"] / daily) if daily > 0 else None

        # 周转指标一律用 FBA 可售库存（2026-11-04 小丁拍板），不用在仓库龄库存
        #   周转天数 = 平均可售库存 ÷ 近 30 天日均出库
        #   周转次数 = 近 30 天出库 ÷ 平均可售库存
        # 平均可售 = 当前可售 与 30 天前可售 的均值（trend 行 [0] = 可售）
        prev_avail = None
        if prev_week.get("w30"):
            pr = trend_row(spu, prev_week["w30"])
            if pr and len(pr) > 0:
                prev_avail = num(pr[0])
        if prev_avail is not None and prev_avail > 0:
            avg_avail = (e["avail"] + prev_avail) / 2.0
        else:
            avg_avail = e["avail"] or None
        turn = (avg_avail / daily) if (daily > 0 and avg_avail) else None
        turns = (move30 / avg_avail) if (avg_avail and move30 > 0) else None

        # 库龄变化：较 7 天 / 较 30 天 / 较 90 天（三个对比周点）
        cur = trend_row(spu, weeks[-1]) if weeks else None
        p7 = trend_row(spu, prev_week["w7"]) if prev_week.get("w7") else None
        p30 = trend_row(spu, prev_week["w30"]) if prev_week.get("w30") else None
        p90 = trend_row(spu, prev_week["w90"]) if prev_week.get("w90") else None

        def bands_of(r):
            if not r or len(r) < 8:
                return None
            return [num(x) for x in r[3:8]]

        def diff_vs(prev):
            """当前周点 vs 某对比周点：total=五段合计差、pct=百分比差、old=271天以上两段合计差、bands=五段各自差。
            该周点缺这个 SPU（或数据不足五段）时给 null，不造数。"""
            b_now, b_prev = bands_of(cur), bands_of(prev)
            if not b_now or not b_prev:
                return None
            s_now, s_prev = sum(b_now), sum(b_prev)
            return {"total": s_now - s_prev,
                    "pct": ((s_now - s_prev) / s_prev * 100) if s_prev > 0 else None,
                    "old": (b_now[3] + b_now[4]) - (b_prev[3] + b_prev[4]),
                    "bands": [b_now[i] - b_prev[i] for i in range(5)]}

        d7 = diff_vs(p7)
        d30 = diff_vs(p30)
        d90 = diff_vs(p90)

        tr = transit.get(spu)
        arrive = tr["arrivals"][0][0] if (tr and tr["arrivals"]) else None
        arrive_how = tr["arrivals"][0][1] if (tr and tr["arrivals"]) else None
        arrive_days = None
        overdue = False
        if arrive:
            d = (datetime.date.fromisoformat(arrive) - today).days
            overdue = d < 0
            arrive_days = max(0, d)          # 估算到货日已过 → 视为即将到（状态未更新）
        old271 = e["bands"][3] + e["bands"][4]
        # 271天以上占比：分母 = 该 SPU 库龄五段合计（页面库龄条同一把尺子：ga[j]/gsum）
        old_ratio = (old271 / stock * 100) if stock > 0 else None
        # 备用：分母 = 该 SPU 当前总库存双数（仅留在底层 JSON 供核对，界面不显示）
        old_ratio_total = (old271 / e["total"] * 100) if e["total"] > 0 else None

        name = ""
        for k in e["skuIds"]:
            if k.upper() in sku2name:
                name = sku2name[k.upper()]
                break

        row = {
            "spu": spu, "name": name,
            "avail": e["avail"], "total": e["total"],
            "bands": e["bands"], "stock": stock,
            "ship30": ship30, "ret30": ret30, "move30": move30,
            "ship90": ship90, "ret90": ret90, "move90": move90,
            "daily30": daily30, "daily90": daily90, "daily": daily,
            "coverDays": cover, "turnDays": turn, "turns": turns, "avgAvail": avg_avail,
            "oldRatio": old_ratio, "oldRatioTotal": old_ratio_total, "old271": old271,
            "trend": trend,
            "ageChange7d": d7, "ageChange30d": d30, "ageChange90d": d90,
            "transitQty": tr["qty"] if tr else 0.0,
            "transitQtyRaw": tr["qtyRaw"] if tr else 0.0,
            "transitQtySplit": tr["qtySplit"] if tr else 0.0,
            "transitArrive": arrive, "transitArriveHow": arrive_how,
            "transitArriveDays": arrive_days, "transitOverdue": overdue,
            "transitFbas": tr["fbas"] if tr else [],
            "skuCount": e["skuRows"],
        }
        # 判定分档（2026-11-03 小丁拍板）：
        #   · 库龄库存（库龄五段合计）= 0 的款 → 不参与判定，单独说明
        #   · 可售 < 20 双的尾货 → 单列一档「尾货」，不进合格判定，但仍给清货/降权重建议
        #   · 其余（库龄库存 > 0 且 可售 ≥ 20 双）→ 参与合格判定
        row["tail"] = False
        rt = age_ratios(e["bands"], stock)
        row["ratios"] = rt
        if stock <= 0:
            row["judged"] = False
            row["judge"] = ""
            row["judgeBad"] = []
        elif e["avail"] < TAIL_STOCK_LIMIT:
            row["tail"] = True
            row["judged"] = False
            row["judge"] = ""
            row["judgeBad"] = []
        else:
            row["judged"] = True
            row["judge"], row["judgeBad"] = judge_ratio(rt)
        row["risk"] = is_risk(row)
        row["advice"] = advice(row, row["judge"], rt)
        rows.append(row)

    # 只看有货的 SPU（有可售 或 有库龄）
    rows = [r for r in rows if r["avail"] > 0 or r["stock"] > 0]
    rows.sort(key=lambda r: (-r["stock"], r["spu"]))

    # 店级汇总
    sum_bands = [sum(r["bands"][i] for r in rows) for i in range(5)]
    sum_stock = sum(sum_bands)
    sum_avail = sum(r["avail"] for r in rows)
    sum_total = sum(r["total"] for r in rows)
    sum_move30 = sum(r["move30"] for r in rows)
    sum_move90 = sum(r["move90"] for r in rows)
    sum_ship30 = sum(r["ship30"] for r in rows)
    sum_ret30 = sum(r["ret30"] for r in rows)
    sum_ship90 = sum(r["ship90"] for r in rows)
    sum_ret90 = sum(r["ret90"] for r in rows)
    daily30 = sum_move30 / 30.0
    daily90 = sum_move90 / 90.0
    # 店级周转同样只用 FBA 可售库存（当前可售 与 30 天前可售 的均值）
    prev_sum_avail = 0.0
    if prev_week.get("w30"):
        for _r in rows:
            _pr = trend_row(_r["spu"], prev_week["w30"])
            if _pr and len(_pr) > 0:
                prev_sum_avail += num(_pr[0])
    avg_avail_shop = ((sum_avail + prev_sum_avail) / 2.0) if prev_sum_avail > 0 else sum_avail
    turn_days = (avg_avail_shop / daily30) if daily30 > 0 else None
    turns_shop = (sum_move30 / avg_avail_shop) if avg_avail_shop > 0 else None
    old_shop = sum_bands[3] + sum_bands[4]
    # 271天以上占比：分母 = 库龄五段合计（页面库龄条同一把尺子：ga[j]/gsum）
    old_ratio_shop = old_shop / sum_stock * 100 if sum_stock > 0 else None
    # 备用：分母 = 当前总库存双数（仅留在底层 JSON 供核对，界面不显示）
    old_ratio_total_shop = old_shop / sum_total * 100 if sum_total > 0 else None
    le180 = (sum_bands[0] + sum_bands[1]) / sum_stock * 100 if sum_stock > 0 else None
    risk_cnt = sum(1 for r in rows if r["risk"])
    # 判定只统计有库龄库存且非尾货的款；尾货、库龄库存为 0 的款单列，不参与判定
    judged_rows = [r for r in rows if r.get("judged")]
    tail_rows = [r for r in rows if r.get("tail")]
    judge_cnt = collections.Counter(r["judge"] for r in judged_rows)
    ok_cnt = judge_cnt.get("合格", 0)
    ok_stock = sum(r["stock"] for r in judged_rows if r["judge"] == "合格")
    ok_avail = sum(r["avail"] for r in judged_rows if r["judge"] == "合格")
    bad_cnt = len(judged_rows) - ok_cnt
    bad_stock = sum(r["stock"] for r in judged_rows if r["judge"] != "合格")
    bad_avail = sum(r["avail"] for r in judged_rows if r["judge"] != "合格")
    judged_count = len(judged_rows)
    tail_count = len(tail_rows)
    tail_stock = sum(r["stock"] for r in tail_rows)
    tail_avail = sum(r["avail"] for r in tail_rows)
    no_age_count = sum(1 for r in rows if not r.get("judged") and not r.get("tail"))
    # 店级四段库龄占比（分母＝本店在仓库龄库存）＋ 各目标达标 SPU 数（2026-11-05 小丁的四个目标）
    shop_ratios = None
    if sum_stock > 0:
        shop_ratios = {"r0": sum_bands[0] / sum_stock * 100.0,
                       "r1": sum_bands[1] / sum_stock * 100.0,
                       "r2": (sum_bands[2] + sum_bands[3]) / sum_stock * 100.0,
                       "r3": sum_bands[4] / sum_stock * 100.0}
    target_pass = {"r0": 0, "r1": 0, "r2": 0, "r3": 0}
    for _r in judged_rows:
        _rt = _r.get("ratios") or {}
        if not _rt:
            continue
        if _rt["r0"] >= AGE_TARGET["r0"]:
            target_pass["r0"] += 1
        if _rt["r1"] <= AGE_TARGET["r1"]:
            target_pass["r1"] += 1
        if _rt["r2"] <= AGE_TARGET["r2"]:
            target_pass["r2"] += 1
        if _rt["r3"] <= AGE_TARGET["r3"]:
            target_pass["r3"] += 1
    transit_rows = [r for r in rows if r["transitQty"] > 0]
    transit_total = sum(r["transitQty"] for r in transit_rows)
    transit_split = sum(r["transitQtySplit"] for r in transit_rows)

    # 硬校验：店级五段 == 页面库龄条
    bar = (shop_snap or {}).get("age") or []
    diff = [round(sum_bands[i] - num(bar[i]), 2) for i in range(5)] if len(bar) == 5 else None

    # 交叉核对：页面 SPU 饼图（__SPU，sku 首段 + FBA 可售 > 0）vs 本报告 SPU 集合
    page_spu_set, page_spu_map = load_page_spu()
    ours = set(r["spu"] for r in rows)
    ours_avail = set(r["spu"] for r in rows if r["avail"] > 0)
    cross = None
    if page_spu_set:
        cross = {
            "pageSpuCount": len(page_spu_set),
            "oursSpuCount": len(ours),
            "oursAvailSpuCount": len(ours_avail),
            "pageOnly": sorted(page_spu_set - ours),
            "oursOnly": sorted(ours - page_spu_set),
            "oursAvailOnly": sorted(ours_avail - page_spu_set),
        }

    shop = {
        "sid": SID, "name": SHOP, "today": dstr(today),
        "ledgerAsOf": mwin["asOf"] if mwin else None,
        "win30": mwin["win30"] if mwin else None,
        "win90": mwin["win90"] if mwin else None,
        "kpi": {
            "totalStock": sum_total, "avail": sum_avail, "ageStock": sum_stock,
            "bands": sum_bands, "move30": sum_move30, "move90": sum_move90,
            "ship30": sum_ship30, "ret30": sum_ret30, "ship90": sum_ship90, "ret90": sum_ret90,
            "daily30": daily30, "daily90": daily90, "turnDays": turn_days, "turns": turns_shop,
            "avgAvail": avg_avail_shop,
            "oldRatio": old_ratio_shop, "oldRatioTotal": old_ratio_total_shop,
            "le180Ratio": le180, "oldQty": old_shop,
            "spuCount": len(rows), "riskCount": risk_cnt,
            "judgedCount": judged_count, "noAgeCount": no_age_count,
            "tailCount": tail_count, "tailStock": tail_stock, "tailAvail": tail_avail,
            "transitQty": transit_total, "transitSpuCount": len(transit_rows),
            "transitSplitQty": transit_split, "transitOverdueShip": transit_overdue,
            "transitFbaCount": len(set(f for r in transit_rows for f in r["transitFbas"])),
            "judgeCounts": dict(judge_cnt),
            "ratios": shop_ratios, "targetPass": target_pass,
            "okCount": ok_cnt, "okStock": ok_stock, "okAvail": ok_avail,
            "badCount": bad_cnt, "badStock": bad_stock, "badAvail": bad_avail,
            "badStockRatio": (bad_stock / sum_stock * 100) if sum_stock > 0 else None,
        },
        "pageAgeBar": bar, "pageAgeDiff": diff,
        "pageSummary": shop_snap,
        "snapshotUpdatedAt": snap_updated,
        "spuCross": cross,
        "ownerMap": owner_map,
        "criteria": {
            "note": "判定标准",
            "turnLimit": int(TURN_LIMIT_DAYS),
            "oldLimit": int(OLD_LIMIT_PCT),
            "ageTargets": {"r0": 80.0, "r1": 15.0, "r2": 5.0, "r3": 0.0},
            "spu": [
                "合格：0-90天库龄占比 ≥ 80%、91-180天 ≤ 15%、181-365天 ≤ 5%、365天以上 = 0%",
                "91-180天占比超线：91-180天库龄占比 > 15%",
                "181-365天占比超线：181-365天库龄占比 > 5%",
                "365天以上有货：365天以上库龄占比 > 0%",
                "一个款只落一档：按最老的一档超标归类；建议文案列出全部超标项",
                "库龄库存（库龄五段合计）= 0 双的款不参与判定，单独列出",
            ],
            "shop": [
                "0-90天库龄占比 ≥ 80%",
                "91-180天库龄占比 ≤ 15%",
                "181-365天库龄占比 ≤ 5%",
                "365天以上库龄占比 = 0%",
            ],
            "def": [
                "周转天数 = 该款平均 FBA 可售库存（双）÷ 近 30 天日均出库（双/天）；近 30 天无出库且有库存的，周转天数记为无穷大",
                "271天以上占比 =（271-365天 + 365天以上）双数 ÷ 该款在仓库龄库存双数；店级用该店在仓库龄库存双数",
                "库龄占比分母＝该款在仓库龄库存（库龄五段合计）；0-90天/91-180天/181-365天/365天以上四段占比，目标分别为 ≥80% / ≤15% / ≤5% / 0%",
                "近 30 天日均出库 = 近 30 天出库双数 ÷ 30",
                "近 90 天日均出库 = 近 90 天出库双数 ÷ 90，只用于看动销趋势方向",
                "断货风险：可售 = 0 且近 30 天仍有出库，或可售撑不到在途预计到货日；此项单列标记，不参与合格判定",
                "近30天动销 = 近30天出库双数（分类账 FBA 库位，不减退货）",
                "周转次数 = 近30天出库 ÷ 平均 FBA 可售库存（当前可售与30天前可售均值）",
                "库存可售天数 = 当前 FBA 可售库存 ÷ 近30天日均出库",
            ],
        },
        "rows": rows,
        "ageChangeWeeks": age_change_weeks,
        "shopTrend": load_shop_trend(),
    }
    return shop


def load_shop_trend():
    d = rd("data/age_trend_shop.json")
    if not d:
        return None
    for s in (d.get("shops") or []):
        if str(s.get("sid")) == SID:
            return s
    return None


def load_page_spu():
    """页面 window.__SPU.byShop[13120].spu（SPU 饼图口径：sku 首段 + FBA 可售 > 0）
    用于与本报告 SPU 集合交叉核对。返回 (页面SPU集合, 页面SPU字典)"""
    p = os.path.join(BASE, "shandi-v5", "index.html")
    if not os.path.exists(p):
        return None, None
    h = io.open(p, encoding="utf-8", errors="replace").read()
    i = h.find("window.__SPU=")
    if i < 0:
        return None, None
    j = h.find('"spu":', i)
    if j < 0:
        return None, None
    k = h.find("{", j)
    depth = 0
    end = -1
    for e in range(k, len(h)):
        if h[e] == "{":
            depth += 1
        elif h[e] == "}":
            depth -= 1
            if depth == 0:
                end = e + 1
                break
    if end < 0:
        return None, None
    try:
        d = json.loads(h[k:end])
    except Exception:
        return None, None
    # 定位该店：byShop 结构 {"byShop": {sid: {"name":..., "spu":{...}}}}
    bidx = h.find('"byShop"', i)
    if bidx < 0:
        return None, None
    m = re.search(r'"%s"\s*:\s*\{' % SID, h[bidx:bidx + 20000])
    if not m:
        return None, None
    sidx = h.find('"spu":', bidx + m.end())
    if sidx < 0:
        return None, None
    k2 = h.find("{", sidx)
    depth = 0
    end2 = -1
    for e in range(k2, len(h)):
        if h[e] == "{":
            depth += 1
        elif h[e] == "}":
            depth -= 1
            if depth == 0:
                end2 = e + 1
                break
    if end2 < 0:
        return None, None
    try:
        spu = json.loads(h[k2:end2])
    except Exception:
        return None, None
    return set(spu.keys()), spu


# ---------------------------------------------------------------- HTML
def esc(s):
    return (str(s if s is not None else "").replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


# 视图 payload：独立 HTML 与站点页面模块共用这一份数据 + 同一个渲染器（age_report_view.js）
VIEW_ROW_KEYS = ["spu", "avail", "total", "bands", "stock", "move30", "daily30",
                  "daily90", "trend", "turnDays", "turns", "coverDays", "oldRatio",
                  "transitQty", "transitArrive", "transitArriveHow", "transitOverdue",
                  "ageChange7d", "ageChange30d", "ageChange90d",
                  "judge", "judged", "tail", "risk", "advice", "ratios", "judgeBad"]
VIEW_KPI_KEYS = ["totalStock", "avail", "ageStock", "bands", "move30", "move90", "ship30",
                 "ret30", "ship90", "ret90", "daily30", "daily90", "turnDays", "turns",
                 "oldRatio", "oldQty", "spuCount", "riskCount", "judgeCounts",
                 "judgedCount", "noAgeCount", "tailCount", "tailStock", "tailAvail",
                 "okCount", "okStock", "okAvail", "badCount", "badStock", "badAvail",
                 "badStockRatio", "transitQty", "transitFbaCount", "transitSplitQty",
                 "transitOverdueShip", "ratios", "targetPass"]
# 视图数据取整字段：页面上不能出现半双（在途件数按跨店均分会产生 .5）
VIEW_ROUND_KEYS = set(["transitQty", "transitSplitQty"])


def _rv(v):
    return r0(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else v


def view_payload(shop):
    """页面与独立 HTML 共用的视图数据（去掉核对用的中间字段，控制注入体积）。

    · 只放渲染要用的数字，口径说明文字留在 data/age_report_1shop.json（criteria.def）
    · 在途双数取整（half-up），页面不出现 .5；底层 JSON 保留原值
    """
    k = shop["kpi"]
    rows = []
    for r in shop["rows"]:
        row = dict((x, r.get(x)) for x in VIEW_ROW_KEYS)
        if "transitQty" in VIEW_ROUND_KEYS:
            row["transitQty"] = _rv(row["transitQty"])
        rows.append(row)
    st = shop.get("shopTrend") or {}
    series = []
    for x in (st.get("series") or []):
        series.append({"d": x.get("d"), "bands": x.get("bands")})
    kpi = dict((x, k.get(x)) for x in VIEW_KPI_KEYS)
    for x in VIEW_ROUND_KEYS:
        if x in kpi:
            kpi[x] = _rv(kpi[x])
    cr = shop.get("criteria") or {}
    return {
        "sid": shop["sid"], "name": shop["name"], "today": shop["today"],
        "ledgerAsOf": shop.get("ledgerAsOf"), "snapshotUpdatedAt": shop.get("snapshotUpdatedAt"),
        "win30": shop.get("win30"), "win90": shop.get("win90"),
        "kpi": kpi,
        "rows": rows,
        "ownerMap": shop.get("ownerMap") or {},
        "ageChangeWeeks": shop.get("ageChangeWeeks"),
        "shopTrend": {"weeks": st.get("weeks"), "series": series},
        "criteria": {"turnLimit": cr.get("turnLimit", 90), "oldLimit": cr.get("oldLimit", 5),
                     "ageTargets": cr.get("ageTargets") or {"r0": 80.0, "r1": 15.0, "r2": 5.0, "r3": 0.0}},
    }


def build_html(shop):
    """自包含一页 HTML：内嵌共享 CSS + 共享渲染器 JS + 本报告数据（与页面模块同一份数据、同一套渲染）。"""
    css = rdt("age_report_view.css") or ""
    js = rdt("age_report_view.js") or ""
    if not css or not js:
        raise RuntimeError("缺 age_report_view.css / age_report_view.js")
    payload = view_payload(shop)
    data_js = "window.__AGEREP=" + json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + ";"
    html = []
    A = html.append
    A('<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">')
    A('<meta name="viewport" content="width=device-width,initial-scale=1">')
    A('<title>%s · 库龄库存报告</title>' % esc(SHOP))
    A('<style>')
    A("body{margin:0;background:#f5f7fa;}")
    A(".ar-page{max-width:1180px;margin:0 auto;padding:22px 18px 60px;}")
    A(css)
    A('</style></head><body><div class="ar-page"><div class="ar-wrap" id="arRoot"></div></div>')
    A('<script>')
    A(data_js)
    A('</script>')
    A('<script>')
    A(js)
    A('</script>')
    A('<script>window.AREP.render(document.getElementById("arRoot"), window.__AGEREP);</script>')
    A('</body></html>')
    return "\n".join(html)


def main():
    for sid, shop_name, key in REPORT_SHOPS:
        shop = build(sid, shop_name)
        out_json = os.path.join(BASE, "data", "age_report_%s.json" % key)
        out_view = os.path.join(BASE, "data", "age_report_%s.view.json" % key)
        out_html = os.path.join(BASE, "shandi-v5", "age_report_%s.html" % key)
        for p in (out_json, out_view, out_html):
            d = os.path.dirname(p)
            if not os.path.isdir(d):
                os.makedirs(d)
        io.open(out_json, "w", encoding="utf-8", newline="\n").write(
            json.dumps(shop, ensure_ascii=False, indent=1))
        io.open(out_view, "w", encoding="utf-8", newline="\n").write(
            json.dumps(view_payload(shop), ensure_ascii=False, separators=(",", ":")))
        io.open(out_html, "w", encoding="utf-8", newline="\n").write(build_html(shop))

        k = shop["kpi"]
        print("=== %s (sid=%s) ===" % (shop_name, sid))
        print("SPU 数: %d" % k["spuCount"])
        print("总库存 %s / 可售 %s / 库龄合计 %s" % (fmt_n(k["totalStock"]), fmt_n(k["avail"]),
                                                fmt_n(k["ageStock"])))
        print("五段: %s" % k["bands"])
        print("30天: 出库 %s 退货 %s 动销 %s 日均 %s" % (fmt_n(k["ship30"]), fmt_n(k["ret30"]),
                                                     fmt_n(k["move30"]), fmt_n(k["daily30"], 2)))
        print("90天: 出库 %s 退货 %s 动销 %s 日均 %s" % (fmt_n(k["ship90"]), fmt_n(k["ret90"]),
                                                     fmt_n(k["move90"]), fmt_n(k["daily90"], 2)))
        print("平均可售 %s / 周转天数 %s / 周转次数 %s / 271+占比 %s%%" % (fmt_n(k.get("avgAvail")),
                                                          fmt_days(k["turnDays"]),
                                                          fmt_n(k["turns"], 2), fmt_n(k["oldRatio"], 1)))
        print("判定分布: %s / 断货风险 %d 个" % (k["judgeCounts"], k["riskCount"]))
        print("在途 %d 个 SPU / %s 双" % (k["transitSpuCount"], fmt_n(k["transitQty"])))
        print("写入 %s (%.1f KB)" % (out_html, os.path.getsize(out_html) / 1024.0))
        print("写入 %s (%.1f KB)" % (out_json, os.path.getsize(out_json) / 1024.0))
        print("写入 %s (%.1f KB)" % (out_view, os.path.getsize(out_view) / 1024.0))

if __name__ == "__main__":
    main()
