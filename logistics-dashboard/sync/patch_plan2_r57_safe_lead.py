# -*- coding: utf-8 -*-
"""patch_plan2_r57_safe_lead.py -- 安全线的海运时效改走回退链（2026-12-15 小丁定）

根因：SAFE_SHIP = Math.round(P.ship) 直接吃全局头程时效（4 条航线均值 + 15 天发运延迟，3店=51），
整条「同店同仓点 -> 店+地区 -> 全店 -> 页面现值」回退链被跳过，安全线虚高
（2302153：T=50 / 安全线 3,469 应为 T=47 / 3,261）。

改为 safeLeadT()：用主表发货记录（window.__engine.getRecords()，发货日期 -> 送达日期）算 P75
  1 同店同仓点近 12 批（样本>=5）  2 店+地区（>=5）  3 全店（>=5）
  4 页面现值：现场读 __landDays + __landDelay，不写死（今天 43/48/59）
  ★ 定仓点（2026-12-15 主管裁决 v2）= 取该款【已入仓】票里票数最多的那个仓点；票数并列最多就算定不下来，
    直接退下一级。**在途票只用于在途展示，不参与时效估计**（在途集合随时点变，同一款 T 会跟着摆）。
    这不是 bug，不许改成「随便挑一个」「取第一个」「取最新一票」。
  ★ 样本范围：1 级 =「店+仓点」近 12 批（不是同款，12-11 原文没写同款；按款级凑不到 5 票）；2/3 级用全部票、不截 12 批。
  ★ 4 级是常量（地区海运 28/33/40 + 清关派送 15），图上标签必须写明「（常量 N 天）」，不与 P75 混显。
安全线、发运日、断货日共用一个 T；P.ship 不再参与（只留它原有的用途）
KR===0（今天就已跌破）时发运标记写「发运 立即」

幂等：MARK 已在文里即 [skip]；任一锚点缺失 [MISS] 退出 0，一个字节都不写
"""
import io, os, sys

IDX = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "shandi-v5", "index.html")
MARK = "r57-safe-lead"
CR = "\r\n"

