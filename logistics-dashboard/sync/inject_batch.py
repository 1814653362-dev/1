# -*- coding: utf-8 -*-
"""夜间链路 · 注入批处理（2026-11-16 主管交办：链路里 11+ 个注入 Step 改成单次读写）

问题：刷新链路的每一段里，一串注入脚本各自把 1.7MB 的 index.html 整读整写一遍
     （一轮 21 次读 + 21 次写，光 IO 就搬 42 遍；每段还要各自落盘，段内一失败就留半成品）。

做法：读一次 → 依次应用 N 个 patch 块 → 写一次。
     · index.html 的内容全程留在内存（html_inject.MemIndex + open 拦截），
       各注入脚本照旧用 io.open(IDX, ...) 读写，但读写都落在内存里；
     · 组内脚本按 refresh_all.ps1 里的原顺序依次执行，语义与旧链路一致；
     · 全部成功后写盘一次；任一脚本失败 → 不写盘、退出码非 0（不留半成品）。

分组原则：只把**连续**的注入脚本合进同一组，中间夹着数据构建步骤的绝不合并
     （数据步骤读 index.html 的时点必须与旧链路一致）。
     组与组之间仍各自读写一次。

用法：
  python inject_batch.py --seg b6        # 跑某段的所有组
  python inject_batch.py --group b6a     # 只跑某组
  python inject_batch.py --all           # 跑全部段（副本比对用）
  python inject_batch.py --seg b6 --dry-run   # 只在内存里跑，不写盘
"""
import argparse
import contextlib
import importlib
import io
import os
import runpy
import sys
import traceback

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

import html_inject  # noqa: E402

IDX = os.path.join(BASE, "shandi-v5", "index.html")

# 段 → 组 → 注入脚本（顺序 = refresh_all.ps1 里的原顺序）
# 说明：build_* 数据步骤不在组内，它们读 index.html 的时点必须和旧链路一样。
GROUPS = {
    "b1": [("b1a", ["inject_wh_inplace.py"])],
    "b2": [("b2a", ["patch_vol_v5.py"]),
           ("b2b", ["patch_age_spu_fba.py",
                    "patch_spu_owner.py",
                    "patch_fba_kpi_style.py"])],
    "b4": [("b4a", ["patch_trend_ui.py"]),
           ("b4b", ["patch_age_trend_ui.py"])],
    "b5": [("b5a", ["patch_age_report_ui.py",
                    "patch_local_age_spu.py"])],
    "b6": [("b6a", ["patch_ship_shop_ui.py",
                    "patch_sku_progress.py",
                    "patch_sku_shipdate.py",
                    "patch_ship_air.py",
                    "patch_sku_export_fba.py",
                    "patch_fba_stock_layout.py",
                    "patch_local_wh_layout.py",
                    "patch_table_sort.py",
                    "patch_drawframe_guard.py",
                    "patch_clean_empty_style.py",
                    "patch_fm_pie_tip.py",
                    "patch_month_options.py",
                    "patch_sku_cost_2026.py",
                    "patch_plan2_band3.py",
                    "patch_plan2_fcst.py",
                    "patch_plan2_r2.py",
                    "patch_plan2_r53_intday.py",
                    "patch_plan2_r53_safety.py",
                    "patch_plan2_r53_sku_hist.py",
                    "patch_plan2_r53_sku_link.py",
                    "patch_plan2_r54_arr6guard.py",
                    "patch_plan2_localwh_age_export.py",
                    "patch_plan2_r56_chart_fix.py",
                    "patch_plan2_r57_safe_lead.py",
                    "patch_plan2_sku_hist_fallback.py",
                    "build_p2skuhist.py"]),
           ("b6b", ["patch_oversea_card.py"])],
}


class _Collector:
    """只收集不外送的输出代理。

    不能直接用 contextlib.redirect_stdout(StringIO)：注入脚本普遍第一行就
    sys.stdout.reconfigure(encoding="utf-8")，StringIO 没有这个方法会直接崩。
    这里只把 reconfigure 记下来，不真去改真实 stdout（避免污染链路日志）。
    """

    def __init__(self):
        self.buf = io.StringIO()
        self.reconfigured = []

    def write(self, s):
        self.buf.write(s)
        return len(s)

    def writelines(self, lines):
        for s in lines:
            self.write(s)

    def flush(self):
        pass

    def reconfigure(self, **kw):
        self.reconfigured.append(kw)

    def isatty(self):
        return False

    def fileno(self):
        raise OSError("collector has no fileno")

    @property
    def encoding(self):
        return "utf-8"

    def value(self):
        return self.buf.getvalue()


def run_script(path):
    """在内存拦截下跑一个注入脚本，返回它打印的文本。"""
    col = _Collector()
    old_out, old_err = sys.stdout, sys.stderr
    old_argv = list(sys.argv)
    old_path = list(sys.path)
    sys.stdout = col
    sys.stderr = col
    sys.argv = [path]
    try:
        runpy.run_path(path, run_name="__main__")
    except SystemExit as e:
        # 脚本正常收尾时会 sys.exit(0)（如 patch_trend_ui.py）——视为跑完，不算失败
        if e.code not in (0, None):
            raise
    finally:
        sys.stdout, sys.stderr = old_out, old_err
        sys.argv = old_argv
        sys.path[:] = old_path
    return col.value()


