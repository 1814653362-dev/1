# -*- coding: utf-8 -*-
"""patch_plan2_r53_sku_link.py -- 物流卡片⑥：SKU 名字可点，点到计划板块该 SKU 的预测视图。
做法：不改行模板，render 后给 td.sku-gmetric>b 打锚点（避开 HTML 转义风险）。IDX 可用 P53_IDX 指向副本。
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
_MARK = "function bindSkuJump(host){"
if _MARK in t:
    print("[skip] R53-5 已打过（幂等）")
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

FNS = """  /* 2026-12-11 r53 小丁定：⑥ 里的 SKU 名可点，点到计划板块该 SKU 的预测视图（复用现成渲染，不新建卡片）。 */
  function skuJumpInfo(sku){
    var up = String(sku || "").toUpperCase(), out = { spu: "", sid: "" }, i, l;
    for (i = 0; i < skuRows.length; i++){
      l = skuRows[i];
      if (String(l.sku || "").toUpperCase() !== up) continue;
      out.sid = String((window.__SHIPSHOP || {})[String(l.fba || "").toUpperCase()] || "");
      break;
    }
    out.spu = (typeof spuOf === "function") ? spuOf(sku) : "";
    return out;
  }
  function bindSkuJump(host){
    if (!host) return;
    var bs = host.querySelectorAll("td.sku-gmetric > b"), i, b, sku, ji;
    for (i = 0; i < bs.length; i++){
      b = bs[i]; sku = (b.textContent || "").trim();
      if (!sku) continue;
      ji = skuJumpInfo(sku);
      b.setAttribute("data-jump-sku", sku);
      b.setAttribute("data-jump-spu", ji.spu || "");
      b.setAttribute("data-jump-sid", ji.sid || "");
      b.style.cursor = "pointer";
      b.style.color = "#1d4ed8";
      b.title = "点击跳到计划板块该 SKU 的预测视图";
    }
    if (host.__p2jumpBound) return;
    host.__p2jumpBound = 1;
    host.addEventListener("click", function(ev){
      var el = ev.target;
      while (el && el !== host && !(el.getAttribute && el.getAttribute("data-jump-sku"))) el = el.parentNode;
      if (!el || !el.getAttribute || !el.getAttribute("data-jump-sku")) return;
      ev.preventDefault();
      if (window.__p2JumpSku) window.__p2JumpSku(el.getAttribute("data-jump-sku"),
        el.getAttribute("data-jump-spu") || "", el.getAttribute("data-jump-sid") || "");
    });
  }
"""
rep("  function renderModalContent() {", FNS + "  function renderModalContent() {", "R53-5a 跳转辅助函数")
rep("    bindSkuCellTip(body);  /* 数据格子 hover 悬浮卡片（明细 SKU） */",
    "    bindSkuCellTip(body);  /* 数据格子 hover 悬浮卡片（明细 SKU） */\n    bindSkuJump(body);     /* r53：SKU 名点击跳计划板块 */",
    "R53-5b 绑定 SKU 名点击")

JUMP = """  /* r53 小丁定：⑥ 的 SKU 名点击落点 -- 切店铺 -> 选款号+SKU（复用 pickSpu）-> 卡片滚到顶 */
  window.__p2JumpSku = function(sku, spu, sid){
    try{
      var host = document.getElementById("lv1PlanLayer");
      if (!host) return false;
      if (sid){ var ch = host.querySelector('.plan2-chip[data-sid="' + sid + '"]'); if (ch) ch.click(); }
      var sp = spu || String(sku || "").split("-")[0];
      if (sp) pickSpu(sp, sku);
      if (host.scrollIntoView) host.scrollIntoView({ block: "start" });
      return true;
    }catch(e){ return false; }
  };
"""
rep("  window.__renderPlan2 = function(){ try { render(); } catch (_e) {} };",
    "  window.__renderPlan2 = function(){ try { render(); } catch (_e) {} };\n" + JUMP,
    "R53-5c 计划板块跳转入口")

if crlf:
    t = t.replace("\n", "\r\n")
# 必须直写 IDX：inject_batch 用 html_inject 把「对 index.html 的 open」劫持到内存，
# 走 tmp + os.replace 会绕过拦截直接落盘 —— 夜链里改动会被最后一次 save_real 覆盖掉（等于白跑），
# dry-run 也挡不住写盘。这里与现成补丁保持一致：只 open(IDX, "w")。
io.open(IDX, "w", encoding="utf-8", newline="").write(t)
print("before md5", before)
print("after  md5", hashlib.md5(t.encode("utf-8")).hexdigest(), len(t.encode("utf-8")), "B")