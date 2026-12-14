# -*- coding: utf-8 -*-
"""patch_plan2_r53_safety.py —— 计划板块：库存安全线 + 跌破安全线的补货下单日 + 断货日按「不含逾期重推」算
2026-12-11 r53 小丁定：
  ③ 安全线 = 海运时效天数 × 预测日销，画紫色水平虚线；
  ④ 跌破安全线的那一天 = 发运/下单日（橙色竖线+点）；发运日与断货日都只认「不含逾期重推」的库存线 ——
     逾期票（原到仓日已过、被 __tmPushPast 推到「今天+中位」的那几票）不许把断货日往后推；
  ⑤ 悬停显示安全线、补货下单日、断货日。
写法与现成补丁一致：BASE = dirname(__file__)（容器里 /app），写回只 open(IDX,"w")，交给 html_inject 的内存拦截。
幂等：MARK 已在文里就 [skip]；锚点缺失即 [MISS] 退出，不动文件。
"""
import hashlib, io, os, sys
try:
    sys.stdout.reconfigure(encoding="utf-8")
except AttributeError:
    pass
BASE = os.path.dirname(os.path.abspath(__file__))

def _find_idx():
    """与现成补丁同一套定位：容器里 BASE=/app，构建目录就是 BASE/shandi-v5。
    P53_IDX 只给本地自检用（指向副本），夜链一律走 BASE。"""
    env = os.environ.get("P53_IDX")
    if env and os.path.isfile(env):
        return env
    for cand in (os.path.join(BASE, "shandi-v5", "index.html"),
                 os.path.join(BASE, "index.html")):
        if os.path.isfile(cand):
            return cand
    return None

IDX = _find_idx()
if not IDX:
    raise SystemExit("[MISS] 找不到 index.html（BASE=%s）" % BASE)
raw = io.open(IDX, encoding="utf-8", newline="").read()
crlf = raw.count("\r\n") > 0
t = raw.replace("\r\n", "\n")
before = hashlib.md5(t.encode("utf-8")).hexdigest()
_MARK = "r53 小丁定：库存安全线 + 补货时间点"
if _MARK in t:
    print("[skip] R53-3/4/5/6/7 已打过（幂等）")
    sys.exit(0)

def rep(old, new, tag):
    global t
    if t.count(old) == 0:
        if new and t.count(new) >= 1:
            print("[skip] %s" % tag); return
        raise SystemExit("[MISS] %s" % tag)
    if t.count(old) != 1:
        raise SystemExit("[AMBIG] %s x%d" % (tag, t.count(old)))
    t = t.replace(old, new, 1)
    print("[ok] %s" % tag)


NOLATE_FN = '''  /* ===== 2026-12-11 r53 小丁定（④）：不含逾期重推的到货事件 =====
     逾期票 = 原到仓日（发货日 + 该地区海运天数 + 清关派送天）已经过去、被 __tmPushPast
     推到「今天 + 实测中位天数」的那几票。这条口径下它们不进未来到货 ——
     发运日 / 断货日不许靠逾期票往后推。未逾期的票照原口径（同 arr6Of）。 */
  function arr6NoLate(T, today){
    var out = [], byK = {}, i, l, mm, raw, k, ev, fb;
    if (!T || !T.lines) return out;
    for (i = 0; i < T.lines.length; i++){
      l = T.lines[i]; mm = l.meta || {};
      if (mm.deliver || !mm.ship) continue;                 /* 已到仓：本来就不在在途口径里 */
      raw = addDaysStr(mm.ship, (landDays[mm.region] || 40) + DEPARTURE_DELAY);
      if (__tmPushPast(raw) !== raw) continue;              /* 逾期票：剔除 */
      k = dayDiff(today, parseYmd(raw));
      if (k == null || !isFinite(k)) continue;
      if (k < 0) k = 0;
      ev = byK[k];
      if (!ev){ ev = byK[k] = { k: k, qty: 0, fbas: [], date: raw, dates: [], late: 0 }; out.push(ev); }
      ev.qty += num(l.qty, 0);
      fb = String(l.fba || "");
      if (fb && ev.fbas.indexOf(fb) < 0) ev.fbas.push(fb);
    }
    out.sort(function(p, q){ return p.k - q.k; });
    return out;
  }
'''
rep('  /* ===== 2026-12-09 r19：逐票到货事件取值（同一天一票一条，arr6 已按 k 排序） ===== */',
    NOLATE_FN + '  /* ===== 2026-12-09 r19：逐票到货事件取值（同一天一票一条，arr6 已按 k 排序） ===== */',
    'R53-6 arr6NoLate 辅助')