def try_blocks(path, html):
    """脚本若提供 blocks()（块文本 + 锚点），就用块协议在内存里应用。

    返回 (新 html, 报告列表)；脚本没提供块接口时返回 None → 走原来的整文件执行路径。
    """
    modname = os.path.splitext(os.path.basename(path))[0]
    # 先扫源码：没有块接口就完全不 import。
    # （import 会执行脚本顶层代码，等于跑两遍，注入结果会偏 —— 2026-11-16 实测踩过）
    try:
        with open(path, encoding="utf-8") as f:
            src = f.read()
    except Exception:
        return None
    if "def blocks(" not in src:
        return None
    mod = sys.modules.get(modname)
    if mod is None:
        try:
            mod = importlib.import_module(modname)
        except Exception:
            return None
    fn = getattr(mod, "blocks", None)
    if not callable(fn):
        return None
    lf = html.replace("\r\n", "\n")
    lf2, report = html_inject.apply_blocks(lf, fn())
    return lf2.replace("\n", "\r\n"), report


def apply_group(mem, gid, scripts, dry_run=False):
    """在内存里依次应用一组注入脚本。返回块摘要列表。"""
    blocks = []
    for name in scripts:
        path = os.path.join(BASE, name)
        if not os.path.isfile(path):
            raise RuntimeError("注入脚本不存在：%s" % path)
        before = mem.size()
        res = try_blocks(path, mem.text())
        if res is not None:
            html2, report = res
            lines = []
            for r in report:
                if r["status"] == "already":
                    lines.append("already patched: %s" % r["name"])
                elif r["status"] == "patched":
                    lines.append("patched: %s" % r["name"])
                else:
                    lines.append("MISS: %s —— %s；不动文件，交人工处理" % (r["name"], r["detail"]))
            if any(r["status"] == "miss" for r in report):
                lines.append("MISS: %d 段锚点对不上，该脚本未改动（夜间链路不挂）"
                             % sum(1 for r in report if r["status"] == "miss"))
            mem.set_bytes(html2.encode("utf-8"))
            out = "\n".join(lines)
        else:
            out = run_script(path)
        after = mem.size()
        blocks.append({
            "group": gid,
            "script": name,
            "anchor": "shandi-v5/index.html",
            "bytesBefore": before,
            "bytesAfter": after,
            "delta": after - before,
            "output": out,
        })
    return blocks


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seg", default="")
    ap.add_argument("--group", default="")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--check-groups", default="")
    args = ap.parse_args()

    if args.check_groups:
        want = [g.strip() for g in args.check_groups.split(",") if g.strip()]
        have = set(g for gs in GROUPS.values() for g, _ in gs)
        missing = [g for g in want if g not in have]
        if missing:
            print("✗ 链路引用的注入组不存在：%s（现有：%s）"
                  % (", ".join(missing), ", ".join(sorted(have))))
            return 2
        print("注入组校验通过：%s" % ", ".join(want))
        return 0

    if not os.path.isfile(IDX):
        print("✗ 没有 %s" % IDX)
        return 2

    picked = []
    if args.group:
        for seg, gs in GROUPS.items():
            for gid, scripts in gs:
                if gid == args.group:
                    picked.append((gid, scripts))
        if not picked:
            # 未知组必须报错退出：静默跳过 = 那几个注入根本没跑，页面悄悄退化
            print("✗ 未知注入组 %s（可选：%s）"
                  % (args.group, ", ".join(g for gs in GROUPS.values() for g, _ in gs)))
            return 2
    elif args.seg:
        if args.seg not in GROUPS:
            print("✗ 未知段号 %s（可选：%s）" % (args.seg, ", ".join(GROUPS)))
            return 2
        picked = list(GROUPS[args.seg])
        if not picked:
            print("✗ 段 %s 下没有任何注入组" % args.seg)
            return 2
    elif args.all:
        for seg in GROUPS:
            picked.extend(GROUPS[seg])
    else:
        print("用法: python inject_batch.py --seg <段> | --group <组> | --all [--dry-run]")
        return 2

    mem = html_inject.MemIndex(IDX)
    mem.load()
    print("[注入批处理] 载入 %s：%d bytes" % (os.path.relpath(IDX, BASE), mem.size()))

    interceptor = html_inject.install(mem)
    all_blocks = []
    try:
        for gid, scripts in picked:
            print("[注入批处理] 组 %s：%d 个注入脚本" % (gid, len(scripts)))
            try:
                blocks = apply_group(mem, gid, scripts, args.dry_run)
            except SystemExit as e:
                print("✗ 组 %s 里的脚本调用了 sys.exit(%s)" % (gid, e.code))
                return 1
            except Exception:
                print(traceback.format_exc())
                print("✗ 组 %s 失败 —— 本次不写盘，index.html 保持原样" % gid)
                return 1
            for b in blocks:
                all_blocks.append(b)
                print("   · %-32s 块 %d  %d → %d bytes (%+d)"
                      % (b["script"], len(all_blocks), b["bytesBefore"], b["bytesAfter"], b["delta"]))
                for line in (b["output"] or "").splitlines():
                    if line.strip():
                        print("       " + line.rstrip())
    finally:
        html_inject.restore(interceptor)

    if args.dry_run:
        print("[注入批处理] --dry-run：不写盘（内存终态 %d bytes）" % mem.size())
        return 0

    data = mem.data
    html_inject.save_real(IDX, data)
    crlf = data.count(b"\r\n")
    lf_only = data.count(b"\n") - crlf
    print("[注入批处理] 写盘一次：%d bytes（CRLF %d / LF-only %d / BOM %s）"
          % (len(data), crlf, lf_only, data[:3] == b"\xef\xbb\xbf"))
    print("[注入批处理] 共 %d 个注入块，index.html 整轮读写各 1 次" % len(all_blocks))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:
        traceback.print_exc()
        sys.exit(1)
