# -*- coding: utf-8 -*-
"""patch_local_wh_age_export.py —— 国内仓库龄明细卡加「导出」(XLSX)

小丁 2026-12-14 17:36 群里要：物流中心 →「国内仓库数量与库龄结构汇总」→ 点库龄色段弹出的
明细卡（标题形如「361天以上 | 19,671 双 · 122 个款号」，表体两列 款号 SPU / 库存）
右上角紧挨 × 加一个「导出」按钮，导出为 XLSX；导出内容＝当前卡片实际展示的行，
列＝卡片那两列，首行抬头写 范围/库龄段/数据日期；文件名带段名与日期；纯前端生成、
不引第三方库、不发请求；卡片其它内容与样式不动。

实现要点
· 复用页面现成的 Excel 生成能力 makeExcel(rows)（SKU 在途明细导出在用它）+ triggerDownload。
  这两个函数在 FBA/SKU 那个 <script> 块里，国内仓弹窗是另一个 <script> 块取不到 →
  本补丁在 makeExcel 旁把两者挂到 window（__lcMakeExcel / __lcTriggerDownload）。
· 导出内容＝弹窗里正在显示的那些行（同一批 top 行 + 若有「其余 N 个款号」聚合行），
  不导全量、不导其它段；段名与行数据都来自同一次 openLocalAgeCard 的入参，不重算。
· 按钮用独立类名 lc-modal-export（视觉参数与 .lc-modal-x 同一套），**不能复用 lc-modal-x**：
  关闭处理器是 card.querySelector(".lc-modal-x")，取第一个匹配，复用会让 × 的处理器绑到导出按钮上
  （2026-12-14 实测踩过：点导出＝导出完立刻被关，真 × 失效）。
· 幂等：MARK=lc-modal-export 已存在即跳过、字节不变；锚点缺失打 MISS 并退出 0（不打断夜链）。
"""
import io, os, sys

IDX = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "shandi-v5", "index.html")
MARK = "lc-modal-export"
CR = "\r\n"

ANCHOR_EXCEL = '  function makeExcel(rows) {'
NEW_EXCEL = (
    '  /* 2026-12-14 r55：国内仓库龄明细卡「导出」要用现成的 Excel 能力；弹窗是独立 script 块取不到本块函数 */' + CR
    + '  try { window.__lcMakeExcel = makeExcel; window.__lcTriggerDownload = triggerDownload; } catch (_e) {}' + CR
    + ANCHOR_EXCEL
)

ANCHOR_OPEN = '    function openLocalAgeCard(seg){'
NEW_FUNCS = CR.join([
    '    /* 2026-12-14 r55：国内仓库龄明细卡「导出」——原样导当前卡片显示的行，不重算、不扩段 */',
    '    function lcExportDate(){',
    '      var D = window.__LOCALAGE || {};',
    '      var s = D.asOf || D.date || D.updatedAt || "";',
    '      if(!s){',
    '        var n = document.querySelector("#lv1WhLayer [data-asof]");',
    '        if(n) s = n.getAttribute("data-asof") || n.textContent || "";',
    '      }',
    '      s = String(s || "").replace(/[^0-9-]/g, "");',
    '      if(/^\\d{4}-\\d{2}-\\d{2}$/.test(s)) return s;',
    '      try { return new Date().toLocaleDateString("sv-SE", { timeZone: "Asia/Shanghai" }); }',
    '      catch(_e){ return new Date().toISOString().slice(0, 10); }',
    '    }',
    '    function exportLocalAgeCard(band, top, rest, restSpu){',
    '      var mk = window.__lcMakeExcel, dl = window.__lcTriggerDownload;',
    '      if(typeof mk !== "function" || typeof dl !== "function"){',
    '        console.error("[lc] 导出能力未就绪：__lcMakeExcel/__lcTriggerDownload 缺失");',
    '        return;',
    '      }',
    '      var date = lcExportDate(), label = String((band && band.label) || "");',
    '      var rows = [];',
    '      rows.push(["国内仓库龄 · " + label + " · 数据日期 " + date + " · 范围：环新/TK/Temu/Shein 国内仓", ""]);',
    '      rows.push(["款号 SPU", "库存"]);',
    '      for(var i = 0; i < top.length; i++) rows.push([String(top[i][0]), top[i][1]]);',
    '      if(rest > 0) rows.push(["其余 " + restSpu + " 个款号", rest]);',
    '      var name = "国内仓库龄_" + label + "_" + date + ".xlsx";',
    '      dl(null, name, "application/vnd.ms-excel", mk(rows));',
    '    }',
]) + CR + ANCHOR_OPEN

