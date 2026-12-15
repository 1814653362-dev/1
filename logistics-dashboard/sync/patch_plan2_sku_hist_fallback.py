# -*- coding: utf-8 -*-
"""patch_plan2_sku_hist_fallback.py -- SKU 视图取不到逐日历史时的兜底（2026-12-15 小丁定）

现象：SPU 细分到 SKU 后，库存预测图只剩一条安全线和几个标记，实际库存线、预测线都没了。
本补丁只动三处，全部在 drawChart() 里：
  ① Y 轴域：原来 `if (!skuOnly)` 把实际线整段排除在 Y 轴之外 —— SKU 视图即便拿到自己的
     逐日台账，也会因为不参与 min/max 被裁到图外。改成「非 SKU 视图，或 SKU 视图但确实拿到了
     历史」才参与。这是让 __P2SKUHIST 真正生效的必要条件，不是新功能。
  ② 新增 SKHNONE 判据：SKU 视图且该 SKU 没有历史。
  ③ SKHNONE 时在图上写一行「该 SKU 暂无逐日历史（自 2026-12-15 起记录）」，不画空图。

幂等：MARK 已在文里即 [skip]，字节不变；任一锚点缺失 [MISS] 退出 0，一个字节都不写。
"""
import io
import os
import sys

IDX = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), 'shandi-v5', 'index.html')
MARK = 'r58-sku-hist-fallback'
CR = '\r\n'

A_OLD = "if (!skuOnly) for (jx = 0; jx < AXD.length; jx++){ if (AXD[jx].k >= a && AXD[jx].k <= b && AXD[jx].v > mxV) mxV = AXD[jx].v; }"
A_NEW = "if (!skuOnly || SKHIST.length) for (jx = 0; jx < AXD.length; jx++){ if (AXD[jx].k >= a && AXD[jx].k <= b && AXD[jx].v > mxV) mxV = AXD[jx].v; }   /* r58-sku-hist-fallback */"

B_OLD = "var SKHIST = (skuOnly && window.__P2SKUHIST) ? skuHistPts(today, m.spu, SELSKU) : [];"
B_NEW = CR.join([
    "var SKHIST = (skuOnly && window.__P2SKUHIST) ? skuHistPts(today, m.spu, SELSKU) : [];",
    "    /* r58-sku-hist-fallback 2026-12-15 小丁定：SKU 视图但该 SKU 没有逐日历史 -> 图上明确写一句，不画空图 */",
    "    var SKHNONE = !!(skuOnly && !SKHIST.length);",
])

C_OLD = "o.push('<defs><linearGradient id=\"p2ActG\" x1=\"0\" y1=\"0\" x2=\"0\" y2=\"1\"><stop offset=\"0\" stop-color=\"rgba(43,155,232,.18)\"/><stop offset=\"1\" stop-color=\"rgba(43,155,232,0)\"/></linearGradient></defs>');"
C_NEW = C_OLD + CR + "    if (SKHNONE) o.push('<text x=\"' + (bx0 + 8).toFixed(1) + '\" y=\"' + (pb - 8).toFixed(1) + '\" font-size=\"12\" fill=\"#94a3b8\">该 SKU 暂无逐日历史（自 2026-12-15 起记录）</text>');"


def main():
    if not os.path.exists(IDX):
        print('[MISS] 找不到 %s，一个字节都不写' % IDX)
        return 0
    raw = io.open(IDX, encoding='utf-8', newline='').read()
    if MARK in raw:
        print('[skip] %s 已存在，字节不变' % MARK)
        return 0
    for name, old in (('A', A_OLD), ('B', B_OLD), ('C', C_OLD)):
        if raw.count(old) != 1:
            print('[MISS] 锚点 %s 命中 %d 次（要求 1），一个字节都不写' % (name, raw.count(old)))
            return 0
    out = raw.replace(A_OLD, A_NEW, 1).replace(B_OLD, B_NEW, 1).replace(C_OLD, C_NEW, 1)
    io.open(IDX, 'w', encoding='utf-8', newline='').write(out)
    print('[OK] 三处已替换：%d B -> %d B' % (len(raw.encode('utf-8')), len(out.encode('utf-8'))))
    return 0


if __name__ == '__main__':
    sys.exit(main())