ZERO_OLD = '''  function zeroDayOf(m, cap){
    if (m.daily <= 0) return null;
    if (m.avail <= 0) return 0;
    var st = m.avail;
    for (var d = 1; d < cap; d++){
      st -= m.daily;
      st += arrQtyAt(m, d);
      if (st <= 0) return d;
    }
    return null;
  }'''
ZERO_NEW = '''  /* r53 ④：断货日按「不含逾期重推」的到货事件算（A 由调用方给 arr6NoLate；不给就退回 m.arr6） */
  function zeroDayOf(m, cap, A){
    if (m.daily <= 0) return null;
    if (m.avail <= 0) return 0;
    var Q = (A && A.length) ? A : (m.arr6 || []), qk = {}, qi;
    for (qi = 0; qi < Q.length; qi++) qk[Q[qi].k] = (Number(Q[qi].qty) || 0);
    var st = m.avail;
    for (var d = 1; d < cap; d++){
      st -= m.daily;
      st += (qk[d] || 0);
      if (st <= 0) return d;
    }
    return null;
  }'''
rep(ZERO_OLD, ZERO_NEW, 'R53-7 zeroDayOf 改走 no-late')

rep('    rows.forEach(function(m){ m.zeroDay = zeroDayOf(m, DAYS_MAX); });',
    '''    /* r53 ④：断货风险也按不含逾期重推的到货事件算（与曲线上的断货点同一口径） */
    var _nlShop = arr6NoLate(window.__skuTransitOf ? window.__skuTransitOf("", SID) : null, today);
    rows.forEach(function(m){ m.zeroDay = zeroDayOf(m, DAYS_MAX, _nlShop); });''',
    'R53-7b zeroDay 调用点传 no-late')

SAFE_BLOCK = '''    /* ===== 2026-12-11 r53 小丁定：库存安全线 + 补货时间点 =====
       安全线 = 海运时效天数 × 预测日销（当天口径），画水平参考线。
       发运日 = 库存线（先加到货、再扣日销）第一个跌破安全线的日子 -> 橙色竖线 + 点。
       断货日 = 发运日 + 海运时效（页面头程时效天数）。
       ④ 两条线都只认「不含逾期重推」的库存线：逾期票不进未来到货，不许靠它们把断货日往后推。
          画出来的预测线本身不动。 */
    var SAFE_SHIP = Math.round(P.ship);
    var SAFE_RATE = (SK && SK.rate && SK.rate[0] != null) ? SK.rate[0] : ((DR && DR[0] != null) ? DR[0] : m.daily);
    var SAFE = (isFinite(SAFE_SHIP) && SAFE_SHIP > 0 && isFinite(SAFE_RATE) && SAFE_RATE > 0)
      ? Math.round(SAFE_SHIP * SAFE_RATE) : null;
    var T6nl = (typeof window.__skuTransitOf === "function") ? window.__skuTransitOf(m.spu, SID) : null;
    var T6sk = (skuOnly && typeof window.__skuTransitOfSku === "function") ? window.__skuTransitOfSku(SELSKU, SID) : null;
    var NLARR = arr6NoLate(T6nl, today);
    var SKARR2 = skuOnly ? arr6NoLate(T6sk, today) : null;
    var SK2 = (skuOnly && SKARR2) ? skuPath(SID, m.spu, SELSKU, today, days, SKARR2) : null;
    var NLSIM = (SK2 && SK2.sim) ? SK2.sim
      : series({ buy: m.buy, avail: m.avail, daily: m.daily, arr6: NLARR }, days, ANC, DR).sim;
    var KR = null, _kr;
    if (SAFE != null){
      for (_kr = Math.max(a, 0); _kr <= b; _kr++){
        if (NLSIM[_kr] == null) continue;
        if (NLSIM[_kr] < SAFE && (_kr === 0 || NLSIM[_kr - 1] == null || NLSIM[_kr - 1] >= SAFE)){ KR = _kr; break; }
      }
    }
    /* 断货日 = 发运日 + 海运时效（口径：近 12 批 P75；页面当前用的是物流板块带出的头程时效 P.ship） */
    var SAFE_LEAD = (isFinite(SAFE_SHIP) && SAFE_SHIP > 0) ? SAFE_SHIP : Math.round(P.ship);
    var OUTK = (KR != null && isFinite(SAFE_LEAD) && SAFE_LEAD > 0) ? (KR + SAFE_LEAD) : null;
    if (!flat && SAFE != null){
      var _sy = Y(SAFE);
      if (_sy >= pt - 0.5 && _sy <= pb + 0.5){
        o.push('<line class="p2safe" x1="' + bx0 + '" y1="' + _sy.toFixed(1) + '" x2="' + bx1 + '" y2="' + _sy.toFixed(1) + '" stroke="#8B5CF6" stroke-width="1.5" stroke-dasharray="6 4" opacity=".9"/>');
        o.push('<text x="' + (bx1 - 2) + '" y="' + (_sy - 5).toFixed(1) + '" text-anchor="end" font-size="11" font-weight="600" fill="#7C3AED">安全线 ' + fnum2(SAFE) + '</text>');
      }
    }
    if (!flat && KR != null){
      var _rx = X(KR), _ry = Y(s.sim[KR] != null ? s.sim[KR] : NLSIM[KR]);
      o.push('<line class="p2reorder" x1="' + _rx.toFixed(1) + '" y1="' + pt + '" x2="' + _rx.toFixed(1) + '" y2="' + pb + '" stroke="#F59E0B" stroke-width="1.5" stroke-dasharray="4 3" opacity=".95"/>');
      o.push('<circle cx="' + _rx.toFixed(1) + '" cy="' + _ry.toFixed(1) + '" r="4" fill="#F59E0B" stroke="#ffffff" stroke-width="1.5"/>');
      var _rd = addDays(today, KR);
      o.push('<text x="' + (_rx + 4).toFixed(1) + '" y="' + (pt + 12) + '" font-size="11" font-weight="600" fill="#B45309">发运 ' + pad2(_rd.getMonth() + 1) + '-' + pad2(_rd.getDate()) + '</text>');
    }
'''
rep('    /* 2026-12-04 视觉定稿：段边界 1px 虚线 rgba(15,23,42,.10)，纵向铺满（画在网格之上） */',
    SAFE_BLOCK + '    /* 2026-12-04 视觉定稿：段边界 1px 虚线 rgba(15,23,42,.10)，纵向铺满（画在网格之上） */',
    'R53-3 安全线+补货点绘制')

