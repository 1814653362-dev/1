# -*- coding: utf-8 -*-
"""生成「写回共享盘发货记录」的计划文件。

口径（2026-11-02 小丁定）：
  · Delivery window 列(T) ← 领星 shipment_status（照原样写英文枚举）
  · 送达时间 列(U)       ← 统一 YYYY-MM-DD，取值顺序：
      ① 领星「收货时间」receiving_time（仓库开始接收＝到仓时刻）—— 我们 11-02 写回的就是它；
      ② 收货时间缺失时用领星「更新时间」gmt_modified（状态变成 DELIVERED/CHECKED_IN 的那一刻）
         —— 2026-11-09 小丁定：要用**状态的更新时间**，不是他选的派送时间
         （sta_delivery_start_date＝送达时段开始时间）；已核对 FBA19Q9CTZNS 的 gmt_modified
         =2026-11-07 13:03，与领星后台「更新时间」完全一致；
      ③ 在途（WORKING/IN_TRANSIT/SHIPPED/RECEIVING）与已取消（CANCELLED）不写：
         它们的更新时间只是最近一次编辑，不是送达时刻（小丁 2026-11-09 原话）。
      ④ 已关闭(CLOSED)同样只用 receiving_time，**不用 closed_time**（2026-11-10 小丁原话：
         「closed 的时间我们不用，既然有了 receiving 时间，closed 时间就不需要」）。
      ⚠ 已关闭(CLOSED)的货件也不能用 gmt_modified 覆盖：那是最后一次编辑时刻（1083 条里只有 29 条
        等于真正的关闭时刻），会把 2025-11 的票写成 2026-10-28、时效变 343 天。
  · 领星查不到的行一律不动（保留原值和原公式）
  · 已有值也覆盖（把时效口径统一切到领星）
  · 共享盘不新增列

输出：data/lx_writeback_plan.json
  {"_meta": {...}, "sheets": [{"name": "9月", "rows": [{"row": 12, "fba": "FBA19...",
             "dw_old": "...", "dw_new": "...", "dt_old": "...", "dt_new": "2026-10-09"}]}]}

行号用 xlsx 内部 row 的 r 属性（真实行号），不是序号，避免空行/删行导致的偏移。
"""
import collections
import io
import json
import os
import re
import sys
import zipfile
from xml.etree import ElementTree as ET

sys.stdout.reconfigure(encoding="utf-8")

BASE = os.path.dirname(os.path.abspath(__file__))
NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
RNS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


def nk(s):
    return str(s or "").strip()


# 在途状态（2026-11-09 小丁定）：这些状态也有「更新时间」，但那是最近一次编辑的时刻，
# 不是送达时刻 → 一律不写送达时间。
# 在途状态：这些状态的「更新时间」只是最近一次编辑，不是送达时刻 → 不写送达时间。
# 2026-11-10 小丁定：RECEIVING＝正在接收，货已到仓、仓库在收货 → **要写**送达时间（用 receiving_time），
#   所以从在途集合里去掉；WORKING / IN_TRANSIT / SHIPPED 与已取消 CANCELLED 仍不写。
IN_TRANSIT = {"INTRANSIT", "IN_TRANSIT", "SHIPPED", "WORKING"}


def norm_dt(v):
    """送达时间列在共享盘里存的是 Excel 日期序列号（数字），领星那边是 YYYY-MM-DD。
    不换算就会永远判成「不同」→ 每周把同一批 930 行原样重写一遍，还把文件 mtime 刷掉。
    这里统一换算成 YYYY-MM-DD 再比。"""
    s = nk(v)
    if not s:
        return ""
    try:
        num = float(s)
    except ValueError:
        return s[:10]
    if 20000 <= num <= 60000:            # 1954-09-16 ~ 2064-04-08
        import datetime as _dt
        return (_dt.date(1899, 12, 30) + _dt.timedelta(days=int(num))).isoformat()
    return s[:10]


def col_index(ref):
    m = re.match(r"([A-Z]+)", ref or "")
    if not m:
        return None
    n = 0
    for ch in m.group(1):
        n = n * 26 + (ord(ch) - 64)
    return n