# ---- A: 全局头程时效 -> 回退链 ---------------------------------------------
A_OLD = "    var SAFE_SHIP = Math.round(P.ship);" + CR
A_NEW = CR.join([
    "    /* 2026-12-15 r57-safe-lead 小丁定：安全线 / 发运日 / 断货日共用一个 T，按 12-11 定的回退链取「海运时效天数」：",
    "       1 同店同仓点近 12 批「发货日 -> 送达日」P75（样本>=5）  2 退「店+地区」P75（>=5）",
    "       3 再退「全店」P75（>=5）  4 仍不足才用页面现值：美西 43 / 美中 48 / 美东 55。",
    "       仓点/地区取自该款当前在途票（6 明细的货件号 -> 主表同一货件号的 warehouse_code / region）；",
    "       仓点取在途货件里票数最多的那个；票数并列最多（如 2302153 在 22 个仓点里 MCI4 3 票、TOL3 3 票并列）",
    "       就算定不下来、直接走 3 —— 这是口径，不是 bug，不许改成随便挑一个（改了 2302153 就不是 3,261）",
    "       不再吃全局头程时效 P.ship（= 4 条航线均值 + 15 天发运延迟，会把整条回退链跳过、安全线虚高）。 */",
    "    function __slData(){   /* 池子只收「发货日 + 送达日」都齐的票；仓点索引收全部票（在途票也要有仓点） */",
    "      var SL = window.__SLSAFE || (window.__SLSAFE = { key: \"\", rc: -1, last: null });",
    "      var rs = [], i, r, s, d, dd, fb, SH = window.__SHIPSHOP || {}, pool = [], byFba = {};",
    "      try { if (window.__engine && typeof window.__engine.getRecords === \"function\") rs = window.__engine.getRecords() || []; } catch (_e1) { rs = []; }",
    "      if (SL.dt && SL.dn === rs.length) return SL.dt;",
    "      for (i = 0; i < rs.length; i++){",
    "        r = rs[i]; fb = String(r.fba || \"\").toUpperCase();",
    "        if (fb) byFba[fb] = { fc: String(r.warehouse_code || \"\").toUpperCase(), reg: r.region || \"\" };",
    "        s = r.ship_date || \"\"; d = r.rc_deliver_date || \"\";",
    "        if (!s || !d) continue;",
    "        dd = Math.round((new Date(d + \"T00:00:00\") - new Date(s + \"T00:00:00\")) / 86400000);",
    "        if (!(dd > 0 && dd < 150)) continue;",
    "        pool.push({ sid: String(SH[fb] || \"\").toUpperCase(), fc: String(r.warehouse_code || \"\").toUpperCase(), reg: r.region || \"\", d: dd, s: s, sk: String(r.sku || \"\").toUpperCase() });",
    "      }",
    "      SL.dt = { pool: pool, byFba: byFba, n: rs.length }; SL.dn = rs.length;",
    "      return SL.dt;",
    "    }",
    "    function __slP75(a){   /* 升序取 P75：ceil(0.75n)-1 位（3店全店 273 票 = 47，与小丁口径一致） */",
    "      if (!a || !a.length) return null;",
    "      var b = a.slice(0).sort(function (x, y) { return x - y; });",
    "      return b[Math.min(b.length - 1, Math.ceil(0.75 * b.length) - 1)];",
    "    }",
    "    function __slHasSpu(cell, up){   /* 主表款号格常是合并的（230918&B06），按 & + , 逐段比 */",
    "      if (!cell || !up) return false;",
    "      if (cell === up) return true;",
    "      var parts = cell.split(/[&+,]/), j;",
    "      for (j = 0; j < parts.length; j++) if (parts[j].trim() === up) return true;",
    "      return false;",
    "    }",
    "    function safeLeadT(sid, spu){",
    "      var uSid = String(sid == null ? \"\" : sid).trim().toUpperCase();",
    "      var uSpu = String(spu == null ? \"\" : spu).trim().toUpperCase();",
    "      var SL = window.__SLSAFE || (window.__SLSAFE = { key: \"\", rc: -1, last: null });",
    "      if (uSpu && SL.key === (uSid + \"|\" + uSpu) && SL.rc === (SL.dn || -1) && SL.last) return SL.last;",
    "      var DT = __slData(), P6 = DT.pool, i, k, x2, nOwn = 0;",
    "      var cntFc = {}, regOfFc = {}, fc = \"\", reg = \"\";",
    "      /* 2026-12-15 v2 小丁定：仓点 = 该款【已入仓】票里票数最多的那个（在途票只用于在途展示，不参与时效估计）。",
    "         理由：在途集合随时点变，同一款 T 会在 50/52/56 之间摆 —— 时效估计只认真实送达。",
    "         票数并列最多 = 定不下来，直接退下一级；不许改成「随便挑一个」。 */",
    "      for (i = 0; i < P6.length; i++){",
    "        x2 = P6[i];",
    "        if (uSid && x2.sid !== uSid) continue;",
    "        if (!__slHasSpu(x2.sk, uSpu)) continue;",
    "        nOwn++;",
    "        if (x2.fc){ cntFc[x2.fc] = (cntFc[x2.fc] || 0) + 1; regOfFc[x2.fc] = x2.reg; }",
    "      }",
    "      var fcArr = [], tie = false;",
    "      for (k in cntFc) fcArr.push([k, cntFc[k]]);",
    "      fcArr.sort(function (a, b){ return b[1] - a[1]; });",
    "      if (fcArr.length && fcArr.length > 1 && fcArr[1][1] === fcArr[0][1]) tie = true;",
    "      if (fcArr.length && !tie) fc = fcArr[0][0];",
    "      if (fc) reg = regOfFc[fc] || \"\";   /* 地区从仓点带出来；仓点定不下来就不谈地区，直接走全店 */",
    "      var LD = window.__landDays || {}, LDEL = (window.__landDelay == null ? 15 : window.__landDelay);",
    "      var DEF = { us_west: (LD.us_west || 28) + LDEL, us_central: (LD.us_central || 33) + LDEL, us_east: (LD.us_east || 40) + LDEL };",
    "      var list, res = null, lvl = 4, n = 0;   /* 4 = 页面现值（现场读，不冻结） */",
    "      if (fc){",
    "        list = [];",
    "        for (i = 0; i < P6.length; i++){ if (P6[i].fc === fc && (!uSid || P6[i].sid === uSid)) list.push(P6[i]); }",
    "        list.sort(function (p, q){ return p.s < q.s ? 1 : (p.s > q.s ? -1 : 0); });",
    "        list = list.slice(0, 12);",
    "        if (list.length >= 5){ res = __slP75(list.map(function (z){ return z.d; })); lvl = 1; n = list.length; }",
    "      }",
    "      if (res == null && reg){",
    "        list = [];",
    "        for (i = 0; i < P6.length; i++){ if (P6[i].reg === reg && (!uSid || P6[i].sid === uSid)) list.push(P6[i]); }",
    "        if (list.length >= 5){ res = __slP75(list.map(function (z){ return z.d; })); lvl = 2; n = list.length; }",
    "      }",
    "      if (res == null){",
    "        list = [];",
    "        for (i = 0; i < P6.length; i++){ if (!uSid || P6[i].sid === uSid) list.push(P6[i]); }",
    "        if (list.length >= 5){ res = __slP75(list.map(function (z){ return z.d; })); lvl = 3; n = list.length; }",
    "      }",
    "      if (res == null){ res = DEF[reg] || 48; lvl = 4; n = nOwn; }",
    "      var out = { days: Math.max(5, Math.min(365, Math.round(res))), lvl: lvl, n: n, fc: fc, reg: reg, nOwn: nOwn };",
    "      if (uSpu){ SL.key = uSid + \"|\" + uSpu; SL.rc = SL.dn || -1; SL.last = out; }",
    "      return out;",
    "    }",
    "    var SAFE_T = safeLeadT(SID, (m && m.spu) || CURSPU || \"\");",
    "    var SAFE_SHIP = SAFE_T.days;",
]) + CR   # 末尾必须带 CR：A_OLD 是整行（含 CR），少了它会把下一行 SAFE_RATE 粘到同一行

