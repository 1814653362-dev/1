# -*- coding: utf-8 -*-
"""patch_plan2_r53_sku_hist.py —— 计划板块：SKU 视图 X 起点收到 -30，历史段读 SKU 日末台账（window.__P2SKUHIST）
IDX 可用 P53_IDX 指向副本做自检。
"""
import hashlib, io, os, sys
try:
    sys.stdout.reconfigure(encoding="utf-8")
except AttributeError:
    pass
BASE = os.path.dirname(os.path.abspath(__file__))

def _find_idx():
    """与现成补丁同一套定位：容器里 BASE=/app，构建目录就是 BASE/shandi-v5。
    P53_IDX 只给本地自检用（指向副本），线上/夜链一律走 BASE。"""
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
# 幂等守卫：本补丁的插入块已在文里就不再打一遍（夜链会反复跑同一个 group）
_MARK = "window.__P2SKUHIST = { d:["
if _MARK in t:
    print("[skip] R53-2 已打过（幂等）")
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

HISTFN = '''  /* 2026-12-11 r53 小丁定：SKU 视图的历史段读现成的 SKU 日末台账（缺天断段，不补 0、不插值）。
     数据块格式：window.__P2SKUHIST = { d:["2026-11-01",...], s:{ 店:{ 款号:{ SKU:[逐日 qty, 与 d 等长] } } } } */
  function skuHistPts(today, spu, sku){
    var H = window.__P2SKUHIST; if (!H || !H.s || !H.d) return [];
    var col = H.s[String(SID || "")]; if (!col) return [];
    var bySpu = col[spu] || col[String(spu || "").toUpperCase()]; if (!bySpu) return [];
    var arr = bySpu[sku] || bySpu[String(sku || "").toUpperCase()];
    if (!arr || !arr.length) return [];
    var out = [], i, dt, v;
    for (i = 0; i < arr.length && i < H.d.length; i++){
      dt = parseYmd(H.d[i]); if (!dt) continue;
      v = arr[i];
      if (v == null || !isFinite(v)) continue;      /* 缺天不补 0、不插值 */
      out.push({ k: dayDiff(today, dt), v: num(v, 0) });
    }
    out.sort(function(p, q){ return p.k - q.k; });
    return out;
  }
'''
rep('  function drawChart(m, today){', HISTFN + '  function drawChart(m, today){', 'R53-2a SKU 历史取值函数')

rep(
    '    var A0 = skuOnly ? 0 : -Math.min(30, actPast(today)), A1 = days - 1, NN = A1 - A0;',
    '    /* r53 小丁定：SKU 视图的 X 起点也收到 -30（与款级一致），历史段画该 SKU 自己的日末台账 */\n'
    '    var A0 = -Math.min(30, actPast(today)), A1 = days - 1, NN = A1 - A0;',
    'R53-2b SKU 视图 X 起点 -30')

rep(
    '    var ANC = (LA && LA.k <= 0 && isFinite(LA.v)) ? { k: LA.k, v: LA.v } : null;',
    '    var ANC = (LA && LA.k <= 0 && isFinite(LA.v)) ? { k: LA.k, v: LA.v } : null;\n'
    '    /* r53：SKU 视图的历史段＝该 SKU 自己的日末台账；预测段仍从 v4 的 g0 起画（锚点不换） */\n'
    '    var SKHIST = (skuOnly && window.__P2SKUHIST) ? skuHistPts(today, m.spu, SELSKU) : [];\n'
    '    if (SKHIST.length) AXD = SKHIST.slice(0);',
    'R53-2c SKU 历史段接入 AXD')

rep(
    '    if (LEG.act && AXD.length && !skuOnly){',
    '    if (LEG.act && AXD.length && (!skuOnly || SKHIST.length)){',
    'R53-2d SKU 视图也画历史蓝线')

rep(
    'skRate: (SK && SK.rate) ? SK.rate : null,',
    'skRate: (SK && SK.rate) ? SK.rate : null, skhist: SKHIST,',
    'R53-2e CHART 带上 SKU 历史点')

if crlf:
    t = t.replace("\n", "\r\n")
# 必须直写 IDX：inject_batch 用 html_inject 把「对 index.html 的 open」劫持到内存，
# 走 tmp + os.replace 会绕过拦截直接落盘 —— 夜链里改动会被最后一次 save_real 覆盖掉（等于白跑），
# dry-run 也挡不住写盘。这里与现成补丁保持一致：只 open(IDX, "w")。
io.open(IDX, "w", encoding="utf-8", newline="").write(t)
print("before md5", before)
print("after  md5", hashlib.md5(t.encode("utf-8")).hexdigest(), len(t.encode("utf-8")), "B")
