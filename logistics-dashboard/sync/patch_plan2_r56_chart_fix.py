# -*- coding: utf-8 -*-
"""patch_plan2_r56_chart_fix.py —— 计划板块「SPU 库存预测」图三处展示修正（2026-12-15 小丁 14:38 群里要）

① 实际库存线恢复视觉权重：stroke-width 2 -> 2.5（只改粗细，颜色 #2B9BE8、实线属性都不动）；
② 详细日数据卡片里「安全线 …双（海运 N 天 × 日销 N）」整行删掉（连 r53 那行注释一起，不留空行）；
   图上的紫色安全线保留不动，安全线数值与算法不归本补丁管；
③ 断货点改画在预测虚线上：取预测库存线首次触 0 的那一天，标记落在那一天的曲线点上；
   曲线本期没触 0（无预测段/无数据）时退回 r53 的 OUTK 口径。图例「断货时间点」不动。

幂等：MARK 已在文里即 [skip]、字节不变；任一锚点缺失打 [MISS] 并退出 0（不打断夜链）。
"""
import io, os, sys

IDX = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "shandi-v5", "index.html")
MARK = "r56 p2out-on-sim"
CR = "\r\n"

A_OLD = r"""stroke="' + COL.act + '" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>');"""
A_NEW = r"""stroke="' + COL.act + '" stroke-width="2.5" stroke-linejoin="round" stroke-linecap="round"/>');"""

B_OLD = ('    /* r53：悬停要能看出安全线数值与它用的时效天数 */' + CR
         + '    if (c.safe != null && isFinite(c.safe)) R("安全线", fnum2(c.safe) + "<em>双</em>（海运 " + c.safeShip + " 天 × 日销 " + fnum2(c.safeRate) + "）", "#7C3AED");' + CR)

C_OLD = ('    if (LEG.out && (!skuOnly || SK)){' + CR
         + '      var outs = [];' + CR
         + '      /* r53 口径：断货日 = 发运日 + 海运时效（不再取零交叉点，避免被逾期票推后） */' + CR
         + '      if (OUTK != null && OUTK >= a && OUTK <= b) outs.push(OUTK);' + CR
         + '      for (i = 0; i < outs.length && i < 3; i++) o.push(odot(X(outs[i]), y0));' + CR
         + '    }' + CR)

C_NEW = ('    if (LEG.out && (!skuOnly || SK)){' + CR
         + '      /* 2026-12-15 r56 p2out-on-sim：断货点画在预测虚线上 —— 取预测库存线首次触 0 的那一天，' + CR
         + '         让标记贴着虚线的端点/交点，不再拿「发运日+海运时效」当坐标区底部的独立标记（那样跟曲线脱开）；' + CR
         + '         曲线本期没触 0（无预测段/无数据）时退回 r53 的 OUTK 口径。 */' + CR
         + '      var outs = [], k0z = null, qz;' + CR
         + '      for (qz = Math.max(a, 0); qz <= b; qz++){' + CR
         + '        if (s && s.sim && s.sim[qz] != null && isFinite(s.sim[qz]) && s.sim[qz] <= 0){ k0z = qz; break; }' + CR
         + '      }' + CR
         + '      if (k0z == null && OUTK != null) k0z = OUTK;' + CR
         + '      if (k0z != null && k0z >= a && k0z <= b) outs.push(k0z);' + CR
         + '      for (i = 0; i < outs.length && i < 3; i++) o.push(odot(X(outs[i]), Y(0)));' + CR
         + '    }' + CR)

def main():
    if not os.path.exists(IDX):
        print("[MISS] no index.html: %s" % IDX)
        return 0
    t = io.open(IDX, encoding="utf-8", newline="").read()
    if MARK in t:
        print("[skip] already patched: %s" % IDX)
        return 0
    miss = []
    if A_OLD not in t: miss.append("A 实际库存线")
    if B_OLD not in t: miss.append("B 安全线卡片行")
    if C_OLD not in t: miss.append("C 断货点块")
    if miss:
        print("[MISS] anchors missing: %s (no byte changed)" % ", ".join(miss))
        return 0
    out = t.replace(A_OLD, A_NEW, 1)
    out = out.replace(B_OLD, "", 1)
    out = out.replace(C_OLD, C_NEW, 1)
    tmp = IDX + ".r56tmp"
    io.open(tmp, "w", encoding="utf-8", newline="").write(out)
    os.replace(tmp, IDX)
    print("[ok] %d -> %d (%+d)  %s" % (len(t), len(out), len(out) - len(t), IDX))
    return 0

if __name__ == "__main__":
    sys.exit(main())