# ---- A2: 旧注释同步（口径已经变了，留着就是错的） ----------------------------
A2_OLD = "断货日 = 发运日 + 海运时效（页面头程时效天数）。"
A2_NEW = "断货日 = 发运日 + 海运时效（r57 起与安全线共用同一个 T，不再取页面头程时效）。"

# ---- B: SAFE_LEAD 兜底不再吃 P.ship -----------------------------------------
B_OLD = "    var SAFE_LEAD = (isFinite(SAFE_SHIP) && SAFE_SHIP > 0) ? SAFE_SHIP : Math.round(P.ship);" + CR
B_NEW = "    var SAFE_LEAD = (isFinite(SAFE_SHIP) && SAFE_SHIP > 0) ? SAFE_SHIP : 48;   /* r57-safe-lead：兜底不再取 P.ship */" + CR

# ---- B2: 断货日那行注释同步 --------------------------------------------------
B2_OLD = "页面当前用的是物流板块带出的头程时效 P.ship"
B2_NEW = "r57 起同用 safeLeadT() 的回退链，与安全线同一个 T"

# ---- C: 今天就跌破时写「立即」 -----------------------------------------------
C_OLD = "      o.push('<text x=\"' + (_rx + 4).toFixed(1) + '\" y=\"' + (pt + 12) + '\" font-size=\"11\" font-weight=\"600\" fill=\"#B45309\">发运 ' + pad2(_rd.getMonth() + 1) + '-' + pad2(_rd.getDate()) + '</text>');" + CR
C_NEW = "".join([
    "      /* r57-safe-lead：今天就已跌破安全线（KR=0）写「立即」，不再显示成未来某天 */" + CR,
    "      var _rlt = (KR === 0) ? \"立即\" : (pad2(_rd.getMonth() + 1) + \"-\" + pad2(_rd.getDate()));" + CR,
    "      o.push('<text x=\"' + (_rx + 4).toFixed(1) + '\" y=\"' + (pt + 12) + '\" font-size=\"11\" font-weight=\"600\" fill=\"#B45309\">发运 ' + _rlt + '</text>');" + CR,
])

# ---- D: CHART 带出安全线取值级别（只为核对，界面不显示） ---------------------
D_OLD = "safeLead: SAFE_LEAD, sBase: sBase,"
D_NEW = "safeLead: SAFE_LEAD, safeLvl: SAFE_T.lvl, safeN: SAFE_T.n, safeFc: SAFE_T.fc, sBase: sBase,"