def col_letter(n):
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def cellval(c, SST):
    t = c.get("t")
    v = c.find(NS + "v")
    if t == "s":
        return SST[int(v.text)] if v is not None and v.text else ""
    if t == "inlineStr":
        isx = c.find(NS + "is")
        return "".join(x.text or "" for x in isx.iter(NS + "t")) if isx is not None else ""
    return v.text if v is not None and v.text is not None else ""


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--lx", default=os.path.join(BASE, "lx_raw", "shipments.json"))
    ap.add_argument("--share", default=os.path.join(BASE, "data", "shipments_share.xlsx"))
    ap.add_argument("--out", default=os.path.join(BASE, "data", "lx_writeback_plan.json"))
    ap.add_argument("--recv-map", default=os.path.join(BASE, "data", "lx_recv_time.json"),
                    help="状态时间轴（lx_recv_time.py 落盘）；含 status_time＝状态翻转时刻")
    args = ap.parse_args()

    lx = json.load(io.open(args.lx, encoding="utf-8"))
    lxmap = {nk(s.get("shipment_id")): s for s in lx if nk(s.get("shipment_id"))}

    # 状态时间轴：shipment_id → 状态翻转那一刻的更新时间（lx_recv_time.py 冻结的）
    # 2026-11-10 小丁定：check in / delivered 没有独立时间字段 → 用状态翻转时刻的更新时间。
    # 直接现读 gmt_modified 会被后续编辑刷新（实测 11-10 有 2 票凭空多 1 天）。
    st_map = {}
    if os.path.exists(args.recv_map):
        try:
            _rd = json.load(io.open(args.recv_map, encoding="utf-8"))
            for _sid, _v in (_rd.get("map") or {}).items():
                st_map[_sid] = nk(_v.get("status_time"))
        except Exception as e:
            print("  ⚠ 状态时间轴读取失败(%s)，本次退回现读 gmt_modified" % e)

    z = zipfile.ZipFile(args.share)
    SST = []
    if "xl/sharedStrings.xml" in z.namelist():
        root = ET.fromstring(z.read("xl/sharedStrings.xml"))
        for si in root.findall(NS + "si"):
            SST.append("".join(t.text or "" for t in si.iter(NS + "t")))
    wbx = ET.fromstring(z.read("xl/workbook.xml"))
    rel = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
    relmap = {r.get("Id"): r.get("Target") for r in rel}
    sheets = []
    for sh in wbx.iter(NS + "sheet"):
        tgt = relmap.get(sh.get(RNS + "id"), "")
        p = tgt if tgt.startswith("xl/") else "xl/" + tgt.lstrip("/")
        sheets.append((sh.get("name"), p))

    out_sheets = []
    stat = collections.Counter()
    for name, p in sheets:
        root = ET.fromstring(z.read(p))
        rows = list(root.iter(NS + "row"))
        if not rows:
            continue
        hdr = {}
        for c in rows[0].findall(NS + "c"):
            ci = col_index(c.get("r") or "")
            if ci:
                hdr[ci] = cellval(c, SST).strip()
        col_fba = col_dw = col_dt = None
        for ci, h in hdr.items():
            if h == "FBA货件号":
                col_fba = ci
            elif h == "Delivery window":
                col_dw = ci
            elif h == "送达时间":
                col_dt = ci
        if not col_fba:
            continue
        # 缺 Delivery window / 送达时间 列的 tab 由写入脚本（Excel COM）在表尾新增，
        # 这里照常出计划，行号与真实 Excel 行号一致。
        plan_rows = []
        for row in rows[1:]:
            rno = int(row.get("r") or 0)
            d = {}
            for c in row.findall(NS + "c"):
                ci = col_index(c.get("r") or "")
                if ci:
                    d[ci] = cellval(c, SST).strip()
            if not any(str(v).strip() for v in d.values()):
                continue
            fba = nk(d.get(col_fba))
            s = None
            pid = ""
            for _pid in [x.strip() for x in fba.split("&") if x.strip()]:
                if _pid in lxmap:
                    s = lxmap[_pid]
                    pid = _pid
                    break
            if not s:
                stat["无领星(不动)"] += 1
                continue
            stat["可join"] += 1
            dw_old = nk(d.get(col_dw))
            dt_old = nk(d.get(col_dt))
            dw_new = nk(s.get("shipment_status"))
            st = dw_new.upper()
            rt = nk(s.get("receiving_time"))
            ct = nk(s.get("closed_time"))
            gm = nk(s.get("gmt_modified"))
            st_time = nk(st_map.get(pid, ""))
            # 送达时间口径（2026-11-09 小丁定）：
            #   ① 领星「收货时间」receiving_time（仓库开始接收＝到仓时刻）优先 —— 也是我们 11-02 写回的口径；
            #   ② 收货时间缺失时用领星「更新时间」gmt_modified（状态变成 DELIVERED/CHECKED_IN 的那一刻）；
            #   ③ 在途（WORKING/IN_TRANSIT/SHIPPED）与已取消（CANCELLED）不写 ——
            #      它们的更新时间只是最近一次编辑，不是送达时刻（小丁原话）；
            #   ④ 2026-11-10 小丁定：RECEIVING＝正在接收，已到仓在收货 → 要写（取 receiving_time）。
            recv_d = rt[:10] if len(rt) >= 10 and rt[4] == "-" else ""
            closed_d = ct[:10] if len(ct) >= 10 and ct[4] == "-" else ""
            upd_d = gm[:10] if len(gm) >= 10 and gm[4] == "-" else ""
            flip_d = st_time[:10] if len(st_time) >= 10 and st_time[4] == "-" else ""
            if st in IN_TRANSIT or st == "CANCELLED":
                upd = ""
                dt_new = ""
                stat["在途/已取消不写送达时间"] += 1
            elif st == "RECEIVING":
                # 2026-11-10 小丁定：正在接收＝已到仓、仓库在收货 → 要写送达时间。
                # 但只用真正的到仓时刻 receiving_time；没有就等领星给到收货时间，
                # 不能拿 gmt_modified 顶（那是最近一次编辑时刻，不是到仓时刻）。
                upd = rt
                dt_new = recv_d
                if not recv_d:
                    stat["接收中但无收货时间(等领星)"] += 1
            elif st in ("DELIVERED", "CHECKED_IN"):
                # 2026-11-10 小丁定：check in / delivered 领星没有独立时间字段 →
                # 用**状态翻转那刻的更新时间**（该时刻已冻结在状态时间轴里，
                # 不会被后续编辑刷新；直接现读 gmt_modified 会凭空多出几天）。
                upd = st_time or gm
                dt_new = flip_d or upd_d
                stat["签收/送达(用状态翻转时刻)"] += 1
            elif st == "CLOSED":
                # 2026-11-10 小丁定：CLOSED 只用 receiving_time（仓库开始接收＝到仓时刻），
                # **不用 closed_time**（货件关闭时刻）——小丁原话「closed 的时间我们不用，
                # 既然有了 receiving 时间，closed 时间就不需要」。
                # 也没有 receiving_time 时不写（等领星给到），不拿关闭时刻/更新时间顶。
                upd = rt
                dt_new = recv_d
                if not recv_d:
                    stat["已关闭但无收货时间(等领星)"] += 1
                else:
                    stat["已关闭(收货时间)"] += 1
            else:
                upd = gm
                dt_new = recv_d or upd_d
            dw_chg = bool(dw_new) and dw_old != dw_new
            dt_chg = bool(dt_new) and norm_dt(dt_old) != dt_new
            if not dw_chg and not dt_chg:
                stat["值相同(不写)"] += 1
                continue
            if dw_chg:
                stat["DW会写"] += 1
            if dt_chg:
                stat["DT会写"] += 1
            plan_rows.append({
                "row": rno,
                "fba": fba,
                "dw_old": dw_old, "dw_new": dw_new,
                "dt_old": dt_old, "dt_new": dt_new,
                "dw_chg": dw_chg, "dt_chg": dt_chg,
                "recv_time": rt,
                "status_time": upd,
                "shipment_status": st,
            })
        if plan_rows:
            out_sheets.append({"name": name, "rows": plan_rows})

    meta = {
        "generatedAt": __import__("datetime").datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "lxSnapshot": os.path.relpath(args.lx, BASE),
        "shareFile": os.path.relpath(args.share, BASE),
        "stat": dict(stat),
        "sheets": len(out_sheets),
        "plannedRows": sum(len(s["rows"]) for s in out_sheets),
    }
    d = os.path.dirname(args.out)
    if d and not os.path.exists(d):
        os.makedirs(d)
    with io.open(args.out, "w", encoding="utf-8") as fh:
        json.dump({"_meta": meta, "sheets": out_sheets}, fh, ensure_ascii=False)
    print("写回计划 → %s" % args.out)
    print("  统计: %s" % json.dumps(meta["stat"], ensure_ascii=False))
    print("  tab %d 个，计划写 %d 行" % (len(out_sheets), meta["plannedRows"]))
    for s in out_sheets:
        ndw = len([r for r in s["rows"] if r["dw_chg"]])
        ndt = len([r for r in s["rows"] if r["dt_chg"]])
        print("     [%s] %d 行（DW %d / DT %d）" % (s["name"], len(s["rows"]), ndw, ndt))


if __name__ == "__main__":
    main()