OLD_X = """        + '<button type="button" class="lc-modal-x" aria-label="关闭">×</button></div>'"""
NEW_X = CR.join([
    """        + '<button type="button" class="lc-modal-export" aria-label="导出本段明细">导出</button>'""",
    """        + '<button type="button" class="lc-modal-x" aria-label="关闭">×</button></div>'""",
])

OLD_BIND = CR.join([
    '      card.querySelector(".lc-modal-x").addEventListener("click", function(e){',
    '        e.stopPropagation(); closeLocalAgeCard();',
    '      });',
])
NEW_BIND = OLD_BIND + CR + CR.join([
    '      var xbtn = card.querySelector(".lc-modal-export");',
    '      if(xbtn) xbtn.addEventListener("click", function(e){',
    '        e.stopPropagation();',
    '        if(xbtn.disabled) return;',
    '        xbtn.disabled = true;',
    '        try { exportLocalAgeCard(band, top, rest, restSpu); }',
    '        catch(err){ console.error("[lc] 导出异常:", err); }',
    '        finally { setTimeout(function(){ xbtn.disabled = false; }, 600); }',
    '      });',
])

ANCHOR_CSS = '#lv1WhLayer .lc-modal-x:hover{background:#dbeafe;}'
NEW_CSS = ANCHOR_CSS + CR + CR.join([
    '/* 2026-12-14 r55：国内仓库龄明细卡「导出」按钮——视觉参数与 .lc-modal-x 同一套，类名独立 */',
    '#lv1WhLayer .lc-modal-export{margin-left:auto;width:auto;min-width:0;padding:0 12px;height:28px;min-height:0;',
    '  border:0;border-radius:8px;background:#eef4fa;color:#0d3b5c;font-size:12.5px;font-weight:600;line-height:1;',
    '  cursor:pointer;display:inline-flex;align-items:center;justify-content:center;white-space:nowrap;',
    '  font-variant-numeric:tabular-nums;}',
    '#lv1WhLayer .lc-modal-export:hover{background:#dbeafe;}',
    '#lv1WhLayer .lc-modal-export[disabled]{opacity:.6;cursor:default;}',
    '#lv1WhLayer .lc-modal-hd .lc-modal-export + .lc-modal-x{margin-left:8px;}',
])


def main():
    raw = io.open(IDX, "r", encoding="utf-8", newline="").read()
    if MARK in raw and "__lcMakeExcel" in raw:
        print("[skip] already patched: " + IDX)
        return 0
    miss = []
    for name, anchor in (("ANCHOR_EXCEL", ANCHOR_EXCEL), ("ANCHOR_OPEN", ANCHOR_OPEN),
                         ("OLD_X", OLD_X), ("OLD_BIND", OLD_BIND), ("ANCHOR_CSS", ANCHOR_CSS)):
        if raw.count(anchor) != 1:
            miss.append("%s 命中 %d 次" % (name, raw.count(anchor)))
    if miss:
        print("[MISS] 锚点异常，未改动：" + "；".join(miss) + " -> " + IDX)
        return 0
    before = len(raw.encode("utf-8"))
    out = raw.replace(ANCHOR_EXCEL, NEW_EXCEL, 1)
    out = out.replace(ANCHOR_OPEN, NEW_FUNCS, 1)
    out = out.replace(OLD_X, NEW_X, 1)
    out = out.replace(OLD_BIND, NEW_BIND, 1)
    out = out.replace(ANCHOR_CSS, NEW_CSS, 1)
    assert out != raw
    io.open(IDX, "w", encoding="utf-8", newline="").write(out)
    after = len(out.encode("utf-8"))
    print("[ok] patched %s  %d -> %d bytes (%+d)" % (IDX, before, after, after - before))
    return 0


if __name__ == "__main__":
    sys.exit(main())