OUT_OLD = '''      if (a === 0 && s.base[0] != null && s.base[0] <= 0) outs.push(0);
      for (i = Math.max(1, a); i <= b && outs.length < 3; i++){
        if (s.base[i] != null && s.base[i - 1] != null && s.base[i] <= 0 && s.base[i - 1] > 0 && outs.indexOf(i) < 0) outs.push(i);
      }'''
OUT_NEW = '''      /* r53 口径：断货日 = 发运日 + 海运时效（不再取零交叉点，避免被逾期票推后） */
      if (OUTK != null && OUTK >= a && OUTK <= b) outs.push(OUTK);'''
rep(OUT_OLD, OUT_NEW, 'R53-6b 断货点改走 no-late')

rep('skRate: (SK && SK.rate) ? SK.rate : null,',
    'skRate: (SK && SK.rate) ? SK.rate : null, safe: SAFE, safeShip: SAFE_SHIP, safeRate: SAFE_RATE, reorderK: KR, outK: OUTK, outDate: (OUTK != null ? ymd(addDays(today, OUTK)) : null), safeLead: SAFE_LEAD,',
    'R53-4 CHART 带上安全线/补货日/断货日')

rep('    if (sv != null) R("实际日销", fnum2(sv) + "<em>双</em>", "#5c6b7a");',
    '    if (sv != null) R("实际日销", fnum2(sv) + "<em>双</em>", "#5c6b7a");\n'
    '    /* r53：悬停要能看出安全线数值与它用的时效天数 */\n'
    '    if (c.safe != null && isFinite(c.safe)) R("安全线", fnum2(c.safe) + "<em>双</em>（海运 " + c.safeShip + " 天 × 日销 " + fnum2(c.safeRate) + "）", "#7C3AED");\n'
    '    if (c.reorderK != null && d === c.reorderK){\n'
    '      var _rd2 = addDays(c.today, c.reorderK + (c.safeLead || c.safeShip || 0));\n'
    '      R("发运日", "跌破安全线，今天发运；预计 " + (c.outDate || ymd(_rd2)) + " 断货", "#B45309");\n'
    '    }\n'
    '    if (c.outK != null && d === c.outK) R("断货日", (c.outDate || "") + "（发运日 + 海运时效 " + (c.safeLead || "") + " 天，不含逾期重推）", "#D1495B");',
    'R53-5 悬停显示安全线/补货日/断货日')

if crlf:
    t = t.replace("\n", "\r\n")
# 必须直写 IDX：inject_batch 用 html_inject 把「对 index.html 的 open」劫持到内存，
# 走 tmp + os.replace 会绕过拦截直接落盘（夜链里会被最后一次 save_real 覆盖，dry-run 也挡不住写盘）。
io.open(IDX, "w", encoding="utf-8", newline="").write(t)
print("before md5", before)
print("after  md5", hashlib.md5(t.encode("utf-8")).hexdigest(), len(t.encode("utf-8")), "B")