# ---- E/F: 圆点日（首次 sim<=0）带出去，卡片断货日跟着它走 --------------------
E_OLD = "      var outs = [], k0z = null, qz;" + CR
E_NEW = "      var outs = [], k0z = null, OUTDOT = null, qz;   /* r57：OUTDOT = 圆点那天，卡片断货日跟着它 */" + CR
F_OLD = "      if (k0z != null && k0z >= a && k0z <= b) outs.push(k0z);" + CR
F_NEW = "      if (k0z != null && k0z >= a && k0z <= b){ outs.push(k0z); OUTDOT = k0z; }" + CR

# ---- G: CHART 带出圆点日 -----------------------------------------------------
G_OLD = "outK: OUTK, outDate: (OUTK != null ? ymd(addDays(today, OUTK)) : null),"
G_NEW = "outK: OUTK, outDate: (OUTK != null ? ymd(addDays(today, OUTK)) : null), outDotK: OUTDOT, outDotDate: (OUTDOT != null ? ymd(addDays(today, OUTDOT)) : null),"

# ---- H: 发运日行去掉口径句「跌破安全线，」，预计断货日跟着圆点 ---------------
H_OLD = "      R(\"发运日\", \"跌破安全线，今天发运；预计 \" + (c.outDate || ymd(_rd2)) + \" 断货\", \"#B45309\");" + CR
H_NEW = "      R(\"发运日\", \"今天发运；预计 \" + (c.outDotDate || c.outDate || ymd(_rd2)) + \" 断货\", \"#B45309\");" + CR

# ---- J: ④ 兜底（页面现值常量）时，图上安全线标签要写明「常量」 ---------------
J_OLD = ">安全线 ' + fnum2(SAFE) + '</text>');" + CR
J_NEW = ">安全线 ' + fnum2(SAFE) + (SAFE_T.lvl === 4 ? '（常量 ' + SAFE_SHIP + ' 天）' : '') + '</text>');" + CR

# ---- I: 断货日行的触发日与文案都跟着圆点 -------------------------------------
I_OLD = "    if (c.outK != null && d === c.outK) R(\"断货日\", (c.outDate || \"\") + \"（发运日 + 海运时效 \" + (c.safeLead || \"\") + \" 天，不含逾期重推）\", \"#D1495B\");" + CR
I_NEW = "".join([
    "    /* r57：断货日 = 圆点那天（首次 sim<=0）；曲线没触 0 时才退回 OUTK */" + CR,
    "    var _odk = (c.outDotK != null) ? c.outDotK : c.outK;" + CR,
    "    if (_odk != null && d === _odk) R(\"断货日\", (c.outDotDate || c.outDate || \"\"), \"#D1495B\");" + CR,
])

def main():
    if not os.path.exists(IDX):
        print("[MISS] no index.html: %s" % IDX)
        return 0
    t = io.open(IDX, encoding="utf-8", newline="").read()
    if MARK in t:
        print("[skip] already patched: %s" % IDX)
        return 0
    miss = []
    for nm, anc in (("A SAFE_SHIP", A_OLD), ("A2 注释", A2_OLD), ("B SAFE_LEAD", B_OLD),
                    ("B2 注释", B2_OLD), ("C 发运标签", C_OLD), ("D CHART", D_OLD),
                    ("E 圆点变量", E_OLD), ("F 圆点记下", F_OLD), ("G CHART圆点日", G_OLD),
                    ("H 发运日行", H_OLD), ("I 断货日行", I_OLD), ("J 常量标注", J_OLD)):
        if anc not in t:
            miss.append(nm)
    if miss:
        print("[MISS] anchors missing: %s (no byte changed)" % ", ".join(miss))
        return 0
    out = t
    for o, n in ((A_OLD, A_NEW), (A2_OLD, A2_NEW), (B_OLD, B_NEW), (B2_OLD, B2_NEW), (C_OLD, C_NEW), (D_OLD, D_NEW),
                 (E_OLD, E_NEW), (F_OLD, F_NEW), (G_OLD, G_NEW), (H_OLD, H_NEW), (I_OLD, I_NEW), (J_OLD, J_NEW)):
        if out.count(o) != 1:
            print("[MISS] anchor not unique: %r" % o[:60])
            return 0
        out = out.replace(o, n, 1)
    tmp = IDX + ".r57tmp"
    io.open(tmp, "w", encoding="utf-8", newline="").write(out)
    os.replace(tmp, IDX)
    print("[ok] %d -> %d (%+d)  %s" % (len(t), len(out), len(out) - len(t), IDX))
    return 0


if __name__ == "__main__":
    sys.exit(main())
