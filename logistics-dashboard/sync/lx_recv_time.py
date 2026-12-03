# -*- coding: utf-8 -*-
"""lx_recv_time —— 落盘「货件号 → 领星时间字段」映射 + **状态时间轴**。

背景（2026-11-10 小丁定，主管落地）：
  领星 shipmentList 只有 4 个时间字段：working_time / shipped_time / receiving_time / closed_time，
  **没有独立的 check in 时间、delivered 时间**。小丁定：
    「每次有这个对应状态的时候你就把这状态时间更新进去」
    「部分状态没时间我们可以用更新时间来取，比如从 intransit 转变为 checkin，
      接口会有更新时间，这个更新时间就是 checkin 的时间」
  → 有独立字段的状态用独立字段（RECEIVING→receiving_time、CLOSED→closed_time）；
    没有的（CHECKED_IN / DELIVERED）用**状态翻转那刻的更新时间**。

⚠ 为什么必须自己冻结「状态翻转时刻」（而不是每次现读 gmt_modified）：
  gmt_modified 是「本行最后一次修改时间」，**后续任何编辑都会把它刷新**。
  实测 2026-11-10：FBA19QCGWK46 / FBA19NS7YHBV 在 11-09 16:56 转 DELIVERED，
  11-09 18:32 小丁改送仓时段后 gmt_modified 被刷成 11-10 10:29 —— 送达时间会凭空多 1 天。
  所以本模块**增量**维护 status_time：状态没变就永远沿用冻结值，状态变了才记新的翻转时刻。

落盘文件：data/lx_recv_time.json
  {"_meta": {...},
   "map": {"FBA19XXXX": {receiving_time, closed_time, gmt_modified, shipment_status, status_time}}}

用法：
  python lx_recv_time.py --lx lx_raw/shipments.json --out data/lx_recv_time.json
"""
import datetime
import io
import json
import os
import sys

sys.stdout.reconfigure(encoding="utf-8")

BASE = os.path.dirname(os.path.abspath(__file__))
HIST = [
    os.path.join(BASE, "data", "ship_watch", "shipments.json"),
    os.path.join(BASE, "data", "ship_watch", "prev.json"),
]


def nk(s):
    return str(s or "").strip()


def build_map(shipments_path):
    """读领星 shipmentList 快照 → {shipment_id: {receiving_time, closed_time, gmt_modified, shipment_status}}"""
    m = {}
    with io.open(shipments_path, encoding="utf-8") as fh:
        rows = json.load(fh)
    if isinstance(rows, dict):
        rows = rows.get("data") or rows.get("list") or []
    for s in rows or []:
        sid = nk(s.get("shipment_id"))
        if not sid:
            continue
        m[sid] = {
            "receiving_time": nk(s.get("receiving_time")),
            "closed_time": nk(s.get("closed_time")),
            "gmt_modified": nk(s.get("gmt_modified")),
            "shipment_status": nk(s.get("shipment_status")),
        }
    return m


def load_map(path):
    """读映射文件 → (map, meta)。文件不存在返回 ({}, {})。"""
    if not path or not os.path.exists(path):
        return {}, {}
    try:
        with io.open(path, encoding="utf-8") as fh:
            d = json.load(fh)
    except Exception:
        return {}, {}
    return (d.get("map") or {}), (d.get("_meta") or {})


def load_hist():
    """历史快照（领星状态提醒链路留下的）→ {shipment_id: {status, gmt_modified}}

    同一状态的历史快照取**最早**的更新时间 —— 最接近状态翻转那一刻，
    可以修正「状态之后又被编辑」造成的 gmt_modified 漂移。
    """
    out = {}
    for p in HIST:
        if not os.path.exists(p):
            continue
        try:
            with io.open(p, encoding="utf-8") as fh:
                rows = json.load(fh)
        except Exception:
            continue
        if isinstance(rows, dict):
            rows = rows.get("data") or rows.get("list") or []
        for s in rows or []:
            sid = nk(s.get("shipment_id"))
            if not sid:
                continue
            gm = nk(s.get("gmt_modified"))
            st = nk(s.get("shipment_status"))
            if not gm:
                continue
            old = out.get(sid)
            if not old or (old["shipment_status"] == st and gm < old["gmt_modified"]):
                out[sid] = {"shipment_status": st, "gmt_modified": gm}
    return out


def apply_status_time(new, old):
    """给 new（{sid: {...}}）补 status_time＝状态翻转那一刻的更新时间。

    · 状态没变 → 沿用旧文件里冻结的 status_time（不被后续编辑刷新）
    · 状态变了 / 第一次见到 → 记新的翻转时刻（历史快照里有更早的同状态时间就用它）
    """
    hist = load_hist()
    n_flip = 0
    n_keep = 0
    for sid, v in new.items():
        st = v.get("shipment_status") or ""
        gm = v.get("gmt_modified") or ""
        o = old.get(sid) or {}
        ost = nk(o.get("shipment_status"))
        otime = nk(o.get("status_time"))
        if otime and ost == st:
            v["status_time"] = otime
            n_keep += 1
            continue
        cand = gm
        h = hist.get(sid)
        if h and h["shipment_status"] == st and h["gmt_modified"] and h["gmt_modified"] < cand:
            cand = h["gmt_modified"]
        v["status_time"] = cand
        n_flip += 1
    return n_keep, n_flip


def rebuild(shipments_path, out_path):
    """按快照重建映射（含状态时间轴）并落盘 → 返回 (map, meta)。

    主表回填链路（build_records_from_share.py）发现映射比快照旧时会调它，
    这样重建不会把已冻结的状态翻转时刻抹掉。
    """
    new = build_map(shipments_path)
    old, old_meta = load_map(out_path)
    n_keep, n_flip = apply_status_time(new, old)
    meta = {
        "generatedAt": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "source": os.path.relpath(shipments_path, BASE),
        "sourceMtime": datetime.datetime.fromtimestamp(
            os.path.getmtime(shipments_path)).strftime("%Y-%m-%d %H:%M:%S"),
        "shipments": len(new),
        "withReceivingTime": len([1 for v in new.values() if v["receiving_time"]]),
        "withClosedTime": len([1 for v in new.values() if v["closed_time"]]),
        "statusTimeFrozen": n_keep,
        "statusTimeNew": n_flip,
        "field": ("receiving_time（仓库开始接收）/ closed_time（货件关闭）为领星独立字段；"
                  "status_time＝状态翻转那一刻的更新时间（冻结，状态不变就沿用）"),
        "prevGeneratedAt": old_meta.get("generatedAt", ""),
    }
    out = {"_meta": meta, "map": new}
    d = os.path.dirname(out_path)
    if d and not os.path.exists(d):
        os.makedirs(d)
    tmp = out_path + ".tmp"
    with io.open(tmp, "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    os.replace(tmp, out_path)
    return new, meta


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--lx", default=os.path.join(BASE, "lx_raw", "shipments.json"))
    ap.add_argument("--out", default=os.path.join(BASE, "data", "lx_recv_time.json"))
    args = ap.parse_args()

    if not os.path.exists(args.lx):
        print("领星快照不存在：%s" % args.lx)
        return 1

    new, meta = rebuild(args.lx, args.out)
    print("落盘 %s：%d 个货件，有 receiving_time %d / closed_time %d"
          % (args.out, meta["shipments"], meta["withReceivingTime"], meta["withClosedTime"]))
    print("  状态时间轴：沿用冻结 %d 个，新记翻转时刻 %d 个"
          % (meta["statusTimeFrozen"], meta["statusTimeNew"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
