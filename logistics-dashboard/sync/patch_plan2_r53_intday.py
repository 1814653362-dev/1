# -*- coding: utf-8 -*-
"""patch_plan2_r53_intday.py —— 计划板块：预测日销 / SKU 列表日销 一律整数（四舍五入）
幂等：锚点缺失即 [MISS] 退出；已打过即 [skip]。IDX 可用 P53_IDX 指向副本做自检。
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

rep(
    '    if (pr != null && isFinite(pr)) R("预测日销", f1(pr) + "<em>双</em>", "#5c6b7a");',
    '    /* r53 小丁定：预测日销一律整数（四舍五入），页面上不再出现 x.x 双 */\n'
    '    if (pr != null && isFinite(pr)) R("预测日销", fnum2(pr) + "<em>双</em>", "#5c6b7a");',
    'R53-1 悬停预测日销取整')

rep(
    '        ? ("款号 " + esc(m.spu) + " \\u00b7 实际库存 " + av + " \\u00b7 日销 " + f1(m.daily))',
    '        ? ("款号 " + esc(m.spu) + " \\u00b7 实际库存 " + av + " \\u00b7 日销 " + fnum2(m.daily))',
    'R53-1b SKU 条目的日销取整')

rep(
    '        : ("实际库存 " + av + " \\u00b7 日销 " + f1(m.daily));   /* #r52-label：名字统一叫实际库存 */',
    '        : ("实际库存 " + av + " \\u00b7 日销 " + fnum2(m.daily));   /* #r52-label：名字统一叫实际库存；#r53 日销取整 */',
    'R53-1c 款号条目的日销取整')

if crlf:
    t = t.replace("\n", "\r\n")
# 必须直写 IDX：inject_batch 用 html_inject 把「对 index.html 的 open」劫持到内存，
# 走 tmp + os.replace 会绕过拦截直接落盘 —— 夜链里改动会被最后一次 save_real 覆盖掉（等于白跑），
# dry-run 也挡不住写盘。这里与现成补丁保持一致：只 open(IDX, "w")。
io.open(IDX, "w", encoding="utf-8", newline="").write(t)
print("before md5", before)
print("after  md5", hashlib.md5(t.encode("utf-8")).hexdigest(), len(t.encode("utf-8")), "B")
